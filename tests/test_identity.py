from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx
import pytest

from fakeperson.config import ConfigError, load_secrets, load_settings, redact
from fakeperson.identity.bio import biography
from fakeperson.identity.contact import EMAIL_DOMAINS, reserved_phone
from fakeperson.identity.fng import FIELDS, FORBIDDEN_FIELDS, FngError, FngProvider
from fakeperson.identity.local import LocalProvider
from fakeperson.identity.normalize import normalize
from fakeperson.identity.provider import IdentityRequest

from .conftest import fng_identity

FNG_KEY = "fng_live_TESTKEY000000000000000000000000"


# ---- config / secrets ------------------------------------------------------


def _secrets(path: Path, text: str, mode: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    os.chmod(path, mode)
    return path


def test_secrets_private_file_is_read(tmp_path: Path) -> None:
    p = _secrets(tmp_path / "s.env", f'# keys\nFNG_API_KEY="{FNG_KEY}"\nOTHER=x\n', 0o600)
    assert load_secrets(p) == {"FNG_API_KEY": FNG_KEY}


def test_secrets_readable_by_others_is_refused(tmp_path: Path) -> None:
    p = _secrets(tmp_path / "s.env", f"FNG_API_KEY={FNG_KEY}\n", 0o644)
    with pytest.raises(ConfigError, match="chmod 600"):
        load_secrets(p)


def test_secrets_symlink_is_refused(tmp_path: Path) -> None:
    real = _secrets(tmp_path / "real.env", f"FNG_API_KEY={FNG_KEY}\n", 0o600)
    link = tmp_path / "s.env"
    link.symlink_to(real)
    with pytest.raises(ConfigError, match="symlink"):
        load_secrets(link)


def test_env_overrides_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = _secrets(tmp_path / "s.env", "FAL_KEY=file\n", 0o600)
    monkeypatch.setenv("FAL_KEY", "env")
    assert load_secrets(p)["FAL_KEY"] == "env"


def test_settings_and_limits(tmp_path: Path) -> None:
    p = tmp_path / "c.toml"
    p.write_text('[identity]\ncountry = "GB"\n[fal]\nspend_limit_usd = 10\n')
    s = load_settings(p)
    assert s.identity.country == "gb" and s.fal.spend_limit_usd == 10.0
    p.write_text("[fal]\nspend_limit_usd = -1\n")
    with pytest.raises(ConfigError):
        load_settings(p)
    assert load_settings(tmp_path / "missing.toml").fal.spend_limit_usd is None


def test_redact() -> None:
    assert redact(f"bad key {FNG_KEY}!", {"FNG_API_KEY": FNG_KEY}) == "bad key [redacted]!"


# ---- contact sanitising ----------------------------------------------------


def test_normalize_drops_sensitive_fields_and_replaces_contacts() -> None:
    p = normalize(
        fng_identity(), provider="fng", country="us", locale="american", seed=None, index=0
    )
    dumped = json.dumps(p.to_dict())
    for secret in (
        "Holt",
        "aeTh2ooQu",
        "215-16-1234",
        "4111111111111111",
        "fakemail.example",
        "8812",
    ):
        assert secret not in dumped
    assert p.to_dict()["synthetic"] is True
    assert p.email and p.email.split("@")[1] in EMAIL_DOMAINS
    assert p.phone is not None and "555-01" in p.phone.number and p.phone.number.startswith("(217)")
    assert p.attribution[0]["license"] == "CC-BY-4.0"
    assert p.age is not None and p.age >= 36


@pytest.mark.parametrize(
    ("country", "prefix"),
    [("gb", "07700 900"), ("au", "5550"), ("fr", "01 99 00"), ("ca", "555-01")],
)
def test_reserved_phone_ranges(country: str, prefix: str) -> None:
    import random

    phone = reserved_phone(country, None, random.Random(1))  # noqa: S311
    assert phone is not None and prefix in phone.number


def test_no_reserved_range_omits_phone_and_credits_geonames() -> None:
    p = normalize(
        fng_identity(), provider="fng", country="jp-jpan", locale="japanese", seed=None, index=0
    )
    assert p.phone is None
    assert any("phone omitted" in n for n in p.notes)
    assert {a["source"].split(",")[0] for a in p.attribution} == {"Fake Name Generator", "GeoNames"}


def test_seeded_ids_are_stable() -> None:
    a = normalize(
        fng_identity(), provider="fng", country="us", locale="american", seed="abc", index=0
    )
    b = normalize(
        fng_identity(), provider="fng", country="us", locale="american", seed="abc", index=0
    )
    assert a.id == b.id and a.email == b.email and a.phone == b.phone


# ---- providers ---------------------------------------------------------------


def _fng(handler: Any) -> FngProvider:
    client = httpx.Client(
        base_url="https://www.fakenamegenerator.com/api/v1", transport=httpx.MockTransport(handler)
    )
    return FngProvider(FNG_KEY, client)


def test_fng_requests_only_allowed_fields() -> None:
    seen: dict[str, Any] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["auth"] = req.headers["Authorization"]
        seen["params"] = dict(req.url.params)
        return httpx.Response(
            200,
            json={
                "data": [fng_identity(), fng_identity(id="1b8f1a8e-2f3c-4f39-9c1a-0d5c0e2b7a11")]
            },
            headers={"Credits-Free-Remaining": "98", "Credits-Balance": "0", "Request-Id": "req_1"},
        )

    profiles = _fng(handler).generate(IdentityRequest(count=2, seed="s-1"))
    assert seen["auth"] == f"Bearer {FNG_KEY}"
    assert seen["params"]["fields"] == FIELDS and seen["params"]["seed"] == "s-1"
    assert not FORBIDDEN_FIELDS & set(FIELDS.split(","))
    assert len(profiles) == 2 and profiles[0].provider_request_id == "req_1"


def test_fng_quota_headers_and_account() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/account"):
            return httpx.Response(
                200,
                json={
                    "credits": {"balance": 5, "free_remaining_today": 40, "free_per_day": 100},
                    "validations": {"free_remaining_today": 1000},
                },
            )
        return httpx.Response(
            200, json={"data": [fng_identity()]}, headers={"Credits-Free-Remaining": "41"}
        )

    fng = _fng(handler)
    fng.generate(IdentityRequest())
    assert fng.last_quota is not None and fng.last_quota.identities_free_remaining == 41
    q = fng.quota()
    assert (q.identities_free_remaining, q.identities_free_per_day, q.credit_balance) == (
        40,
        100,
        5,
    )


def test_fng_problem_details_become_errors() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            402,
            json={
                "code": "insufficient-credits",
                "detail": "Not enough credits.",
                "credits_needed": 50,
                "balance": 0,
                "free_remaining_today": 10,
            },
        )

    with pytest.raises(FngError) as exc:
        _fng(handler).generate(IdentityRequest(count=50))
    assert exc.value.code == "insufficient-credits"
    assert "nothing was charged" in str(exc.value)


def test_request_validation() -> None:
    with pytest.raises(ValueError):
        IdentityRequest(count=101).validate()
    with pytest.raises(ValueError):
        IdentityRequest(seed="bad seed!").validate()


def test_local_provider_is_repeatable_and_offline() -> None:
    a = LocalProvider().generate(IdentityRequest(count=3, seed="demo"))
    b = LocalProvider().generate(IdentityRequest(count=3, seed="demo"))
    assert [p.name.full for p in a] == [p.name.full for p in b]
    assert [p.id for p in a] == [p.id for p in b]
    assert all(p.provider == "local" and not p.attribution for p in a)


def test_biography_is_deterministic_and_labelled() -> None:
    p = LocalProvider().generate(IdentityRequest(seed="bio"))[0]
    assert biography(p) == biography(p)
    assert "Fictional character" in biography(p)
