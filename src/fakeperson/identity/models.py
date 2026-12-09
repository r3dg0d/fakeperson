"""The synthetic profile record shared by every identity provider."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

SCHEMA = "fakeperson.profile/v1"

FNG_ATTRIBUTION = {
    "source": "Fake Name Generator, https://www.fakenamegenerator.com/",
    "license": "CC-BY-4.0",
}
GEONAMES_ATTRIBUTION = {
    "source": "GeoNames, https://www.geonames.org/",
    "license": "CC-BY-4.0",
}
# Countries whose addresses Fake Name Generator says come from GeoNames
# (credit GeoNames too when sharing those addresses).
GEONAMES_COUNTRIES = frozenset(
    "al ar bd bg cl cn co hr do gh in id ie jp lv lt lu my mt mx ng pk pe ph ro ru rs sg sk "
    "kr tr ua".split()
)


@dataclass
class Name:
    first: str
    last: str
    full: str
    title: str | None = None
    middle_initial: str | None = None


@dataclass
class Address:
    street: str
    city: str | None
    state: str | None
    postal_code: str | None
    country_code: str
    lines: list[str] = field(default_factory=list)
    district: str | None = None


@dataclass
class Phone:
    number: str
    country_code: str
    # Which reserved/fictional numbering range the number belongs to.
    reserved_range: str


@dataclass
class Profile:
    id: str
    created_at: str
    provider: str
    seed: str | None
    country: str
    locale: str
    name: Name
    gender: str | None
    birthday: str | None
    age: int | None
    address: Address | None
    email: str | None
    phone: Phone | None
    username: str | None = None
    occupation: str | None = None
    company: str | None = None
    height_cm: int | None = None
    weight_kg: float | None = None
    favorite_color: str | None = None
    zodiac_sign: str | None = None
    bio: str | None = None
    # Notes on what was replaced or omitted, e.g. a phone with no reserved range.
    notes: list[str] = field(default_factory=list)
    attribution: list[dict[str, str]] = field(default_factory=list)
    provider_request_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"schema": SCHEMA, "synthetic": True}
        out.update(asdict(self))
        return out

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Profile:
        if d.get("schema") != SCHEMA or d.get("synthetic") is not True:
            raise ValueError("not a synthetic fakeperson profile")
        data = {k: v for k, v in d.items() if k not in ("schema", "synthetic")}
        data["name"] = Name(**data["name"])
        data["address"] = Address(**data["address"]) if data.get("address") else None
        data["phone"] = Phone(**data["phone"]) if data.get("phone") else None
        return cls(**data)
