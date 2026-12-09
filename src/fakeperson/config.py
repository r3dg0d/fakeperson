"""Typed configuration and secret loading.

Settings come from ``$XDG_CONFIG_HOME/fakeperson/config.toml``. API keys come
from the environment (``FAL_KEY``, ``FNG_API_KEY``) or from
``$XDG_CONFIG_HOME/fakeperson/secrets.env``, which must be owned by the user
and not readable by anyone else. Keys are never printed or logged.
"""

from __future__ import annotations

import os
import stat
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from fakeperson.storage import config_dir

SECRET_NAMES = ("FAL_KEY", "FNG_API_KEY")


class ConfigError(ValueError):
    """The configuration or secrets file is invalid or unsafe."""


@dataclass(frozen=True)
class IdentitySettings:
    provider: str = "fng"
    country: str = "us"
    name_set: str = "american"
    min_age: int = 19
    max_age: int = 85


@dataclass(frozen=True)
class FalSettings:
    # No paid job runs unless this is set (USD, total across all jobs).
    spend_limit_usd: float | None = None
    default_model: str | None = None
    # Ask fal.ai to delete hosted outputs after this many seconds (None: account default).
    output_expiration_seconds: int | None = 3600


@dataclass(frozen=True)
class Settings:
    identity: IdentitySettings = field(default_factory=IdentitySettings)
    fal: FalSettings = field(default_factory=FalSettings)


def config_path() -> Path:
    return config_dir() / "config.toml"


def secrets_path() -> Path:
    return config_dir() / "secrets.env"


def _int(table: dict[str, object], key: str, default: int) -> int:
    value = table.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ConfigError(f"{key} must be an integer")
    return value


def _opt_int(table: dict[str, object], key: str, default: int | None) -> int | None:
    value = table.get(key, default)
    if value is None:
        return None
    return _int({key: value}, key, 0)


def _opt_float(table: dict[str, object], key: str) -> float | None:
    value = table.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ConfigError(f"{key} must be a number")
    return float(value)


def load_settings(path: Path | None = None) -> Settings:
    path = path or config_path()
    if not path.exists():
        return Settings()
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    ident = raw.get("identity", {})
    fal = raw.get("fal", {})
    if not isinstance(ident, dict) or not isinstance(fal, dict):
        raise ConfigError("[identity] and [fal] must be tables")
    d = IdentitySettings()
    identity = IdentitySettings(
        provider=str(ident.get("provider", d.provider)),
        country=str(ident.get("country", d.country)).lower(),
        name_set=str(ident.get("name_set", d.name_set)),
        min_age=_int(ident, "min_age", d.min_age),
        max_age=_int(ident, "max_age", d.max_age),
    )
    if identity.provider not in ("fng", "local"):
        raise ConfigError("identity.provider must be 'fng' or 'local'")
    if not 0 <= identity.min_age <= identity.max_age <= 100:
        raise ConfigError("identity ages must satisfy 0 <= min_age <= max_age <= 100")
    limit = _opt_float(fal, "spend_limit_usd")
    if limit is not None and limit < 0:
        raise ConfigError("fal.spend_limit_usd must be >= 0")
    model = fal.get("default_model")
    return Settings(
        identity=identity,
        fal=FalSettings(
            spend_limit_usd=limit,
            default_model=str(model) if model else None,
            output_expiration_seconds=_opt_int(
                fal, "output_expiration_seconds", FalSettings.output_expiration_seconds
            ),
        ),
    )


def _parse_env_file(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :]
        key, sep, value = line.partition("=")
        if not sep:
            raise ConfigError(f"secrets.env line {lineno}: expected KEY=VALUE")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key.strip()] = value
    return out


def load_secrets(path: Path | None = None) -> dict[str, str]:
    """Return available API keys. Environment variables override the file."""
    path = path or secrets_path()
    found: dict[str, str] = {}
    if path.exists() or path.is_symlink():
        st = path.lstat()
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            raise ConfigError(f"{path} must be a regular file, not a symlink")
        if st.st_uid != os.getuid():
            raise ConfigError(f"{path} is owned by another user")
        if st.st_mode & 0o077:
            raise ConfigError(f"{path} is readable by others; run: chmod 600 {path}")
        parsed = _parse_env_file(path.read_text(encoding="utf-8"))
        found.update({k: v for k, v in parsed.items() if k in SECRET_NAMES and v})
    for name in SECRET_NAMES:
        if os.environ.get(name):
            found[name] = os.environ[name]
    return found


def redact(text: str, secrets: dict[str, str]) -> str:
    """Remove any secret value from text before it is shown or stored."""
    for value in secrets.values():
        if value:
            text = text.replace(value, "[redacted]")
    return text
