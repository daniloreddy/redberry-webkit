"""The declared notifications: `NotifyInfo` and the check for the optional `notify` extra."""

from __future__ import annotations

import importlib
from dataclasses import dataclass


@dataclass(frozen=True)
class NotifyInfo:
    """The notification channels an app declares; an empty `telegram_base_url` means the real Bot API."""

    telegram_base_url: str = ""


def require_notify() -> None:
    """Import `redberry_webkit.notify`; raises `RuntimeError` when the optional extra is not installed."""
    try:
        importlib.import_module("redberry_webkit.notify")
    except ImportError as exc:
        raise RuntimeError(
            'notifications declared but the extra is missing: install "redberry-webkit[app,notify]"'
        ) from exc
