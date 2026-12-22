from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path
from typing import Any

import httpx
import pytest

from fakeperson.identity.local import LocalProvider
from fakeperson.identity.provider import IdentityRequest
from fakeperson.images.budget import BudgetError, Estimate, Ledger, Price, estimate
from fakeperson.images.fal import FalClient, FalError, JobEvent
from fakeperson.images.provenance import DIGITAL_SOURCE_TYPE, label
from fakeperson.images.schema import SchemaError, parse_model_schema, validate_input
from fakeperson.library import Character
from fakeperson.portrait import Plan, plan

MODEL = "fal-ai/flux/schnell"
Q = f"https://queue.fal.run/{MODEL}/requests/r1"


def _schema(models: dict[str, Any]) -> Any:
    return parse_model_schema(MODEL, models["models"][0]["openapi"])


# ---- schema ------------------------------------------------------------------


def test_schema_parameters(schnell_models: dict[str, Any]) -> None:
    s = _schema(schnell_models)
    assert s.params["prompt"].required
    assert s.size_param == "image_size" and s.params["image_size"].accepts_size_object
    assert "portrait_4_3" in s.params["image_size"].enum
    assert s.params["num_images"].maximum == 4
    assert s.output_has_images and not s.accepts_reference_image


def test_validate_input(schnell_models: dict[str, Any]) -> None:
    s = _schema(schnell_models)
    assert validate_input(s, {"prompt": "x", "image_size": "square_hd"}) == []
    assert validate_input(s, {"prompt": "x", "image_size": {"width": 640, "height": 800}}) == []
    problems = validate_input(s, {"image_size": "huge", "num_images": 9, "bogus": 1})
    text = " ".join(problems)
    assert "prompt: required" in text and "image_size" in text and "num_images" in text
    assert "bogus" in text


# ---- budget ------------------------------------------------------------------


def test_estimates() -> None:
    per_image = Price(MODEL, 0.003, "image", "USD")
    assert estimate(per_image, {"num_images": 2}, {}).cost == pytest.approx(0.006)
    per_mp = Price(MODEL, 0.025, "megapixel", "USD")
    e = estimate(per_mp, {"image_size": {"width": 1200, "height": 1200}}, {})
    assert e.units == 2 and e.cost == pytest.approx(0.05)  # 1.44 MP rounds up to 2
    assert estimate(per_mp, {}, {"image_size": "square_hd"}).units == 2  # 1.05 MP -> 2
    with pytest.raises(BudgetError, match="cannot estimate"):
        estimate(Price(MODEL, 0.001, "gpu second", "USD"), {}, {})


def _est(cost: float) -> Estimate:
    return Estimate(1, "image", cost, "USD", cost, "1 image")


def test_ledger_enforces_limit_and_refunds(tmp_path: Path) -> None:
    led = Ledger(tmp_path / "spend.jsonl")
    with pytest.raises(BudgetError, match="no spending limit"):
        led.reserve(_est(0.01), None)
    led.reserve(_est(6.0), 10.0, endpoint_id=MODEL)
    with pytest.raises(BudgetError, match=r"over the \$10\.00 limit"):
        led.reserve(_est(5.0), 10.0)
    led.refund(6.0, "cancelled")
    led.reserve(_est(5.0), 10.0)
    assert led.spent() == pytest.approx(5.0)
    assert oct((tmp_path / "spend.jsonl").stat().st_mode & 0o777) == "0o600"


# ---- queue -------------------------------------------------------------------


def _queue_handler(statuses: list[dict[str, Any]], result: httpx.Response, log: list[str]) -> Any:
    it = iter(statuses)

    def handler(req: httpx.Request) -> httpx.Response:
        log.append(f"{req.method} {req.url.copy_with(query=None)}")
        url = str(req.url.copy_with(query=None))
        if req.method == "POST":
            assert req.headers["Authorization"] == "Key fal-test"
            return httpx.Response(
                200,
                json={
                    "status": "IN_QUEUE",
                    "request_id": "r1",
                    "queue_position": 3,
                    "status_url": f"{Q}/status",
                    "response_url": Q,
                    "cancel_url": f"{Q}/cancel",
                },
            )
        if url.endswith("/status"):
            st = next(it)
            return httpx.Response(200 if st["status"] == "COMPLETED" else 202, json=st)
        if url.endswith("/cancel"):
            return httpx.Response(200, json={"status": "OK"})
        if url == Q:
            return result
        if "fal.media" in url:
            return httpx.Response(200, content=b"\x89PNG", headers={"content-type": "image/png"})
        return httpx.Response(404)

    return handler


