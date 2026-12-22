from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx
import pytest

from fakeperson import __version__
from fakeperson.cli import main
from fakeperson.library import Library, write_export

from .test_images import Q, _png

MODEL = "fal-ai/flux/schnell"


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, Any, str]:
    rc = main(["--json", *argv])
    cap = capsys.readouterr()
    lines = [line for line in cap.out.splitlines() if line.startswith("{")]
    return rc, json.loads(lines[-1]) if lines else None, cap.err


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_identity_local_save_and_library(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    rc, out, _ = run(
        capsys,
        "identity",
        "--provider",
        "local",
        "-n",
        "3",
        "--seed",
        "lib",
        "--save",
        "--bio",
        "--tag",
        "qa",
    )
    assert rc == 0 and out["count"] == 3 and out["saved"]
    assert all(c["synthetic"] and c["profile"]["bio"] for c in out["characters"])
    cid = out["characters"][0]["id"]

    rc, out, _ = run(capsys, "library", "tag", cid[:8], "--add", "hero", "--remove", "qa")
    assert out["tags"] == ["hero"]
    rc, out, _ = run(capsys, "library", "favorite", cid, "on")
    assert out["favorite"] is True
    rc, out, _ = run(capsys, "library", "list", "--favorites")
    assert [c["id"] for c in out["characters"]] == [cid]

    csv_path = tmp_path / "out.csv"
    rc, out, _ = run(capsys, "library", "export", "--format", "csv", "-o", str(csv_path))
    assert rc == 0 and out["count"] == 3
    text = csv_path.read_text()
    assert text.splitlines()[0].startswith("id,synthetic,full_name")
    assert oct(csv_path.stat().st_mode & 0o777) == "0o600"
    rc, _, err = run(capsys, "library", "export", "--format", "csv", "-o", str(csv_path))
    assert rc != 0  # refuses to overwrite without --force

    rc, _, err = run(capsys, "library", "delete", cid)
    assert rc == 3 and "--yes" in err
    rc, out, _ = run(capsys, "library", "delete", cid, "--yes")
    assert rc == 0 and not Path(out["path"]).exists()


def test_csv_export_neutralises_formulas(tmp_path: Path) -> None:
    from fakeperson.identity.local import LocalProvider
    from fakeperson.identity.provider import IdentityRequest
    from fakeperson.library import Character

    p = LocalProvider().generate(IdentityRequest(seed="csv"))[0]
    p.occupation = '=HYPERLINK("http://x")'
    data = Library(tmp_path / "lib").export([Character(profile=p)], "csv").decode()
    assert "'=HYPERLINK" in data
    target = tmp_path / "link.csv"
    target.symlink_to(tmp_path / "victim.csv")
    with pytest.raises(OSError):
        write_export(target, b"x", force=True)


def test_fng_without_key_is_a_clear_error(capsys: pytest.CaptureFixture[str]) -> None:
    rc, out, err = run(capsys, "identity")
    assert rc == 4 and out["code"] == "unauthorized" and "--provider local" in err


def test_config_never_prints_keys(capsys: pytest.CaptureFixture[str], isolated_xdg: Path) -> None:
    cfg = isolated_xdg / "xdg_config_home" / "fakeperson"
    cfg.mkdir(parents=True)
    (cfg / "secrets.env").write_text("FAL_KEY=fal_supersecret\n")
    os.chmod(cfg / "secrets.env", 0o600)
    rc, out, _ = run(capsys, "config")
    assert rc == 0 and out["keys_present"] == ["FAL_KEY"]
    assert "supersecret" not in json.dumps(out)


# ---- portrait end to end against a fake fal.ai ---------------------------------


@pytest.fixture
def fake_fal(
    monkeypatch: pytest.MonkeyPatch, schnell_models: dict[str, Any], isolated_xdg: Path
) -> dict[str, Any]:
    state: dict[str, Any] = {"submits": 0, "unit": "image", "price": 0.003}
    png = _png()

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url.copy_with(query=None))
        if url.endswith("/v1/models/pricing"):
            return httpx.Response(
                200,
                json={
                    "prices": [
                        {
                            "endpoint_id": MODEL,
                            "unit_price": state["price"],
                            "unit": state["unit"],
                            "currency": "USD",
                        }
                    ]
                },
            )
        if url.endswith("/v1/models"):
            return httpx.Response(200, json=schnell_models)
        if url.endswith("/pricing/estimate"):  # a free quote, not a job
            item = {"status": "unavailable", "error": {"message": "not supported"}}
            return httpx.Response(200, json={"currency": "USD", "items": [item]})
        if req.method == "POST":
            state["submits"] += 1
            state["input"] = json.loads(req.content)
            state["lifecycle"] = req.headers.get("X-Fal-Object-Lifecycle-Preference")
            return httpx.Response(
                200,
                json={
                    "status": "IN_QUEUE",
                    "request_id": "r1",
                    "status_url": f"{Q}/status",
                    "response_url": Q,
                    "cancel_url": f"{Q}/cancel",
                },
            )
        if url.endswith("/status"):
            return httpx.Response(200, json={"status": "COMPLETED"})
        if url == Q:
            return httpx.Response(
                200,
                json={
                    "images": [
                        {"url": "https://v3.fal.media/files/p.png", "width": 768, "height": 1024}
                    ],
                    "seed": 7,
                },
            )
        if "fal.media" in url:
            return httpx.Response(200, content=png, headers={"content-type": "image/png"})
        return httpx.Response(404)

    real = httpx.Client

    def client(*a: Any, **kw: Any) -> httpx.Client:
        kw["transport"] = httpx.MockTransport(handler)
        return real(*a, **kw)

    monkeypatch.setattr("fakeperson.images.fal.httpx.Client", client)
    monkeypatch.setattr("fakeperson.images.fal.time.sleep", lambda _: None)
    cfg = isolated_xdg / "xdg_config_home" / "fakeperson"
    cfg.mkdir(parents=True)
    (cfg / "secrets.env").write_text("FAL_KEY=fal-test\n")
    os.chmod(cfg / "secrets.env", 0o600)
    state["config"] = cfg / "config.toml"
    return state


