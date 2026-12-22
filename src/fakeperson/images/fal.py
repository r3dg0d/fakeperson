"""fal.ai client: model discovery, schemas, pricing and the queue API.

Official endpoints only (https://fal.ai/docs):
  * GET  https://api.fal.ai/v1/models                 search, schemas (expand=openapi-3.0)
  * GET  https://api.fal.ai/v1/models/pricing         unit price per endpoint
  * POST https://api.fal.ai/v1/models/pricing/estimate  quote for one request (free)
  * POST https://queue.fal.run/{endpoint}             submit
  * GET  .../requests/{id}/status, .../requests/{id}  progress, result
  * PUT  .../requests/{id}/cancel                     cancel

The API key is sent as ``Authorization: Key ...`` and never logged.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import httpx

from fakeperson.images.budget import Price
from fakeperson.images.schema import ModelSchema, parse_model_schema

API = "https://api.fal.ai/v1"
QUEUE = "https://queue.fal.run"
TIMEOUT = httpx.Timeout(30.0, connect=10.0)
MAX_DOWNLOAD = 50 * 1024 * 1024
# fal.ai does not charge server errors or requests that never started.
UNCHARGED_ERROR_TYPES = frozenset(
    {
        "startup_timeout",
        "runner_scheduling_failure",
        "runner_connection_timeout",
        "runner_disconnected",
        "runner_connection_refused",
        "runner_connection_error",
        "runner_incomplete_response",
        "runner_server_error",
        "internal_error",
    }
)


class FalError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, kind: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.kind = kind


@dataclass
class ModelInfo:
    endpoint_id: str
    name: str
    category: str | None
    description: str
    license_type: str | None
    status: str | None
    thumbnail_url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class JobEvent:
    kind: str  # submitted | queued | running | completed | cancel_requested
    request_id: str
    queue_position: int | None = None
    elapsed_s: float = 0.0


@dataclass
class JobResult:
    request_id: str
    state: str  # succeeded | failed | cancelled
    output: dict[str, Any] | None = None
    error: str | None = None
    error_type: str | None = None
    never_ran: bool = False
    uncharged: bool = False
    inference_time_s: float | None = None
    events: list[JobEvent] = field(default_factory=list)


def _error_text(resp: httpx.Response) -> tuple[str, str | None]:
    try:
        body = resp.json()
    except ValueError:
        return f"HTTP {resp.status_code}", None
    if isinstance(body, dict):
        if isinstance(body.get("error"), dict):
            e = body["error"]
            return str(e.get("message") or e.get("type")), e.get("type")
        detail = body.get("detail")
        if isinstance(detail, list) and detail:
            msgs = [
                f"{'.'.join(str(x) for x in d.get('loc', [])[1:])}: {d.get('msg')}"
                for d in detail
                if isinstance(d, dict)
            ]
            kind = detail[0].get("type") if isinstance(detail[0], dict) else None
            return "; ".join(msgs), kind
        if detail:
            return str(detail), body.get("error_type") or body.get("type")
    return f"HTTP {resp.status_code}", None


class FalClient:
    def __init__(self, api_key: str | None, client: httpx.Client | None = None) -> None:
        self._key = api_key
        self._client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=False)

    def _headers(self, auth: bool) -> dict[str, str]:
        h = {"Accept": "application/json"}
        if auth:
            if not self._key:
                raise FalError("FAL_KEY is not configured", kind="unauthorized")
            h["Authorization"] = f"Key {self._key}"
        return h

    def _request(
        self, method: str, url: str, *, auth: bool, ok: tuple[int, ...] = (200,), **kw: Any
    ) -> httpx.Response:
        headers = {**self._headers(auth), **kw.pop("headers", {})}
        try:
            resp = self._client.request(method, url, headers=headers, **kw)
        except httpx.HTTPError as exc:
            raise FalError(f"fal.ai unreachable: {type(exc).__name__}", kind="network") from exc
        if resp.status_code not in ok:
            msg, kind = _error_text(resp)
            raise FalError(f"fal.ai: {msg}", resp.status_code, kind)
        return resp

    # ---- discovery ---------------------------------------------------------

    def search_models(
        self,
        query: str | None = None,
        category: str | None = "text-to-image",
        limit: int = 20,
        cursor: str | None = None,
    ) -> tuple[list[ModelInfo], str | None]:
        params: dict[str, str] = {"limit": str(max(1, min(limit, 100))), "status": "active"}
        if query:
            params["q"] = query
        if category:
            params["category"] = category
        if cursor:
            params["cursor"] = cursor
        body = self._request("GET", f"{API}/models", auth=bool(self._key), params=params).json()
        models = []
        for m in body.get("models", []):
            md = m.get("metadata") or {}
            models.append(
                ModelInfo(
                    endpoint_id=m["endpoint_id"],
                    name=md.get("display_name") or m["endpoint_id"],
                    category=md.get("category"),
                    description=" ".join(str(md.get("description", "")).split())[:300],
                    license_type=md.get("license_type"),
                    status=md.get("status"),
                    thumbnail_url=md.get("thumbnail_url"),
                )
            )
        return models, body.get("next_cursor") if body.get("has_more") else None

    def schema(self, endpoint_id: str) -> ModelSchema:
        body = self._request(
            "GET",
            f"{API}/models",
            auth=bool(self._key),
            params={"endpoint_id": endpoint_id, "expand": "openapi-3.0"},
        ).json()
        models = body.get("models") or []
        if not models:
            raise FalError(f"unknown model {endpoint_id}", 404, "not_found")
        openapi = models[0].get("openapi")
        if not isinstance(openapi, dict) or "error" in openapi:
            raise FalError(f"{endpoint_id}: schema unavailable", kind="schema")
        return parse_model_schema(endpoint_id, openapi)

    def price(self, endpoint_id: str) -> Price:
        body = self._request(
            "GET", f"{API}/models/pricing", auth=True, params={"endpoint_id": endpoint_id}
        ).json()
        for p in body.get("prices", []):
            if p.get("endpoint_id") == endpoint_id:
                return Price(
                    endpoint_id, float(p["unit_price"]), str(p["unit"]), str(p["currency"])
                )
        raise FalError(f"no price published for {endpoint_id}", kind="pricing")

    def quote(self, endpoint_id: str, values: dict[str, Any]) -> tuple[float, bool]:
        """What fal.ai expects this exact request to cost in USD, and whether that
        is approximate. Nothing is generated and quoting is never billed."""
        body = self._request(
            "POST",
            f"{API}/models/pricing/estimate",
            auth=True,
            params={"expand": "account_pricing"},
            json={"items": [{"endpoint_id": endpoint_id, "input": values}]},
        ).json()
        item = next(iter(body.get("items") or []), None) or {}
        # The list price counts when it is higher or the discount is unknown.
        amounts = [item.get("cost_total"), item.get("cost_subtotal")]
        try:
            cost = max(float(a) for a in amounts if a is not None)
        except ValueError:
            cost = 0.0
        if item.get("status") != "complete" or body.get("currency") != "USD" or cost <= 0:
            err = item.get("error")
            why = err.get("message") if isinstance(err, dict) else err
            raise FalError(
                f"fal.ai cannot say what {endpoint_id} will cost" + (f": {why}" if why else ""),
                kind="pricing",
            )
        return cost, body.get("confidence") != "exact"

    def balance(self) -> float | None:
        """Account credit, if the key may read billing (needs billing permission)."""
        try:
            body = self._request(
                "GET", f"{API}/account/billing", auth=True, params={"expand": "credits"}
            ).json()
        except FalError as exc:
            if exc.status in (401, 403):
                return None
            raise
        credits = body.get("credits") or {}
        value = credits.get("current_balance")
        return float(value) if isinstance(value, int | float) else None

    # ---- queue -------------------------------------------------------------

    def run(
        self,
        endpoint_id: str,
        values: dict[str, Any],
        *,
        on_event: Callable[[JobEvent], None] | None = None,
        should_cancel: Callable[[], bool] = lambda: False,
        expiration_seconds: int | None = None,
        poll_interval: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> JobResult:
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if expiration_seconds:
            headers["X-Fal-Object-Lifecycle-Preference"] = json.dumps(
                {"expiration_duration_seconds": expiration_seconds}
            )
        # Submit once: retrying a submit could start (and bill) a second job.
        sub = self._request(
            "POST", f"{QUEUE}/{endpoint_id}", auth=True, headers=headers, json=values
        ).json()
        rid = str(sub["request_id"])
        status_url, response_url, cancel_url = (
            sub["status_url"],
            sub["response_url"],
            sub["cancel_url"],
        )
        for url in (status_url, response_url, cancel_url):
            if urlparse(url).netloc != urlparse(QUEUE).netloc:
                raise FalError(f"unexpected queue URL host in {url}", kind="protocol")
        result = JobResult(rid, "failed")
        start = time.monotonic()

        def emit(kind: str, pos: int | None = None) -> None:
            ev = JobEvent(kind, rid, pos, round(time.monotonic() - start, 2))
            result.events.append(ev)
            if on_event:
                on_event(ev)

        emit("submitted", sub.get("queue_position"))
        last: object = None
        failures = 0
        while True:
            if should_cancel():
                return self._cancel(cancel_url, result, emit)
            try:
                st = self._request("GET", status_url, auth=True, ok=(200, 202)).json()
                failures = 0
            except FalError as exc:
                failures += 1
                if failures >= 5 or (exc.status is not None and exc.status < 500):
                    raise
                sleep(min(2**failures, 10))
                continue
            state = st.get("status")
            if state == "IN_QUEUE" and last != ("q", st.get("queue_position")):
                last = ("q", st.get("queue_position"))
                emit("queued", st.get("queue_position"))
            elif state == "IN_PROGRESS" and last != "running":
                last = "running"
                emit("running")
            elif state == "COMPLETED":
                metrics = st.get("metrics") or {}
                if isinstance(metrics.get("inference_time"), int | float):
                    result.inference_time_s = float(metrics["inference_time"])
                if st.get("error"):
                    result.error = str(st["error"])
                    result.error_type = st.get("error_type")
                    result.uncharged = result.error_type in UNCHARGED_ERROR_TYPES
                    emit("completed")
                    return result
                emit("completed")
                break
            sleep(poll_interval)
        resp = self._request("GET", response_url, auth=True, ok=(200, 400, 422, 499, 500, 504))
        if resp.status_code == 200:
            result.state = "succeeded"
            result.output = resp.json()
        elif resp.status_code == 499:
            result.state = "cancelled"
        else:
            result.error, result.error_type = _error_text(resp)
            result.uncharged = resp.status_code >= 500
            result.never_ran = resp.status_code == 504
        return result

    def _cancel(
        self, cancel_url: str, result: JobResult, emit: Callable[[str, int | None], None]
    ) -> JobResult:
        resp = self._request("PUT", cancel_url, auth=True, ok=(200, 202, 400, 404))
        status = (resp.json() or {}).get("status")
        emit("cancel_requested", None)
        result.state = "cancelled"
        if resp.status_code == 200:
            result.never_ran = True
            result.uncharged = True
        elif status == "ALREADY_COMPLETED":
            result.error = "cancel arrived after the job completed; it may have been charged"
        else:
            result.error = "the job was running; fal.ai may still finish and charge it"
        return result

    def download(self, url: str) -> tuple[bytes, str]:
        p = urlparse(url)
        if p.scheme != "https" or not (p.hostname or "").endswith("fal.media"):
            raise FalError(f"refusing to download from {p.hostname}: not a fal.ai media host")
        try:
            with self._client.stream("GET", url) as resp:
                if resp.status_code != 200:
                    raise FalError(f"download failed: HTTP {resp.status_code}", resp.status_code)
                ctype = resp.headers.get("content-type", "").split(";")[0]
                if not ctype.startswith("image/"):
                    raise FalError(f"download is {ctype or 'unknown'}, not an image")
                buf = bytearray()
                for chunk in resp.iter_bytes():
                    buf.extend(chunk)
                    if len(buf) > MAX_DOWNLOAD:
                        raise FalError("download larger than 50 MiB; refusing")
                return bytes(buf), ctype
        except httpx.HTTPError as exc:
            raise FalError(f"download failed: {type(exc).__name__}", kind="network") from exc
