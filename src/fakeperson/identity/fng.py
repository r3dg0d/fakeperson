"""Fake Name Generator API client (https://www.fakenamegenerator.com/developers).

Only the fields fakeperson needs are requested. Card numbers, national IDs,
passwords, vehicles and portraits are never requested: fakeperson does not
produce financial or identity-document data, and the provider's terms do not
allow collecting its portraits into a library.

Generated identities must credit Fake Name Generator (CC BY 4.0); profiles
carry that attribution.
"""

from __future__ import annotations

from typing import Any

import httpx

from fakeperson.identity.models import Profile
from fakeperson.identity.normalize import normalize
from fakeperson.identity.provider import IdentityRequest, Quota

BASE_URL = "https://www.fakenamegenerator.com/api/v1"
FIELDS = (
    "id,seed,name_set,country,name,gender,birthday,address,phone,username,"
    "occupation,company,height,weight,favorite_color,zodiac_sign"
)
# Never requested; also dropped defensively if a response contains them.
FORBIDDEN_FIELDS = frozenset({"password", "national_id", "credit_card", "vehicle", "portrait"})
TIMEOUT = httpx.Timeout(20.0, connect=10.0)


class FngError(RuntimeError):
    def __init__(self, code: str, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def _problem(resp: httpx.Response) -> FngError:
    code, detail = "http-error", resp.reason_phrase
    try:
        body = resp.json()
        code = str(body.get("code") or code)
        detail = str(body.get("detail") or body.get("title") or detail)
        if code == "insufficient-credits":
            detail += (
                f" (needed {body.get('credits_needed')}, balance {body.get('balance')}, "
                f"free left today {body.get('free_remaining_today')}; nothing was charged)"
            )
    except ValueError:
        pass
    if code == "rate-limited" and resp.headers.get("Retry-After"):
        detail += f" (retry after {resp.headers['Retry-After']} s)"
    return FngError(code, f"Fake Name Generator: {detail}", resp.status_code)


def _int_header(headers: httpx.Headers, name: str) -> int | None:
    try:
        return int(headers[name])
    except (KeyError, ValueError):
        return None


class FngProvider:
    name = "fng"

    def __init__(self, api_key: str, client: httpx.Client | None = None) -> None:
        if not api_key:
            raise FngError("unauthorized", "FNG_API_KEY is not configured")
        self._client = client or httpx.Client(base_url=BASE_URL, timeout=TIMEOUT)
        self._auth = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
        self.last_quota: Quota | None = None

    def _get(
        self, path: str, params: dict[str, str] | None = None, auth: bool = True
    ) -> httpx.Response:
        try:
            resp = self._client.get(path, params=params, headers=self._auth if auth else None)
        except httpx.HTTPError as exc:
            raise FngError(
                "network", f"Fake Name Generator unreachable: {type(exc).__name__}"
            ) from exc
        if resp.status_code >= 400:
            raise _problem(resp)
        return resp

    def generate(self, request: IdentityRequest) -> list[Profile]:
        request.validate()
        params = {
            "count": str(request.count),
            "country": request.country,
            "name_set": request.name_set,
            "gender": request.gender,
            "min_age": str(request.min_age),
            "max_age": str(request.max_age),
            "fields": FIELDS,
        }
        if request.seed:
            params["seed"] = request.seed
        if request.state:
            params["state"] = request.state
        resp = self._get("/identities", params)
        self.last_quota = Quota(
            identities_free_remaining=_int_header(resp.headers, "Credits-Free-Remaining"),
            identities_free_per_day=None,
            credit_balance=_int_header(resp.headers, "Credits-Balance"),
            validations_free_remaining=_int_header(resp.headers, "Validations-Free-Remaining"),
        )
        data = resp.json().get("data")
        if not isinstance(data, list):
            raise FngError("bad-response", "Fake Name Generator returned no identity list")
        request_id = resp.headers.get("Request-Id")
        out = []
        for i, item in enumerate(data):
            if not isinstance(item, dict):
                continue
            clean: dict[str, Any] = {k: v for k, v in item.items() if k not in FORBIDDEN_FIELDS}
            out.append(
                normalize(
                    clean,
                    provider=self.name,
                    country=request.country,
                    locale=request.name_set,
                    seed=request.seed,
                    index=i,
                    request_id=request_id,
                )
            )
        return out

    def quota(self) -> Quota:
        body = self._get("/account").json()
        credits = body.get("credits") or {}
        validations = body.get("validations") or {}
        return Quota(
            identities_free_remaining=credits.get("free_remaining_today"),
            identities_free_per_day=credits.get("free_per_day"),
            credit_balance=credits.get("balance"),
            validations_free_remaining=validations.get("free_remaining_today"),
        )

    def options(self) -> dict[str, Any]:
        """Countries, name sets and limits. Free and unauthenticated."""
        body = self._get("/options", auth=False).json()
        return body if isinstance(body, dict) else {}