def _client(handler: Any) -> FalClient:
    return FalClient("fal-test", httpx.Client(transport=httpx.MockTransport(handler)))


def test_queue_success_with_progress() -> None:
    log: list[str] = []
    out = {
        "images": [{"url": "https://v3.fal.media/files/a.png", "width": 768, "height": 1024}],
        "seed": 42,
    }
    handler = _queue_handler(
        [
            {"status": "IN_QUEUE", "queue_position": 2},
            {"status": "IN_PROGRESS"},
            {"status": "COMPLETED", "metrics": {"inference_time": 0.8}},
        ],
        httpx.Response(200, json=out),
        log,
    )
    events: list[JobEvent] = []
    r = _client(handler).run(MODEL, {"prompt": "x"}, on_event=events.append, sleep=lambda _: None)
    assert r.state == "succeeded" and r.output == out and r.inference_time_s == 0.8
    assert [e.kind for e in events] == ["submitted", "queued", "running", "completed"]
    assert sum(1 for line in log if line.startswith("POST")) == 1


def test_server_error_is_uncharged_and_submit_not_retried() -> None:
    log: list[str] = []
    handler = _queue_handler(
        [{"status": "COMPLETED", "error": "boom", "error_type": "runner_server_error"}],
        httpx.Response(500),
        log,
    )
    r = _client(handler).run(MODEL, {"prompt": "x"}, sleep=lambda _: None)
    assert r.state == "failed" and r.uncharged and r.error == "boom"
    assert sum(1 for line in log if line.startswith("POST")) == 1


def test_cancel_while_queued_never_runs() -> None:
    log: list[str] = []
    handler = _queue_handler(
        [{"status": "IN_QUEUE", "queue_position": 5}] * 3, httpx.Response(200), log
    )
    calls = {"n": 0}

    def should_cancel() -> bool:
        calls["n"] += 1
        return calls["n"] > 1

    r = _client(handler).run(
        MODEL, {"prompt": "x"}, should_cancel=should_cancel, sleep=lambda _: None
    )
    assert r.state == "cancelled" and r.never_ran and r.uncharged
    assert any(line.startswith("PUT") and line.endswith("/cancel") for line in log)


def test_validation_error_is_reported() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            422,
            json={
                "detail": [{"loc": ["body", "prompt"], "msg": "Field required", "type": "missing"}]
            },
        )

    with pytest.raises(FalError, match="prompt: Field required"):
        _client(handler).run(MODEL, {}, sleep=lambda _: None)


def test_download_only_from_fal_media() -> None:
    c = _client(
        lambda req: httpx.Response(200, content=b"x", headers={"content-type": "image/png"})
    )
    with pytest.raises(FalError, match=r"not a fal\.ai media host"):
        c.download("https://evil.example/a.png")
    with pytest.raises(FalError):
        c.download("http://v3.fal.media/a.png")
    assert c.download("https://v3.fal.media/a.png") == (b"x", "image/png")


def test_search_and_schema(schnell_models: dict[str, Any]) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.params.get("expand") == "openapi-3.0":
            return httpx.Response(200, json=schnell_models)
        assert req.url.params.get("category") == "text-to-image"
        return httpx.Response(
            200, json={"models": schnell_models["models"], "has_more": True, "next_cursor": "c2"}
        )

    c = FalClient(None, httpx.Client(transport=httpx.MockTransport(handler)))
    models, cursor = c.search_models("flux")
    assert models[0].endpoint_id == MODEL and cursor == "c2"
    assert c.schema(MODEL).params["prompt"].required


# ---- provenance ----------------------------------------------------------------


def _png() -> bytes:
    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(b"\0\0\0\0"))
        + chunk(b"IEND", b"")
    )


