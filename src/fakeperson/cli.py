"""fakeperson command line.

Exit codes: 0 ok, 1 error, 2 usage, 3 refused (budget, approval or quota),
4 provider error, 130 interrupted.
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from types import FrameType
from typing import Any

from fakeperson import __version__
from fakeperson.config import ConfigError, Settings, load_secrets, load_settings, redact
from fakeperson.identity.bio import biography
from fakeperson.identity.fng import FngError, FngProvider
from fakeperson.identity.local import LocalProvider
from fakeperson.identity.provider import IdentityProvider, IdentityRequest
from fakeperson.images.budget import BudgetError, Ledger
from fakeperson.images.fal import FalClient, FalError, JobEvent
from fakeperson.images.schema import SIZE_PRESETS, SchemaError
from fakeperson.library import Character, Library, LibraryError, valid_tag, write_export
from fakeperson.portrait import PortraitError, plan, run

EXIT_OK, EXIT_ERR, EXIT_USAGE, EXIT_REFUSED, EXIT_PROVIDER, EXIT_INT = 0, 1, 2, 3, 4, 130


class Ctx:
    def __init__(self, args: argparse.Namespace) -> None:
        self.json: bool = args.json
        self.settings: Settings = load_settings()
        self.secrets = load_secrets()
        self.library = Library()
        self.ledger = Ledger()

    def emit(self, kind: str, payload: dict[str, Any], text: Callable[[], str]) -> None:
        if self.json:
            print(
                json.dumps(
                    {"kind": f"fakeperson.{kind}", "version": __version__, **payload},
                    ensure_ascii=False,
                )
            )
        else:
            print(text())

    def identity_provider(self, name: str | None) -> IdentityProvider:
        name = name or self.settings.identity.provider
        if name == "local":
            return LocalProvider()
        key = self.secrets.get("FNG_API_KEY")
        if not key:
            raise FngError(
                "unauthorized",
                "FNG_API_KEY is not configured (use --provider local for offline data)",
            )
        return FngProvider(key)

    def fal(self, need_key: bool = True) -> FalClient:
        key = self.secrets.get("FAL_KEY")
        if need_key and not key:
            raise FalError("FAL_KEY is not configured", kind="unauthorized")
        return FalClient(key)


# ---- helpers ---------------------------------------------------------------


def _request(args: argparse.Namespace, s: Settings, count: int) -> IdentityRequest:
    return IdentityRequest(
        count=count,
        country=(args.country or s.identity.country).lower(),
        name_set=args.name_set or s.identity.name_set,
        gender=args.gender,
        min_age=args.min_age if args.min_age is not None else s.identity.min_age,
        max_age=args.max_age if args.max_age is not None else s.identity.max_age,
        seed=args.seed,
        state=args.state,
    )


def _profile_line(c: Character) -> str:
    p = c.profile
    star = "*" if c.favorite else " "
    tags = f"  [{', '.join(c.tags)}]" if c.tags else ""
    age = f", {p.age}" if p.age is not None else ""
    job = p.occupation or ""
    return f"{star} {c.id[:8]}  {p.name.full}{age}  {job}  {len(c.portraits)} portrait(s){tags}"


def _parse_value(raw: str) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def _params(args: argparse.Namespace) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in args.param or []:
        k, sep, v = item.partition("=")
        if not sep or not k:
            raise ValueError(f"--param expects KEY=VALUE, got {item!r}")
        out[k] = _parse_value(v)
    if args.size:
        if "x" in args.size and args.size not in SIZE_PRESETS:
            w, _, h = args.size.partition("x")
            out["image_size"] = {"width": int(w), "height": int(h)}
        else:
            out["image_size"] = args.size
    if args.aspect_ratio:
        out["aspect_ratio"] = args.aspect_ratio
    if args.seed is not None:
        out["seed"] = args.seed
    if args.num_images is not None:
        out["num_images"] = args.num_images
    return out


# ---- commands --------------------------------------------------------------


def cmd_identity(ctx: Ctx, args: argparse.Namespace) -> int:
    provider = ctx.identity_provider(args.provider)
    req = _request(args, ctx.settings, args.count)
    profiles = provider.generate(req)
    chars = []
    for p in profiles:
        if args.bio:
            p.bio = biography(p)
        ch = Character(
            profile=p,
            tags=[valid_tag(t) for t in args.tag or []],
            description=args.description or "",
            settings={"identity": asdict(req)},
        )
        if p.seed:
            ch.seed_history.append({"kind": "identity", "seed": p.seed, "at": p.created_at})
        chars.append(ch)
        if args.save:
            ctx.library.save(ch)
    quota = getattr(provider, "last_quota", None)
    ctx.emit(
        "identities",
        {
            "saved": bool(args.save),
            "count": len(chars),
            "characters": [c.to_dict() for c in chars],
            "quota": asdict(quota) if quota else None,
        },
        lambda: "\n".join(
            [_profile_line(c) for c in chars]
            + ([f"saved {len(chars)} character(s)"] if args.save else ["(not saved; use --save)"])
        ),
    )
    return EXIT_OK


def cmd_bio(ctx: Ctx, args: argparse.Namespace) -> int:
    ch = ctx.library.get(args.id)
    ch.profile.bio = biography(ch.profile)
    ctx.library.save(ch)
    ctx.emit("bio", {"id": ch.id, "bio": ch.profile.bio}, lambda: ch.profile.bio or "")
    return EXIT_OK


def cmd_models_search(ctx: Ctx, args: argparse.Namespace) -> int:
    models, cursor = ctx.fal(need_key=False).search_models(
        args.query, None if args.category == "any" else args.category, args.limit, args.cursor
    )
    ctx.emit(
        "models",
        {"models": [m.to_dict() for m in models], "next_cursor": cursor},
        lambda: (
            "\n".join(
                f"{m.endpoint_id:48} {m.category or '':16} {m.license_type or '':10} {m.name}"
                for m in models
            )
            or "no models found"
        ),
    )
    return EXIT_OK


def cmd_models_show(ctx: Ctx, args: argparse.Namespace) -> int:
    fal = ctx.fal(need_key=False)
    schema = fal.schema(args.model)
    price = None
    price_error = None
    if ctx.secrets.get("FAL_KEY"):
        try:
            price = asdict(fal.price(args.model))
        except FalError as exc:
            price_error = str(exc)
    else:
        price_error = "FAL_KEY not configured; price needs an API key"
    ctx.emit(
        "model",
        {"schema": schema.to_dict(), "price": price, "price_error": price_error},
        lambda: "\n".join(
            [
                f"{args.model}  price: {price['unit_price']} {price['currency']} "
                f"per {price['unit']}"
                if price
                else f"{args.model}  price: unknown ({price_error})"
            ]
            + [
                f"  {p.name}{'*' if p.required else ''}: {'/'.join(p.types)}"
                + (f" default={p.default!r}" if p.default is not None else "")
                + (f" one of {p.enum}" if p.enum else "")
                + (
                    f" range [{p.minimum}, {p.maximum}]"
                    if p.minimum is not None or p.maximum is not None
                    else ""
                )
                for p in schema.params.values()
            ]
        ),
    )
    return EXIT_OK


def cmd_portrait(ctx: Ctx, args: argparse.Namespace) -> int:
    model = args.model or ctx.settings.fal.default_model
    if not model:
        raise PortraitError("choose a model with --model (see: fakeperson models search)")
    ch = ctx.library.get(args.id)
    fal = ctx.fal()
    limit = ctx.settings.fal.spend_limit_usd
    pl = plan(fal, ctx.ledger, ch, model, _params(args), limit, args.prompt, args.reference)
    if args.estimate:
        ctx.emit("estimate", pl.to_dict(), lambda: _estimate_text(pl.to_dict()))
        return EXIT_OK
    ctx.ledger.check(pl.estimate, limit)
    if not args.yes:
        if not sys.stdin.isatty():
            raise BudgetError("paid job needs approval: pass --yes after checking the estimate")
        print(_estimate_text(pl.to_dict()), file=sys.stderr)
        if input("Submit this paid job? [y/N] ").strip().lower() not in ("y", "yes"):
            print("not submitted", file=sys.stderr)
            return EXIT_REFUSED
    cancel = {"flag": False}

    def on_sigint(_sig: int, _frame: FrameType | None) -> None:
        cancel["flag"] = True

    old = signal.signal(signal.SIGINT, on_sigint)

    def on_event(ev: JobEvent) -> None:
        if args.progress:
            print(
                json.dumps(
                    {
                        "event": ev.kind,
                        "request_id": ev.request_id,
                        "queue_position": ev.queue_position,
                        "elapsed_s": ev.elapsed_s,
                    }
                ),
                file=sys.stderr,
                flush=True,
            )

    try:
        result, saved = run(
            fal,
            ctx.ledger,
            ctx.library,
            ch,
            pl,
            on_event=on_event,
            should_cancel=lambda: cancel["flag"],
            expiration_seconds=ctx.settings.fal.output_expiration_seconds,
        )
    finally:
        signal.signal(signal.SIGINT, old)
    payload = {
        "id": ch.id,
        "state": result.state,
        "request_id": result.request_id,
        "error": result.error,
        "error_type": result.error_type,
        "charged": "no"
        if result.uncharged
        else ("unknown" if result.state != "succeeded" else "estimated"),
        "estimate": pl.to_dict()["estimate"],
        "spent": ctx.ledger.spent(),
        "limit": limit,
        "portraits": [asdict(p) for p in saved],
        "paths": [str(ctx.library.portrait_path(ch, p)) for p in saved],
        "inference_time_s": result.inference_time_s,
    }
    ctx.emit("portrait", payload, lambda: _portrait_text(payload))
    if result.state == "cancelled":
        return EXIT_INT
    return EXIT_OK if result.state == "succeeded" else EXIT_PROVIDER


def _estimate_text(d: dict[str, Any]) -> str:
    e = d["estimate"]
    lim = (
        "no limit set"
        if d["limit"] is None
        else f"limit ${d['limit']:.2f}, spent ${d['spent']:.4f}"
    )
    return (
        f"{d['model']}: about ${e['cost']:.4f} {e['currency']} "
        f"({e['basis']} at {e['unit_price']} per {e['unit']}); {lim}"
    )


def _portrait_text(p: dict[str, Any]) -> str:
    if p["state"] == "succeeded":
        return (
            "\n".join(f"saved {path}" for path in p["paths"]) + f"\nspent so far ${p['spent']:.4f}"
        )
    return f"{p['state']}: {p['error'] or ''} (charged: {p['charged']})"


def cmd_library(ctx: Ctx, args: argparse.Namespace) -> int:
    lib = ctx.library
    action = args.action
    if action == "list":
        chars = lib.find(args.tag, args.favorites, args.query)
        ctx.emit(
            "library",
            {"characters": [c.to_dict() for c in chars]},
            lambda: "\n".join(_profile_line(c) for c in chars) or "library is empty",
        )
        return EXIT_OK
    if action == "export":
        chars = [lib.get(i) for i in args.ids] if args.ids else lib.find()
        data = lib.export(chars, args.format)
        if args.output:
            write_export(Path(args.output), data, force=args.force)
            ctx.emit(
                "export",
                {
                    "path": str(Path(args.output).resolve()),
                    "count": len(chars),
                    "format": args.format,
                },
                lambda: f"exported {len(chars)} character(s) to {args.output}",
            )
        else:
            sys.stdout.write(data.decode())
        return EXIT_OK
    ch = lib.get(args.id)
    if action == "show":
        ctx.emit(
            "character",
            ch.to_dict(),
            lambda: json.dumps(ch.to_dict(), indent=2, ensure_ascii=False),
        )
        return EXIT_OK
    if action == "delete":
        if not args.yes:
            raise BudgetError(
                f"deleting {ch.profile.name.full} ({ch.id}) and its "
                f"{len(ch.portraits)} portrait(s) needs --yes"
            )
        path = lib.delete(ch.id)
        ctx.emit("deleted", {"id": ch.id, "path": str(path)}, lambda: f"deleted {ch.id}")
        return EXIT_OK
    if action == "tag":
        for t in args.add or []:
            t = valid_tag(t)
            if t not in ch.tags:
                ch.tags.append(t)
        ch.tags = [t for t in ch.tags if t not in set(args.remove or [])]
    elif action == "favorite":
        ch.favorite = args.state == "on"
    elif action == "describe":
        ch.description = args.text[:2000]
    lib.save(ch)
    ctx.emit("character", ch.to_dict(), lambda: _profile_line(ch))
    return EXIT_OK


def cmd_quota(ctx: Ctx, args: argparse.Namespace) -> int:
    fng: dict[str, Any] = {"configured": "FNG_API_KEY" in ctx.secrets}
    if fng["configured"]:
        try:
            fng.update(asdict(FngProvider(ctx.secrets["FNG_API_KEY"]).quota()))
        except FngError as exc:
            fng["error"] = str(exc)
    fal: dict[str, Any] = {
        "configured": "FAL_KEY" in ctx.secrets,
        "spent": ctx.ledger.spent(),
        "limit": ctx.settings.fal.spend_limit_usd,
        "balance": None,
    }
    if fal["configured"]:
        try:
            fal["balance"] = ctx.fal().balance()
        except FalError as exc:
            fal["balance_error"] = str(exc)
    lim = fal["limit"]
    ctx.emit(
        "quota",
        {"fng": fng, "fal": fal},
        lambda: (
            (
                "Fake Name Generator: "
                f"{fng.get('identities_free_remaining', '?')} free identities left today"
                f" (balance {fng.get('credit_balance', '?')} credits)"
                if fng["configured"]
                else "Fake Name Generator: not configured"
            )
            + "\n"
            + (
                f"fal.ai: spent ${fal['spent']:.4f}"
                + (f" of ${lim:.2f}" if lim is not None else " (no limit set)")
                + (f", account balance ${fal['balance']:.2f}" if fal["balance"] is not None else "")
            )
        ),
    )
    return EXIT_OK


def cmd_usage(ctx: Ctx, args: argparse.Namespace) -> int:
    entries = ctx.ledger.entries()[-args.limit :]
    ctx.emit(
        "usage",
        {
            "spent": ctx.ledger.spent(),
            "limit": ctx.settings.fal.spend_limit_usd,
            "entries": entries,
        },
        lambda: (
            "\n".join(
                f"{e['ts']}  {e['kind']:8} {e['amount']:+.4f}  {e.get('endpoint_id', '')}"
                for e in entries
            )
            or "no paid jobs yet"
        ),
    )
    return EXIT_OK


def cmd_options(ctx: Ctx, args: argparse.Namespace) -> int:
    key = ctx.secrets.get("FNG_API_KEY", "unused")
    opts = FngProvider(key).options()
    ctx.emit(
        "options",
        opts,
        lambda: (
            "countries: "
            + " ".join(c.get("code", "") for c in opts.get("countries", []))
            + "\nname sets: "
            + " ".join(n.get("code", "") for n in opts.get("name_sets", []))
        ),
    )
    return EXIT_OK


def cmd_config(ctx: Ctx, args: argparse.Namespace) -> int:
    from fakeperson.config import config_path, secrets_path
    from fakeperson.storage import data_dir

    payload = {
        "config_file": str(config_path()),
        "secrets_file": str(secrets_path()),
        "data_dir": str(data_dir()),
        "keys_present": sorted(ctx.secrets),
        "settings": asdict(ctx.settings),
    }
    ctx.emit("config", payload, lambda: json.dumps(payload, indent=2))
    return EXIT_OK


# ---- parser ----------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="fakeperson",
        description="Synthetic, clearly labelled fictional characters and test data.",
    )
    p.add_argument("--version", action="version", version=f"fakeperson {__version__}")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    sub = p.add_subparsers(dest="command", required=True)

    def identity_opts(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--provider", choices=("fng", "local"))
        sp.add_argument("--country", help="ISO code, e.g. us, gb, jp-jpan")
        sp.add_argument("--name-set", dest="name_set")
        sp.add_argument("--state")
        sp.add_argument("--gender", choices=("random", "male", "female"), default="random")
        sp.add_argument("--min-age", type=int)
        sp.add_argument("--max-age", type=int)
        sp.add_argument("--seed", help="repeatable generation (letters, digits, - and _)")

    sp = sub.add_parser("identity", help="generate fictional profiles")
    identity_opts(sp)
    sp.add_argument("-n", "--count", type=int, default=1)
    sp.add_argument("--save", action="store_true", help="add them to the library")
    sp.add_argument("--bio", action="store_true", help="add a fictional biography")
    sp.add_argument("--tag", action="append")
    sp.add_argument("--description")
    sp.set_defaults(func=cmd_identity)

    sp = sub.add_parser("bio", help="(re)generate a saved character's biography")
    sp.add_argument("id")
    sp.set_defaults(func=cmd_bio)

    sp = sub.add_parser("models", help="browse fal.ai image models")
    msub = sp.add_subparsers(dest="models_cmd", required=True)
    ms = msub.add_parser("search")
    ms.add_argument("query", nargs="?")
    ms.add_argument(
        "--category",
        default="text-to-image",
        help="text-to-image (default), image-to-image, or any",
    )
    ms.add_argument("--limit", type=int, default=20)
    ms.add_argument("--cursor")
    ms.set_defaults(func=cmd_models_search)
    mshow = msub.add_parser("show")
    mshow.add_argument("model")
    mshow.set_defaults(func=cmd_models_show)

    sp = sub.add_parser("portrait", help="generate a portrait for a saved character (paid)")
    sp.add_argument("id")
    sp.add_argument("--model")
    sp.add_argument("--prompt")
    sp.add_argument("--size", help="preset (square_hd, portrait_4_3, ...) or WIDTHxHEIGHT")
    sp.add_argument("--aspect-ratio", dest="aspect_ratio")
    sp.add_argument("--seed", type=int)
    sp.add_argument("--num-images", dest="num_images", type=int)
    sp.add_argument(
        "--param", action="append", help="model parameter KEY=VALUE (JSON values allowed)"
    )
    sp.add_argument(
        "--reference", action="store_true", help="use the last portrait as a reference image"
    )
    sp.add_argument("--estimate", action="store_true", help="show the cost estimate only")
    sp.add_argument("--yes", action="store_true", help="approve the estimated cost")
    sp.add_argument("--progress", action="store_true", help="JSON progress lines on stderr")
    sp.set_defaults(func=cmd_portrait)

    sp = sub.add_parser("library", help="saved characters")
    lsub = sp.add_subparsers(dest="action", required=True)
    ll = lsub.add_parser("list")
    ll.add_argument("--tag")
    ll.add_argument("--favorites", action="store_true")
    ll.add_argument("--query")
    for name in ("show", "delete"):
        x = lsub.add_parser(name)
        x.add_argument("id")
        if name == "delete":
            x.add_argument("--yes", action="store_true")
    lt = lsub.add_parser("tag")
    lt.add_argument("id")
    lt.add_argument("--add", action="append")
    lt.add_argument("--remove", action="append")
    lf = lsub.add_parser("favorite")
    lf.add_argument("id")
    lf.add_argument("state", choices=("on", "off"))
    ld = lsub.add_parser("describe")
    ld.add_argument("id")
    ld.add_argument("text")
    le = lsub.add_parser("export")
    le.add_argument("ids", nargs="*")
    le.add_argument("--format", choices=("json", "csv"), default="json")
    le.add_argument("-o", "--output")
    le.add_argument("--force", action="store_true")
    sp.set_defaults(func=cmd_library)

    sp = sub.add_parser("quota", help="provider allowances and spending")
    sp.set_defaults(func=cmd_quota)
    sp = sub.add_parser("usage", help="paid job ledger")
    sp.add_argument("--limit", type=int, default=50)
    sp.set_defaults(func=cmd_usage)
    sp = sub.add_parser("options", help="Fake Name Generator countries and name sets")
    sp.set_defaults(func=cmd_options)
    sp = sub.add_parser("config", help="show paths and settings (never key values)")
    sp.set_defaults(func=cmd_config)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    secrets: dict[str, str] = {}
    try:
        ctx = Ctx(args)
        secrets = ctx.secrets
        rc: int = args.func(ctx, args)
        return rc
    except BudgetError as exc:
        return _fail(args, "refused", str(exc), EXIT_REFUSED, secrets)
    except FngError as exc:
        code = EXIT_REFUSED if exc.code == "insufficient-credits" else EXIT_PROVIDER
        return _fail(args, exc.code, str(exc), code, secrets)
    except FalError as exc:
        return _fail(args, exc.kind or "fal", str(exc), EXIT_PROVIDER, secrets)
    except (ConfigError, LibraryError, PortraitError, SchemaError, ValueError) as exc:
        return _fail(args, "error", str(exc), EXIT_USAGE, secrets)
    except KeyboardInterrupt:
        return _fail(args, "interrupted", "interrupted", EXIT_INT, secrets)
    except OSError as exc:
        return _fail(args, "io", str(exc), EXIT_ERR, secrets)


def _fail(
    args: argparse.Namespace, code: str, message: str, rc: int, secrets: dict[str, str]
) -> int:
    message = redact(message, secrets)
    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "kind": "fakeperson.error",
                    "version": __version__,
                    "code": code,
                    "message": message,
                }
            )
        )
    print(f"fakeperson: {message}", file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main())
