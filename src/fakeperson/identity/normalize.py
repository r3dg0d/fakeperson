"""Turn provider identity data into a sanitised synthetic Profile.

Only allow-listed fields are kept. Contact details are always replaced with
reserved, non-contactable values; mother's maiden name, passwords, national
IDs and card data are never stored even if a provider returns them.
"""

from __future__ import annotations

import hashlib
import random
import uuid
from datetime import UTC, date, datetime
from typing import Any

from fakeperson.identity.contact import has_reserved_phone_range, reserved_email, reserved_phone
from fakeperson.identity.models import (
    FNG_ATTRIBUTION,
    GEONAMES_ATTRIBUTION,
    GEONAMES_COUNTRIES,
    Address,
    Name,
    Profile,
)

_NS = uuid.UUID("6f1d2c1e-6a1b-4b8e-9b51-2b4f3f7c9a10")


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def profile_id(provider: str, seed: str | None, index: int, provider_id: str | None) -> str:
    """Seeded generation gives stable ids; otherwise random."""
    if seed is not None:
        return str(uuid.uuid5(_NS, f"{provider}:{seed}:{index}"))
    if provider_id:
        return str(uuid.uuid5(_NS, f"{provider}:id:{provider_id}"))
    return str(uuid.uuid4())


def _rng_for(pid: str) -> random.Random:
    return random.Random(int.from_bytes(hashlib.sha256(pid.encode()).digest()[:8], "big"))  # noqa: S311


def _str(v: Any) -> str | None:
    return v.strip() if isinstance(v, str) and v.strip() else None


def _age(birthday: str | None, today: date | None = None) -> int | None:
    if not birthday:
        return None
    try:
        b = date.fromisoformat(birthday)
    except ValueError:
        return None
    t = today or date.today()
    return t.year - b.year - ((t.month, t.day) < (b.month, b.day))


def normalize(
    raw: dict[str, Any],
    *,
    provider: str,
    country: str,
    locale: str,
    seed: str | None,
    index: int,
    request_id: str | None = None,
) -> Profile:
    pid = profile_id(provider, seed, index, _str(raw.get("id")))
    rng = _rng_for(pid)
    n = raw.get("name") or {}
    first = _str(n.get("first")) or "Alex"
    last = _str(n.get("last")) or "Example"
    name = Name(
        first=first,
        last=last,
        full=_str(n.get("full")) or f"{first} {last}",
        title=_str(n.get("title")),
        middle_initial=_str(n.get("middle_initial")),
    )
    b = raw.get("birthday") or {}
    birthday = _str(b.get("date")) if isinstance(b, dict) else None
    a = raw.get("address")
    address = None
    if isinstance(a, dict) and _str(a.get("street")):
        address = Address(
            street=str(a["street"]),
            city=_str(a.get("city")),
            state=_str(a.get("state")),
            postal_code=_str(a.get("postal_code")),
            country_code=(_str(a.get("country_code")) or country[:2]).upper(),
            lines=[str(x) for x in a.get("lines") or [] if isinstance(x, str)],
            district=_str(a.get("district")),
        )
    notes: list[str] = []
    username = _str(raw.get("username"))
    email = reserved_email(first, last, username, rng)
    notes.append("email uses an RFC 2606 reserved domain and cannot receive mail")
    p = raw.get("phone") or {}
    phone = reserved_phone(country, _str(p.get("number")) if isinstance(p, dict) else None, rng)
    if phone is None:
        notes.append(
            f"phone omitted: no regulator-reserved fictional number range is known for '{country}'"
        )
    else:
        notes.append(f"phone is in a range reserved for fiction ({phone.reserved_range})")
    h = raw.get("height") or {}
    w = raw.get("weight") or {}
    attribution: list[dict[str, str]] = []
    if provider == "fng":
        attribution.append(dict(FNG_ATTRIBUTION))
        if country.split("-")[0] in GEONAMES_COUNTRIES:
            attribution.append(dict(GEONAMES_ATTRIBUTION))
    return Profile(
        id=pid,
        created_at=now_iso(),
        provider=provider,
        seed=seed,
        country=country,
        locale=locale,
        name=name,
        gender=_str(raw.get("gender")),
        birthday=birthday,
        age=_age(birthday),
        address=address,
        email=email,
        phone=phone,
        username=username,
        occupation=_str(raw.get("occupation")),
        company=_str(raw.get("company")),
        height_cm=h.get("cm") if isinstance(h, dict) and isinstance(h.get("cm"), int) else None,
        weight_kg=float(w["kg"])
        if isinstance(w, dict) and isinstance(w.get("kg"), int | float)
        else None,
        favorite_color=_str(raw.get("favorite_color")),
        zodiac_sign=_str(raw.get("zodiac_sign")),
        notes=notes,
        attribution=attribution,
        provider_request_id=request_id,
    )


__all__ = ["has_reserved_phone_range", "normalize", "now_iso", "profile_id"]
