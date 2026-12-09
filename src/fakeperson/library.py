"""Local character library under ``$XDG_DATA_HOME/fakeperson/library``.

One directory per character: ``character.json`` plus ``portraits/``. All
files are private (0600/0700). Deleting a character removes its directory.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from fakeperson.identity.models import Profile
from fakeperson.identity.normalize import now_iso
from fakeperson.storage import (
    StorageError,
    data_dir,
    private_dir,
    read_json,
    write_json,
    write_private,
)

CHARACTER_SCHEMA = "fakeperson.character/v1"
_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_TAG = re.compile(r"^[\w][\w .-]{0,39}$")
CSV_COLUMNS = (
    "id",
    "synthetic",
    "full_name",
    "gender",
    "birthday",
    "age",
    "country",
    "locale",
    "street",
    "city",
    "state",
    "postal_code",
    "email",
    "phone",
    "username",
    "occupation",
    "company",
    "tags",
    "favorite",
    "portraits",
    "provider",
    "seed",
    "attribution",
)


@dataclass
class Portrait:
    file: str
    model: str
    prompt: str
    seed: int | None
    params: dict[str, Any]
    request_id: str
    created_at: str
    content_type: str
    sha256: str
    labelled: bool
    estimated_cost: float
    width: int | None = None
    height: int | None = None
    source_url: str | None = None


@dataclass
class Character:
    profile: Profile
    description: str = ""
    tags: list[str] = field(default_factory=list)
    favorite: bool = False
    portraits: list[Portrait] = field(default_factory=list)
    seed_history: list[dict[str, Any]] = field(default_factory=list)
    settings: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)

    @property
    def id(self) -> str:
        return self.profile.id

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": CHARACTER_SCHEMA,
            "synthetic": True,
            "id": self.id,
            "profile": self.profile.to_dict(),
            "description": self.description,
            "tags": self.tags,
            "favorite": self.favorite,
            "portraits": [asdict(p) for p in self.portraits],
            "seed_history": self.seed_history,
            "settings": self.settings,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Character:
        if d.get("schema") != CHARACTER_SCHEMA:
            raise ValueError("not a fakeperson character")
        return cls(
            profile=Profile.from_dict(d["profile"]),
            description=str(d.get("description", "")),
            tags=[str(t) for t in d.get("tags", [])],
            favorite=bool(d.get("favorite", False)),
            portraits=[Portrait(**p) for p in d.get("portraits", [])],
            seed_history=list(d.get("seed_history", [])),
            settings=dict(d.get("settings", {})),
            created_at=str(d.get("created_at", now_iso())),
            updated_at=str(d.get("updated_at", now_iso())),
        )


class LibraryError(ValueError):
    pass


def valid_tag(tag: str) -> str:
    tag = tag.strip()
    if not _TAG.match(tag):
        raise LibraryError(f"invalid tag {tag!r}: 1-40 letters, digits, space, '.', '-' or '_'")
    return tag


class Library:
    def __init__(self, root: Path | None = None) -> None:
        self.root = root or data_dir() / "library"

    def _dir(self, cid: str) -> Path:
        if not _ID.match(cid):
            raise LibraryError(f"invalid character id {cid!r}")
        return self.root / cid

    def resolve(self, prefix: str) -> str:
        """Accept a full id or a unique prefix of at least 6 characters."""
        if _ID.match(prefix):
            return prefix
        if len(prefix) < 6 or not re.fullmatch(r"[0-9a-f-]+", prefix):
            raise LibraryError("give a character id or a unique prefix of 6+ hex characters")
        matches = [p.name for p in self._ids() if p.name.startswith(prefix)]
        if len(matches) != 1:
            raise LibraryError(f"{len(matches)} characters match {prefix!r}")
        return matches[0]

    def _ids(self) -> list[Path]:
        if not self.root.exists():
            return []
        return sorted(
            p
            for p in self.root.iterdir()
            if p.is_dir() and not p.is_symlink() and _ID.match(p.name)
        )

    def save(self, ch: Character) -> None:
        ch.updated_at = now_iso()
        d = private_dir(self._dir(ch.id))
        write_json(d / "character.json", ch.to_dict())

    def get(self, cid: str) -> Character:
        path = self._dir(self.resolve(cid)) / "character.json"
        if not path.exists():
            raise LibraryError(f"no character {cid}")
        return Character.from_dict(read_json(path))

    def exists(self, cid: str) -> bool:
        return (self._dir(cid) / "character.json").exists()

    def find(
        self, tag: str | None = None, favorites: bool = False, query: str | None = None
    ) -> list[Character]:
        out = []
        for d in self._ids():
            try:
                ch = Character.from_dict(read_json(d / "character.json"))
            except (OSError, ValueError, KeyError, TypeError, StorageError):
                continue
            if tag and tag not in ch.tags:
                continue
            if favorites and not ch.favorite:
                continue
            if query:
                hay = " ".join(
                    [ch.profile.name.full, ch.description, *ch.tags, ch.profile.occupation or ""]
                )
                if query.lower() not in hay.lower():
                    continue
            out.append(ch)
        out.sort(key=lambda c: c.created_at, reverse=True)
        return out

    def add_portrait(self, ch: Character, data: bytes, ext: str, meta: dict[str, Any]) -> Portrait:
        pdir = private_dir(self._dir(ch.id) / "portraits")
        digest = hashlib.sha256(data).hexdigest()
        name = f"{len(ch.portraits) + 1:03d}-{digest[:12]}.{ext}"
        write_private(pdir / name, data)
        portrait = Portrait(file=f"portraits/{name}", sha256=digest, **meta)
        ch.portraits.append(portrait)
        if portrait.seed is not None:
            ch.seed_history.append(
                {
                    "kind": "portrait",
                    "seed": portrait.seed,
                    "model": portrait.model,
                    "at": now_iso(),
                }
            )
        self.save(ch)
        return portrait

    def portrait_path(self, ch: Character, p: Portrait) -> Path:
        return self._dir(ch.id) / p.file

    def delete(self, cid: str) -> Path:
        d = self._dir(self.resolve(cid))
        if d.is_symlink() or not (d / "character.json").exists():
            raise LibraryError(f"no character {cid}")
        shutil.rmtree(d)
        return d

    # ---- export -----------------------------------------------------------

    @staticmethod
    def csv_row(ch: Character) -> dict[str, str]:
        p = ch.profile
        a = p.address
        return {
            "id": ch.id,
            "synthetic": "true",
            "full_name": p.name.full,
            "gender": p.gender or "",
            "birthday": p.birthday or "",
            "age": "" if p.age is None else str(p.age),
            "country": p.country,
            "locale": p.locale,
            "street": a.street if a else "",
            "city": (a.city or "") if a else "",
            "state": (a.state or "") if a else "",
            "postal_code": (a.postal_code or "") if a else "",
            "email": p.email or "",
            "phone": p.phone.number if p.phone else "",
            "username": p.username or "",
            "occupation": p.occupation or "",
            "company": p.company or "",
            "tags": ";".join(ch.tags),
            "favorite": "true" if ch.favorite else "false",
            "portraits": str(len(ch.portraits)),
            "provider": p.provider,
            "seed": p.seed or "",
            "attribution": " | ".join(f"{x['source']} ({x['license']})" for x in p.attribution),
        }

    def export(self, chars: list[Character], fmt: str) -> bytes:
        if fmt == "json":
            doc = {
                "schema": "fakeperson.export/v1",
                "synthetic": True,
                "exported_at": now_iso(),
                "attribution": _attributions(chars),
                "characters": [c.to_dict() for c in chars],
            }
            return (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode()
        if fmt == "csv":
            buf = io.StringIO()
            w = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, lineterminator="\n")
            w.writeheader()
            for c in chars:
                w.writerow(_csv_safe(self.csv_row(c)))
            return buf.getvalue().encode()
        raise LibraryError("format must be json or csv")


def _csv_safe(row: dict[str, str]) -> dict[str, str]:
    # Prevent spreadsheet formula injection when exports are opened in a spreadsheet.
    return {k: ("'" + v if v[:1] in ("=", "+", "-", "@") else v) for k, v in row.items()}


def _attributions(chars: list[Character]) -> list[dict[str, str]]:
    seen: dict[str, dict[str, str]] = {}
    for c in chars:
        for a in c.profile.attribution:
            seen[a["source"]] = a
    return list(seen.values())


def write_export(path: Path, data: bytes, force: bool = False) -> None:
    """Write an export without following symlinks; refuse to overwrite unless forced."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
    flags |= os.O_TRUNC if force else os.O_EXCL
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
