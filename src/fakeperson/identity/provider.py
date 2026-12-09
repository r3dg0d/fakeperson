"""Identity provider interface."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from fakeperson.identity.models import Profile


@dataclass(frozen=True)
class IdentityRequest:
    count: int = 1
    country: str = "us"
    name_set: str = "american"
    gender: str = "random"
    min_age: int = 19
    max_age: int = 85
    seed: str | None = None
    state: str | None = None

    def validate(self, max_count: int = 100) -> None:
        if not 1 <= self.count <= max_count:
            raise ValueError(f"count must be between 1 and {max_count}")
        if self.gender not in ("random", "male", "female"):
            raise ValueError("gender must be random, male or female")
        if not 0 <= self.min_age <= self.max_age <= 100:
            raise ValueError("ages must satisfy 0 <= min_age <= max_age <= 100")
        if self.seed is not None and not _valid_seed(self.seed):
            raise ValueError("seed: up to 64 letters, digits, '-' and '_'")


def _valid_seed(seed: str) -> bool:
    return 0 < len(seed) <= 64 and all(c.isascii() and (c.isalnum() or c in "-_") for c in seed)


@dataclass(frozen=True)
class Quota:
    """Remaining provider allowance; None means the provider did not say."""

    identities_free_remaining: int | None
    identities_free_per_day: int | None
    credit_balance: int | None
    validations_free_remaining: int | None = None


class IdentityProvider(Protocol):
    name: str

    def generate(self, request: IdentityRequest) -> list[Profile]: ...

    def quota(self) -> Quota | None: ...
