"""Seeded fictional biographies built from a profile's own fields.

Deterministic: the same profile id and seed always give the same text. No
network or model is involved.
"""

from __future__ import annotations

import hashlib
import random

from fakeperson.identity.models import Profile

_OPENERS = (
    "{first} grew up in {city}",
    "Raised in {city}, {first}",
    "{first} has lived around {city} for most of {their} life",
)
_WORK = (
    "and now works as {an} {occupation}",
    "and spends {their} working days as {an} {occupation}",
    "and settled into a career as {an} {occupation}",
)
_HOBBIES = (
    "restoring old bicycles",
    "long-distance hiking",
    "amateur astronomy",
    "baking sourdough",
    "community theatre",
    "birdwatching",
    "playing in a local chess club",
    "learning languages",
    "volunteering at the library",
    "photographing old buildings",
)
# (he/she form, they form)
_TRAITS = (
    ("is known for being punctual", "are known for being punctual"),
    ("keeps a meticulous notebook", "keep a meticulous notebook"),
    ("rarely turns down a board game", "rarely turn down a board game"),
    ("always has a playlist ready", "always have a playlist ready"),
    ("collects postcards from friends", "collect postcards from friends"),
)


def _rng(profile: Profile) -> random.Random:
    key = f"{profile.id}:{profile.seed or ''}".encode()
    return random.Random(int.from_bytes(hashlib.sha256(key).digest()[:8], "big"))  # noqa: S311


def _article(word: str) -> str:
    return "an" if word[:1].lower() in "aeiou" else "a"


def biography(profile: Profile) -> str:
    rng = _rng(profile)
    their = {"male": "his", "female": "her"}.get(profile.gender or "", "their")
    first = profile.name.first
    city = (
        profile.address.city if profile.address and profile.address.city else None
    ) or "a small town"
    occupation = (profile.occupation or "").strip().lower()
    opener = rng.choice(_OPENERS).format(first=first, city=city, their=their)
    parts = [opener]
    if occupation:
        parts.append(
            rng.choice(_WORK).format(their=their, an=_article(occupation), occupation=occupation)
        )
    sentence = " ".join(parts) + "."
    hobbies = rng.sample(_HOBBIES, 2)
    pronoun = {"male": "He", "female": "She"}.get(profile.gender or "", "They")
    singular, plural = rng.choice(_TRAITS)
    trait = plural if pronoun == "They" else singular
    return (
        f"{sentence} Outside work, {first} enjoys {hobbies[0]} and {hobbies[1]}. "
        f"{pronoun} {trait}. "
        "(Fictional character; any resemblance to real people is coincidental.)"
    )
