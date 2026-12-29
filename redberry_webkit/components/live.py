"""The live area and the custom mount point (COMPONENTS.md §Live, §Custom components)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime, tzinfo
from typing import Final

from markupsafe import Markup, escape

from .base import Component, check_local_path, check_present, join, make

_RE_CUSTOM_NAME: Final = re.compile(r"[a-z][a-z0-9-]{1,30}")
_RE_DATA_KEY: Final = re.compile(r"[a-z][a-z0-9-]*")

_MIN_LIVE_SECONDS: Final = 2
_MAX_LIVE_SECONDS: Final = 3600


def live(seconds: int, fragment_path: str, zone: tzinfo, *children: object, now: datetime | None = None) -> Component:
    """An area that reloads itself with htmx every `seconds` from `fragment_path`, with the "Aggiornato" label."""
    period = _check_seconds(seconds)
    target = check_local_path("live fragment_path", fragment_path)
    if not target.startswith("/ui/"):
        raise ValueError("live fragment_path must start with /ui/")
    if not isinstance(zone, tzinfo):
        raise TypeError(f"live zone must be a datetime.tzinfo, got {type(zone).__name__}")
    moment = datetime.now(zone) if now is None else _check_now(now)
    body = join("live children", children)
    label = f"Aggiornato: {moment.astimezone(zone).strftime('%H:%M:%S')} · auto-refresh {period}s"
    html = Markup(
        '<div id="wk-live" hx-get="{}" hx-trigger="every {}s" hx-swap="outerHTML">{}'
        '<div class="wk-refresh">{}</div></div>'
    ).format(target, period, body, label)
    return make("live", html)


def custom(name: str, data: Mapping[str, str] | None = None) -> Component:
    """The empty mount point of a declared custom component: the script finds it and fills it with DOM APIs."""
    if not isinstance(name, str):
        raise TypeError(f"custom name must be a string, got {type(name).__name__}")
    if not _RE_CUSTOM_NAME.fullmatch(name):
        raise ValueError(f"custom name must match [a-z][a-z0-9-]{{1,30}}: {name}")
    attrs = Markup("")
    if data is not None:
        if not isinstance(data, Mapping):
            raise TypeError(f"custom data must be a Mapping, got {type(data).__name__}")
        for key, value in data.items():
            if not isinstance(key, str) or not _RE_DATA_KEY.fullmatch(key):
                raise ValueError(f"custom data key must match [a-z][a-z0-9-]*: {key!r}")
            text = escape(check_present(f"custom data value of {key}", value))
            attrs += Markup(' data-x-{}="{}"').format(key, text)
    html = Markup('<div class="x-{}"{}></div>').format(name, attrs)
    return make("custom", html)


def _check_seconds(seconds: object) -> int:
    """Validate the refresh period: an int (not a bool) in 2..3600."""
    if isinstance(seconds, bool) or not isinstance(seconds, int):
        raise TypeError(f"seconds must be an int, got {type(seconds).__name__}")
    if not _MIN_LIVE_SECONDS <= seconds <= _MAX_LIVE_SECONDS:
        raise ValueError(f"seconds must be between {_MIN_LIVE_SECONDS} and {_MAX_LIVE_SECONDS}")
    return seconds


def _check_now(now: object) -> datetime:
    """Validate the instant shown in the label: an aware datetime, never a naive one."""
    if not isinstance(now, datetime):
        raise TypeError(f"live now must be a datetime, got {type(now).__name__}")
    if now.tzinfo is None:
        raise ValueError("live now must be timezone-aware")
    return now
