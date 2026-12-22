"""Cost estimation and the local spending ledger.

Every paid submission is estimated from fal.ai's official unit price before it
is sent. The estimate is recorded in a private JSONL ledger; a request that
fal.ai says never ran (cancelled while queued, or a server error, which fal.ai
does not charge) is credited back. A job is refused when the total would pass
the configured limit, or when its cost cannot be estimated.
"""

from __future__ import annotations

import fcntl
import json
import math
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fakeperson.identity.normalize import now_iso
from fakeperson.images.schema import SIZE_PRESETS
from fakeperson.storage import append_line, data_dir, private_dir


@dataclass(frozen=True)
class Price:
    endpoint_id: str
    unit_price: float
    unit: str
    currency: str


@dataclass(frozen=True)
class Estimate:
    units: float
    unit: str
    unit_price: float
    currency: str
    cost: float
    basis: str


class BudgetError(RuntimeError):
    pass


class UnpredictableUnit(BudgetError):
    """The billing unit says nothing about what one request costs."""


# Booked on top of a fal.ai estimate that is only approximate, so the spending
# limit still holds when the bill comes out somewhat higher.
APPROXIMATE_MARGIN = 0.25


def request_estimate(endpoint_id: str, cost: float, approximate: bool) -> Estimate:
    """Estimate from fal.ai's own quote for this exact request."""
    basis = "fal.ai's quote for this request"
    if approximate:
        basis += f" (${cost:.4f}, approximate) plus a {APPROXIMATE_MARGIN:.0%} margin"
        cost *= 1 + APPROXIMATE_MARGIN
    if not math.isfinite(cost) or cost <= 0:
        raise BudgetError(f"{endpoint_id}: fal.ai gave no usable cost estimate; refusing to submit")
    cost = math.ceil(cost * 1e6 - 1e-6) / 1e6
    return Estimate(1, "request", cost, "USD", cost, basis)


def _dims(values: dict[str, Any]) -> tuple[int, int] | None:
    size = values.get("image_size")
    if isinstance(size, dict):
        w, h = size.get("width"), size.get("height")
        if isinstance(w, int) and isinstance(h, int):
            return w, h
        return None
    if isinstance(size, str):
        return SIZE_PRESETS.get(size)
    return None


def estimate(price: Price, values: dict[str, Any], defaults: dict[str, Any]) -> Estimate:
    merged = {**defaults, **values}
    n = merged.get("num_images", 1)
    n = n if isinstance(n, int) and n > 0 else 1
    unit = price.unit.strip().lower()
    if unit in ("image", "images"):
        units: float = n
        basis = f"{n} image(s)"
    elif unit in ("megapixel", "megapixels", "mp", "1m pixels"):
        dims = _dims(merged)
        if dims is None:
            raise BudgetError(
                f"{price.endpoint_id} is billed per megapixel but the image size is unknown; "
                "choose an image_size preset or width/height"
            )
        mp = math.ceil(dims[0] * dims[1] / 1_000_000)
        units = mp * n
        basis = f"{n} image(s) x {mp} MP ({dims[0]}x{dims[1]}, rounded up)"
    else:
        raise UnpredictableUnit(
            f"{price.endpoint_id} is billed per '{price.unit}', which fakeperson cannot estimate "
            "before running; refusing to submit"
        )
    return Estimate(
        units, unit, price.unit_price, price.currency, round(units * price.unit_price, 6), basis
    )


class Ledger:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or data_dir() / "spend.jsonl"

    def entries(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    def spent(self) -> float:
        return round(sum(float(e.get("amount", 0)) for e in self.entries()), 6)

    def check(self, est: Estimate, limit: float | None) -> None:
        if limit is None:
            raise BudgetError(
                "no spending limit is configured; set [fal] spend_limit_usd in config.toml "
                "before running paid jobs"
            )
        if est.currency.upper() != "USD":
            raise BudgetError(f"price is in {est.currency}; the limit is in USD")
        total = self.spent() + est.cost
        if total > limit + 1e-9:
            raise BudgetError(
                f"estimated ${est.cost:.4f} would bring spending to ${total:.4f}, "
                f"over the ${limit:.2f} limit (spent so far ${self.spent():.4f})"
            )

    def record(self, kind: str, amount: float, **fields: Any) -> None:
        entry = {"ts": now_iso(), "kind": kind, "amount": round(amount, 6), **fields}
        append_line(self.path, json.dumps(entry, sort_keys=True))

    @contextmanager
    def _locked(self) -> Iterator[None]:
        private_dir(self.path.parent)
        lock = self.path.with_suffix(".lock")
        fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def reserve(self, est: Estimate, limit: float | None, **fields: Any) -> None:
        """Check the limit and record the estimate as one atomic step."""
        with self._locked():
            self.check(est, limit)
            self.record(
                "reserve",
                est.cost,
                units=est.units,
                unit=est.unit,
                unit_price=est.unit_price,
                currency=est.currency,
                basis=est.basis,
                **fields,
            )

    def refund(self, amount: float, reason: str, **fields: Any) -> None:
        with self._locked():
            self.record("refund", -abs(amount), reason=reason, **fields)