def _character(capsys: pytest.CaptureFixture[str]) -> str:
    _, out, _ = run(capsys, "identity", "--provider", "local", "--seed", "p", "--save")
    cid: str = out["characters"][0]["id"]
    return cid


def test_portrait_refused_without_limit(
    capsys: pytest.CaptureFixture[str], fake_fal: dict[str, Any]
) -> None:
    cid = _character(capsys)
    rc, out, _ = run(capsys, "portrait", cid, "--model", MODEL, "--yes")
    assert rc == 3 and "no spending limit" in out["message"] and fake_fal["submits"] == 0


def test_portrait_needs_approval_and_respects_limit(
    capsys: pytest.CaptureFixture[str], fake_fal: dict[str, Any]
) -> None:
    fake_fal["config"].write_text("[fal]\nspend_limit_usd = 0.005\n")
    cid = _character(capsys)
    rc, out, _ = run(
        capsys, "portrait", cid, "--model", MODEL, "--estimate", "--size", "portrait_4_3"
    )
    assert rc == 0 and out["estimate"]["cost"] == pytest.approx(0.003)
    rc, out, _ = run(capsys, "portrait", cid, "--model", MODEL)
    assert rc == 3 and "--yes" in out["message"] and fake_fal["submits"] == 0
    rc, out, _ = run(capsys, "portrait", cid, "--model", MODEL, "--num-images", "2", "--yes")
    assert rc == 3 and "over the $0.01 limit" in out["message"] and fake_fal["submits"] == 0


def test_portrait_end_to_end(capsys: pytest.CaptureFixture[str], fake_fal: dict[str, Any]) -> None:
    fake_fal["config"].write_text("[fal]\nspend_limit_usd = 10\n")
    cid = _character(capsys)
    rc, out, err = run(
        capsys, "portrait", cid, "--model", MODEL, "--size", "portrait_4_3", "--yes", "--progress"
    )
    assert rc == 0, err
    assert out["state"] == "succeeded" and out["spent"] == pytest.approx(0.003)
    assert fake_fal["submits"] == 1
    assert (
        "fictional" in fake_fal["input"]["prompt"]
        and fake_fal["input"]["image_size"] == "portrait_4_3"
    )
    assert json.loads(fake_fal["lifecycle"]) == {"expiration_duration_seconds": 3600}
    saved = Path(out["paths"][0])
    assert saved.exists() and b"trainedAlgorithmicMedia" in saved.read_bytes()
    assert '"event": "submitted"' in err
    # The second portrait reuses the seed for consistency.
    rc, out, _ = run(capsys, "portrait", cid, "--model", MODEL, "--yes")
    assert fake_fal["input"]["seed"] == 7
    rc, out, _ = run(capsys, "usage")
    assert out["spent"] == pytest.approx(0.006) and len(out["entries"]) == 2


def test_unestimable_pricing_is_refused(
    capsys: pytest.CaptureFixture[str], fake_fal: dict[str, Any]
) -> None:
    fake_fal["config"].write_text("[fal]\nspend_limit_usd = 10\n")
    fake_fal["unit"] = "compute second"
    cid = _character(capsys)
    rc, out, _ = run(capsys, "portrait", cid, "--model", MODEL, "--yes")
    assert rc == 3 and "cannot estimate" in out["message"] and fake_fal["submits"] == 0
