from __future__ import annotations

import logging
import re
import threading
from collections.abc import Iterable
from pathlib import Path

from dotenv import dotenv_values, set_key, unset_key

from .env_resolver import resolve_env_path

logger = logging.getLogger(__name__)

_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class ConfigManager:
    """.env-backed runtime config: hot-reload via mtime polling, write-back via set_key().

    Not a class-level singleton (no __new__/_instance guard): instantiate once per
    project, typically as a module-level `config = ConfigManager(defaults=..., ...)`
    in the app's own config.py, and import that instance everywhere. Python's module
    cache already guarantees single instantiation; a __new__-based singleton would
    silently ignore `defaults`/`secret_keys` passed on any call after the first.
    """

    def __init__(
        self,
        *,
        defaults: dict[str, str] | None = None,
        secret_keys: set[str] | None = None,
        env_path: Path | None = None,
    ) -> None:
        self._defaults: dict[str, str] = dict(defaults or {})
        self._secret_keys: set[str] = set(secret_keys or set())
        self._env_path: Path = env_path or resolve_env_path()
        self._last_mtime: float = 0.0
        self._cache: dict[str, str] = {}
        self._write_lock = threading.Lock()
        logger.info("Config: using .env=%s", self._env_path)
        self._load()

    def _load(self) -> None:
        if not self._env_path.exists():
            logger.warning(
                "No .env at %s — falling back to hardcoded defaults only "
                "(check the bind-mount/ENV_FILE if this is Docker).",
                self._env_path,
            )
        merged = dict(self._defaults)
        # A blank value means "not set" — fall back to the declared default.
        merged.update({k: v for k, v in dotenv_values(str(self._env_path)).items() if v is not None and v.strip()})
        self._cache = merged
        self._last_mtime = self._env_path.stat().st_mtime if self._env_path.exists() else 0.0

    def reload_if_stale(self) -> bool:
        """Call periodically (e.g. every ~5s from the FastAPI lifespan)."""
        mtime = self._env_path.stat().st_mtime if self._env_path.exists() else 0.0
        if mtime == self._last_mtime:
            return False
        self._load()
        return True

    def get(self, key: str, default: str = "") -> str:
        """Return key's value, or default if unset."""
        return self._cache.get(key, default)

    def get_bool(self, key: str) -> bool:
        """Parse key as a boolean ("true"/"1"/"yes", case-insensitive; anything else is False)."""
        return self._cache.get(key, "false").strip().lower() in ("true", "1", "yes")

    def get_int(self, key: str, default: int = 0) -> int:
        """Parse key as an int, or default if unset/unparsable."""
        try:
            return int(self._cache.get(key, str(default)))
        except ValueError:
            return default

    def get_float(self, key: str, default: float = 0.0) -> float:
        """Parse key as a float, or default if unset/unparsable."""
        try:
            return float(self._cache.get(key, str(default)))
        except ValueError:
            return default

    def get_public(self) -> dict[str, str]:
        """Full config with secret values masked — safe to render in a web-UI config page."""
        return {k: ("***" if k in self._secret_keys else v) for k, v in self._cache.items()}

    def clear_keys(self, keys: Iterable[str]) -> None:
        """Remove keys from .env and fall back to their defaults.

        The explicit counterpart of `update_many()`, which never clears: called only for a ticked
        "remove the current value" checkbox, never as a side effect of saving a blank field.
        """
        with self._write_lock:
            for key in keys:
                if not _KEY_RE.match(key):
                    logger.warning("Config: refusing to clear invalid key %r", key)
                    continue
                if self._env_path.exists():
                    unset_key(str(self._env_path), key)
                if key in self._defaults:
                    self._cache[key] = self._defaults[key]
                else:
                    self._cache.pop(key, None)

    def update_many(self, updates: dict[str, str]) -> None:
        """Called by the web-UI save handler — writes straight to .env.

        Keys must match `_KEY_RE` (standard env-var identifier); an invalid key is
        rejected rather than silently written. Values are written via
        `set_key(..., quote_mode="always")`: python-dotenv's writer quotes the value
        and backslash-escapes any embedded quote character, which closes the
        env-injection path (a value containing `\\n` planting an unrelated
        `KEY=value` line) for content in the *middle* of a value — quoting
        neutralizes that regardless of content, so there is no need to additionally
        reject embedded newlines/carriage returns. A value's own embedded newlines
        are preserved inside the quoted block and round-trip correctly via
        `dotenv_values()`/`ConfigManager.get()` on the next load. A value ending in
        a backslash is the one shape quoting does NOT neutralize (see below) and is
        rejected outright rather than written.
        """
        # An empty/whitespace-only value is skipped rather than written, so update_many
        # can never clear a previously-set key from the web-UI — deliberate: a save
        # accidentally submitted with a blank field must not silently wipe existing
        # config. Clearing a key is an explicit, separate operation (edit .env directly),
        # not a side effect of a form save.
        with self._write_lock:
            for key, value in updates.items():
                if not _KEY_RE.match(key):
                    logger.warning("Config: refusing to write invalid key %r", key)
                    continue
                stripped = value.strip()
                if not stripped:
                    continue
                if stripped.endswith("\\"):
                    # Confirmed against python-dotenv directly: set_key(..., quote_mode=
                    # "always") happily writes `KEY='...ends-in-backslash\'` — but
                    # python-dotenv's OWN reader then can't parse that line back (the
                    # trailing backslash reads as escaping the closing quote), and
                    # dotenv_values() silently returns an empty dict for the WHOLE file,
                    # not just this key. A single web-UI save ending in `\` would zero
                    # out every config value on the next reload. Reject before writing —
                    # same treatment as an invalid key above — rather than corrupt .env.
                    logger.warning("Config: refusing to write value for %r ending in a backslash", key)
                    continue
                set_key(str(self._env_path), key, stripped, quote_mode="always")
                self._cache[key] = stripped
