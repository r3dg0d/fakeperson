from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def isolated_xdg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test gets its own config/data dirs and no real keys."""
    for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
        monkeypatch.setenv(var, str(tmp_path / var.lower()))
    for var in ("FAL_KEY", "FNG_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path


@pytest.fixture
def schnell_models() -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / "fal_models_flux_schnell.json").read_text())
    return data


def fng_identity(**over: Any) -> dict[str, Any]:
    """A response item shaped like the documented /identities example."""
    item: dict[str, Any] = {
        "id": "0b8f1a8e-2f3c-4f39-9c1a-0d5c0e2b7a11",
        "seed": None,
        "name_set": "american",
        "country": "us",
        "name": {
            "title": "Ms.",
            "first": "Carol",
            "middle_initial": "J",
            "last": "Rivera",
            "full": "Carol J. Rivera",
            "mothers_maiden": "Holt",
        },
        "gender": "female",
        "birthday": {"date": "1990-04-12", "age": 36},
        "address": {
            "street": "4100 Elm Street",
            "city": "Springfield",
            "state": "IL",
            "postal_code": "62701",
            "district": None,
            "country_code": "US",
            "lines": ["4100 Elm Street", "Springfield, IL 62701"],
            "latitude": 39.8,
            "longitude": -89.6,
        },
        "phone": {"number": "217-555-8812", "country_code": "+1"},
        "email": "CarolJRivera@fakemail.example",
        "username": "Wheresitsays",
        "password": "aeTh2ooQu",
        "national_id": {"type": "SSN", "value": "215-16-1234"},
        "credit_card": {
            "network": "Visa",
            "number": "4111111111111111",
            "expires": "2029-10",
            "cvv": "103",
            "test_card_for": "stripe",
        },
        "occupation": "Dental hygienist",
        "company": "Brightview",
        "height": {"cm": 168, "in": 66},
        "weight": {"kg": 61.2, "lb": 134.9},
        "favorite_color": "Green",
        "zodiac_sign": "Aries",
    }
    item.update(over)
    return item