def test_png_label_is_a_valid_itxt_chunk() -> None:
    out, ok = label(_png(), "image/png", model=MODEL, character_id="c1", tool="t")
    assert ok and DIGITAL_SOURCE_TYPE.encode() in out
    pos, types = 8, []
    while pos < len(out):
        n = struct.unpack(">I", out[pos : pos + 4])[0]
        t, d = out[pos + 4 : pos + 8], out[pos + 8 : pos + 8 + n]
        assert (
            struct.unpack(">I", out[pos + 8 + n : pos + 12 + n])[0]
            == zlib.crc32(t + d) & 0xFFFFFFFF
        )
        types.append(t)
        pos += 12 + n
    assert types == [b"IHDR", b"iTXt", b"IDAT", b"IEND"]


def test_jpeg_label_inserted_after_app0() -> None:
    jfif = (
        b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x00" * 9 + b"\xff\xd9"
    )
    out, ok = label(jfif, "image/jpeg", model=MODEL, character_id="c1", tool="t")
    assert ok and out[20:22] == b"\xff\xe1" and b"http://ns.adobe.com/xap/1.0/\x00" in out
    assert (
        json.dumps(label(b"RIFF", "image/webp", model=MODEL, character_id="c", tool="t")[1])
        == "false"
    )


# ---- models published under an alias, billed per token -------------------------

ALIASED = "openai/gpt-image-2.6/sunburst/text-to-image"


def _aliased() -> dict[str, Any]:
    path = Path(__file__).parent / "fixtures" / "fal_models_gpt_image_alias.json"
    data: dict[str, Any] = json.loads(path.read_text())
    return data


def test_schema_documented_under_another_path() -> None:
    openapi = _aliased()["models"][0]["openapi"]
    s = parse_model_schema(ALIASED, openapi)
    assert s.endpoint_id == ALIASED and s.params["prompt"].required and s.output_has_images
    openapi["paths"]["/fal-ai/other"] = {"post": {}}
    openapi["paths"]["/fal-ai/another"] = {"post": {"requestBody": {}}}
    with pytest.raises(SchemaError, match="no submit operation"):  # two candidates: no guess
        parse_model_schema(ALIASED, openapi)


def _quote_client(item: dict[str, Any], confidence: str, seen: list[Any]) -> FalClient:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v1/models":
            return httpx.Response(200, json=_aliased())
        if req.url.path == "/v1/models/pricing":
            price = {"endpoint_id": ALIASED, "unit_price": 1.0, "unit": "units", "currency": "USD"}
            return httpx.Response(200, json={"prices": [price]})
        assert req.method == "POST" and req.url.path == "/v1/models/pricing/estimate"
        seen.append(json.loads(req.content))
        body = {"currency": "USD", "confidence": confidence, "items": [item]}
        return httpx.Response(200, json=body)

    return _client(handler)


def _plan(fal: FalClient, tmp_path: Path) -> Plan:
    profile = LocalProvider().generate(IdentityRequest(count=1))[0]
    ch = Character(profile=profile)
    ledger = Ledger(tmp_path / "spend.jsonl")
    return plan(fal, ledger, ch, ALIASED, {"quality": "high"}, 10.0, prompt="a portrait")


def test_token_billed_model_uses_fal_quote_with_margin(tmp_path: Path) -> None:
    seen: list[Any] = []
    item = {"status": "complete", "cost_subtotal": "0.036215000", "cost_total": "0.030000000"}
    e = _plan(_quote_client(item, "approximate", seen), tmp_path).estimate
    assert e.cost == pytest.approx(0.036215 * 1.25, abs=2e-6) and e.unit == "request"
    assert "approximate" in e.basis
    sent = {"prompt": "a portrait", "quality": "high", "num_images": 1}
    assert seen == [{"items": [{"endpoint_id": ALIASED, "input": sent}]}]
    exact = _plan(_quote_client(item, "exact", seen), tmp_path).estimate
    assert exact.cost == pytest.approx(0.036215)


@pytest.mark.parametrize(
    "item",
    [
        {"status": "partial", "cost_subtotal": "0.01", "cost_total": "0.01"},
        {"status": "unavailable", "cost_subtotal": None, "error": {"message": "not supported"}},
        {"status": "complete", "cost_subtotal": "0", "cost_total": "0"},
        {"status": "complete", "cost_subtotal": "nan", "cost_total": None},
    ],
)
def test_no_usable_quote_refuses(item: dict[str, Any], tmp_path: Path) -> None:
    with pytest.raises((FalError, BudgetError), match="refusing to submit"):
        _plan(_quote_client(item, "approximate", []), tmp_path)
