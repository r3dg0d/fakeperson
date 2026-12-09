"""Non-contactable test contact details.

Emails use the domains reserved for documentation by RFC 2606
(example.com/.net/.org), which never deliver mail. Phone numbers are drawn
only from ranges a national regulator reserves for fiction and drama; for
countries without such a range the phone is omitted rather than invented.
"""

from __future__ import annotations

import random
import re
import unicodedata
from collections.abc import Callable

from fakeperson.identity.models import Phone

EMAIL_DOMAINS = ("example.com", "example.net", "example.org")


def _ascii_slug(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", ".", norm.lower()).strip(".")


def reserved_email(first: str, last: str, username: str | None, rng: random.Random) -> str:
    local = _ascii_slug(username or "") or _ascii_slug(f"{first} {last}") or "person"
    return f"{local[:48]}@{rng.choice(EMAIL_DOMAINS)}"


def _nanp(rng: random.Random, area: str) -> Phone:
    # NANPA: 555-0100 through 555-0199 are reserved for fictional use.
    return Phone(f"({area}) 555-01{rng.randrange(100):02d}", "+1", "NANP 555-0100..0199")


def _area_code(provider_number: str | None) -> str:
    digits = re.sub(r"\D", "", provider_number or "")
    if len(digits) == 11 and digits[0] == "1":
        digits = digits[1:]
    area = digits[:3]
    # Fall back to 555 if the provider's area code is not a plausible NANP code.
    return area if len(area) == 3 and area[0] not in "01" else "555"


def _gb(rng: random.Random, _: str | None) -> Phone:
    # Ofcom: 07700 900000 to 07700 900999 are reserved for drama.
    return Phone(f"07700 900{rng.randrange(1000):03d}", "+44", "Ofcom drama 07700 900xxx")


def _au(rng: random.Random, _: str | None) -> Phone:
    # ACMA: (0x) 5550 xxxx is reserved for creative works in each geographic area.
    area = rng.choice(("02", "03", "07", "08"))
    n = rng.randrange(10000)
    return Phone(f"({area}) 5550 {n:04d}", "+61", "ACMA fiction (0x) 5550 xxxx")


def _fr(rng: random.Random, _: str | None) -> Phone:
    # ARCEP: 01 99 00 xx xx is reserved for fiction.
    n = rng.randrange(10000)
    return Phone(f"01 99 00 {n // 100:02d} {n % 100:02d}", "+33", "ARCEP fiction 01 99 00 xx xx")


_RANGES: dict[str, Callable[[random.Random, str | None], Phone]] = {
    "us": lambda rng, p: _nanp(rng, _area_code(p)),
    "ca": lambda rng, p: _nanp(rng, _area_code(p)),
    "gb": _gb,
    "au": _au,
    "fr": _fr,
}


def base_country(code: str) -> str:
    """'jp-jpan' -> 'jp'."""
    return code.lower().split("-", 1)[0]


def reserved_phone(country: str, provider_number: str | None, rng: random.Random) -> Phone | None:
    make = _RANGES.get(base_country(country))
    return make(rng, provider_number) if make else None


def has_reserved_phone_range(country: str) -> bool:
    return base_country(country) in _RANGES
