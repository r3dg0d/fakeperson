"""Offline provider: small built-in lists, no network, no key.

Useful for tests, CI and quick placeholders. Names are common given names and
surnames; streets and cities are invented. Seeded requests are repeatable.
"""

from __future__ import annotations

import hashlib
import random
from datetime import date, timedelta
from typing import Any

from fakeperson.identity.models import Profile
from fakeperson.identity.normalize import normalize
from fakeperson.identity.provider import IdentityRequest, Quota

_FIRST = {
    "male": (
        "James",
        "Daniel",
        "Marcus",
        "Owen",
        "Samuel",
        "Leo",
        "Adrian",
        "Felix",
        "Hugo",
        "Theo",
    ),
    "female": ("Clara", "Maya", "Iris", "Nora", "Elena", "Ruth", "Ada", "Lena", "Julia", "Hazel"),
}
_LAST = (
    "Holloway",
    "Brennan",
    "Whitlock",
    "Carver",
    "Ashby",
    "Lindqvist",
    "Moreau",
    "Kessler",
    "Okafor",
    "Varga",
    "Castell",
    "Prentice",
)
_STREETS = (
    "Lantern Way",
    "Quarry Lane",
    "Fernhollow Road",
    "Old Mill Street",
    "Juniper Court",
    "Harbor View Drive",
    "Brookstone Avenue",
)
_CITIES = ("Eastbridge", "Millbrook Falls", "Port Ashby", "Glenwick", "Redfern Hollow")
_JOBS = (
    "Archivist",
    "Civil engineer",
    "Pastry chef",
    "Ferry pilot",
    "Museum guide",
    "Software tester",
    "Botanist",
    "Sound technician",
)
_COLORS = ("Teal", "Amber", "Crimson", "Olive", "Indigo", "Silver")


class LocalProvider:
    name = "local"

    def generate(self, request: IdentityRequest) -> list[Profile]:
        request.validate()
        base = request.seed or hashlib.sha256(random.randbytes(16)).hexdigest()[:16]  # noqa: S311
        out = []
        for i in range(request.count):
            rng = random.Random(f"{base}:{i}")  # noqa: S311
            gender = (
                request.gender if request.gender != "random" else rng.choice(("male", "female"))
            )
            first, last = rng.choice(_FIRST[gender]), rng.choice(_LAST)
            age = rng.randint(request.min_age, request.max_age)
            born = date.today() - timedelta(days=age * 365 + rng.randrange(365))
            city = rng.choice(_CITIES)
            raw: dict[str, Any] = {
                "name": {"first": first, "last": last, "full": f"{first} {last}"},
                "gender": gender,
                "birthday": {"date": born.isoformat()},
                "address": {
                    "street": f"{rng.randint(1, 999)} {rng.choice(_STREETS)}",
                    "city": city,
                    "state": None,
                    "postal_code": None,
                    "country_code": request.country[:2],
                    "lines": [],
                },
                "username": f"{first}{last}{rng.randint(10, 99)}".lower(),
                "occupation": rng.choice(_JOBS),
                "favorite_color": rng.choice(_COLORS),
                "height": {"cm": rng.randint(150, 195)},
            }
            profile = normalize(
                raw,
                provider=self.name,
                country=request.country,
                locale=request.name_set,
                seed=request.seed,
                index=i,
            )
            profile.notes.append("local provider: streets and cities are invented")
            out.append(profile)
        return out

    def quota(self) -> Quota | None:
        return None
