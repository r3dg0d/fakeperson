"""Portrait generation for a saved character (fal.ai + budget + library)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fakeperson import __version__
from fakeperson.identity.normalize import now_iso
from fakeperson.images.budget import (
    BudgetError,
    Estimate,
    Ledger,
    UnpredictableUnit,
    estimate,
    request_estimate,
)
from fakeperson.images.fal import FalClient, FalError, JobEvent, JobResult
from fakeperson.images.provenance import label
from fakeperson.images.schema import ModelSchema, validate_input
from fakeperson.library import Character, Library, Portrait

_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/jpg": "jpg", "image/webp": "webp"}


def default_prompt(ch: Character) -> str:
    p = ch.profile
    who = {"male": "man", "female": "woman"}.get(p.gender or "", "person")
    age = f"{p.age}-year-old " if p.age is not None else ""
    job = f", who works as {p.occupation.lower()}" if p.occupation else ""
    extra = f" {ch.description.strip()}" if ch.description.strip() else ""
    return (
        f"Head-and-shoulders portrait photograph of a fictional {age}{who}{job}.{extra} "
        "Neutral background, soft natural light, realistic, not a real or famous person."
    )


@dataclass
class Plan:
    model: str
    values: dict[str, Any]
    estimate: Estimate
    schema: ModelSchema
    spent: float
    limit: float | None

    def to_dict(self) -> dict[str, Any]:
        e = self.estimate
        return {
            "model": self.model,
            "input": self.values,
            "estimate": {
                "cost": e.cost,
                "currency": e.currency,
                "units": e.units,
                "unit": e.unit,
                "unit_price": e.unit_price,
                "basis": e.basis,
            },
            "spent": self.spent,
            "limit": self.limit,
            "remaining_after": None
            if self.limit is None
            else round(self.limit - self.spent - e.cost, 6),
        }


class PortraitError(RuntimeError):
    pass


def plan(
    fal: FalClient,
    ledger: Ledger,
    ch: Character,
    model: str,
    params: dict[str, Any],
    limit: float | None,
    prompt: str | None = None,
    reference: bool = False,
) -> Plan:
    schema = fal.schema(model)
    if not schema.output_has_images:
        raise PortraitError(f"{model} does not return images")
    values: dict[str, Any] = {"prompt": prompt or default_prompt(ch), **params}
    if "num_images" not in values and "num_images" in schema.params:
        values["num_images"] = 1
    if reference:
        if not schema.accepts_reference_image:
            raise PortraitError(f"{model} does not take a reference image")
        ref = next((p for p in reversed(ch.portraits) if p.source_url), None)
        if ref is None:
            raise PortraitError("this character has no earlier portrait to use as a reference")
        values["image_url"] = ref.source_url
    # Character consistency: reuse the last seed unless one was given.
    if (
        "seed" in schema.params
        and "seed" not in values
        and ch.portraits
        and ch.portraits[-1].seed is not None
    ):
        values["seed"] = ch.portraits[-1].seed
    problems = validate_input(schema, values)
    if problems:
        raise PortraitError("; ".join(problems))
    defaults = {n: p.default for n, p in schema.params.items() if p.default is not None}
    try:
        est = estimate(fal.price(model), values, defaults)
    except UnpredictableUnit as unit:
        # e.g. billed per token: ask fal.ai to price this exact request
        try:
            est = request_estimate(model, *fal.quote(model, values))
        except FalError as exc:
            raise BudgetError(f"{unit} (no quote either: {exc})") from exc
    return Plan(model, values, est, schema, ledger.spent(), limit)


def run(
    fal: FalClient,
    ledger: Ledger,
    library: Library,
    ch: Character,
    pl: Plan,
    *,
    on_event: Callable[[JobEvent], None] | None = None,
    should_cancel: Callable[[], bool] = lambda: False,
    expiration_seconds: int | None = None,
) -> tuple[JobResult, list[Portrait]]:
    ledger.reserve(pl.estimate, pl.limit, endpoint_id=pl.model, character_id=ch.id)
    try:
        result = fal.run(
            pl.model,
            pl.values,
            on_event=on_event,
            should_cancel=should_cancel,
            expiration_seconds=expiration_seconds,
        )
    except FalError as exc:
        # The submit itself was rejected (4xx before any job existed): nothing ran.
        if exc.status is not None and 400 <= exc.status < 500 and exc.status != 422:
            ledger.refund(pl.estimate.cost, f"rejected: {exc}", endpoint_id=pl.model)
        raise
    if result.uncharged:
        ledger.refund(
            pl.estimate.cost,
            result.error_type or result.state,
            endpoint_id=pl.model,
            request_id=result.request_id,
        )
    if result.state != "succeeded" or not result.output:
        return result, []
    saved = []
    for img in result.output.get("images") or []:
        if not isinstance(img, dict) or not isinstance(img.get("url"), str):
            continue
        data, ctype = fal.download(img["url"])
        data, labelled = label(
            data, ctype, model=pl.model, character_id=ch.id, tool=f"fakeperson {__version__}"
        )
        seed = result.output.get("seed")
        saved.append(
            library.add_portrait(
                ch,
                data,
                _EXT.get(ctype, "img"),
                {
                    "model": pl.model,
                    "prompt": str(pl.values.get("prompt", "")),
                    "seed": seed if isinstance(seed, int) else None,
                    "params": {
                        k: v for k, v in pl.values.items() if k not in ("prompt", "image_url")
                    },
                    "request_id": result.request_id,
                    "created_at": now_iso(),
                    "content_type": ctype,
                    "labelled": labelled,
                    "estimated_cost": round(
                        pl.estimate.cost / max(1, len(result.output.get("images") or [])), 6
                    ),
                    "width": img.get("width") if isinstance(img.get("width"), int) else None,
                    "height": img.get("height") if isinstance(img.get("height"), int) else None,
                    "source_url": img["url"],
                },
            )
        )
    ch.settings["portrait"] = {"model": pl.model, "params": saved[-1].params if saved else {}}
    library.save(ch)
    return result, saved
