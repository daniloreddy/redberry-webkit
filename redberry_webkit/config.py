from __future__ import annotations

import contextlib
import io
import logging
import os
import re
import stat
import tempfile
import threading
from collections.abc import Iterable
from pathlib import Path

from dotenv import dotenv_values
from dotenv.parser import Binding, parse_stream

from .env_resolver import resolve_env_path

logger = logging.getLogger(__name__)

_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class EnvFileError(OSError):
    """The .env file cannot be parsed."""


def _read_bindings(path: Path) -> list[Binding]:
    """Return the bindings of the .env file, raising EnvFileError on a broken line."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except UnicodeDecodeError:
        raise EnvFileError(f"{path}: not valid UTF-8") from None
    bindings = list(parse_stream(io.StringIO(text)))
    for binding in bindings:
        if binding.error:
            # The line itself is never quoted: it may hold a secret.
            raise EnvFileError(f"{path}: line {binding.original.line} is not valid")
    return bindings


def _encode_line(key: str, value: str) -> str:
    """Return the .env line for key=value, single-quoted with backslashes and quotes escaped."""
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"{key}='{escaped}'\n"


def _leading_space(original: str) -> str:
    """Return the blank lines/indentation that python-dotenv attaches to the start of a binding."""
    return original[: len(original) - len(original.lstrip(" \t\r\n"))]


class ConfigManager:
    """.env-backed runtime config: hot-reload via mtime polling, write-back via save().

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
        _read_bindings(self._env_path)  # a broken file raises before the cache changes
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
        try:
            self._load()
        except EnvFileError as exc:
            # Remember the mtime: the same broken file is logged once, not on every poll.
            logger.warning("Config: keeping the cached values, %s", exc)
            self._last_mtime = mtime
            return False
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
        self.save({}, keys)

    def update_many(self, updates: dict[str, str]) -> None:
        """Called by the web-UI save handler — writes straight to .env.

        Keys must match `_KEY_RE` (standard env-var identifier); an invalid key is
        rejected rather than silently written. A blank/whitespace-only value is skipped,
        so a save accidentally submitted with an empty field never wipes an existing key:
        clearing one is the explicit `clear_keys()`, not a side effect of a form save.
        The whole set is written by one `save()`, so either every key lands or none does.
        """
        self.save(updates, ())

    def save(self, updates: dict[str, str], clears: Iterable[str]) -> None:
        """Write updates and remove clears in a single rewrite of .env, then reload the cache."""
        cleaned: dict[str, str] = {}
        for key, value in updates.items():
            if not _KEY_RE.match(key):
                logger.warning("Config: refusing to write invalid key %r", key)
                continue
            stripped = value.strip()
            if stripped:
                cleaned[key] = stripped
        removed: set[str] = set()
        for key in clears:
            if not _KEY_RE.match(key):
                logger.warning("Config: refusing to clear invalid key %r", key)
                continue
            removed.add(key)
        with self._write_lock:
            if removed:
                # Clearing a key that is not in the file is a no-op: never create or rewrite it.
                removed &= {binding.key for binding in _read_bindings(self._env_path) if binding.key is not None}
            if not cleaned and not removed:
                return
            self._rewrite(cleaned, removed)

    def _rewrite(self, updates: dict[str, str], removals: set[str]) -> None:
        """Rewrite .env from its current text: apply updates, drop removals (the write lock is held)."""
        bindings = _read_bindings(self._env_path)
        involved = set(updates) | removals
        chunks: list[str] = []
        written: set[str] = set()
        for binding in bindings:
            key = binding.key
            if key is not None and key in involved:
                if key in removals or key in written:
                    continue
                written.add(key)
                chunks.append(_leading_space(binding.original.string))
                chunks.append(_encode_line(key, updates[key]))
                continue
            # Untouched lines (comments and blank lines included) are kept byte for byte.
            chunks.append(binding.original.string)
        text = "".join(chunks)
        appended = "".join(
            _encode_line(key, value) for key, value in updates.items() if key not in written and key not in removals
        )
        if appended:
            if text and not text.endswith("\n"):
                text += "\n"
            text += appended
        # A value holding `${NAME}` would be interpolated on the next load: refuse it instead of
        # storing something else, and write nothing.
        parsed = dotenv_values(stream=io.StringIO(text), interpolate=True)
        for key, value in updates.items():
            if key not in removals and parsed.get(key) != value:
                raise EnvFileError(f"value of {key} cannot be stored")
        self._write_text(text)
        self._load()

    def _write_text(self, text: str) -> None:
        """Write text to .env through a temporary file, falling back to an in-place write."""
        # Resolved so a symlinked .env stays a link and its target is what gets updated.
        target = self._env_path.resolve()
        try:
            mode = stat.S_IMODE(target.stat().st_mode)
        except FileNotFoundError:
            mode = 0o600
        tmp_path: str | None = None
        try:
            fd, tmp_path = tempfile.mkstemp(dir=target.parent, prefix=f"{target.name}.")
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(tmp_path, mode)
            os.replace(tmp_path, target)
        except OSError:
            # A bind-mounted .env (Docker) cannot be replaced: write it in place instead.
            if tmp_path is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_path)
            with open(target, "w", encoding="utf-8", newline="") as handle:
                handle.write(text)
