"""The structure components of the catalogue (COMPONENTS.md §Structure, §Charts)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from enum import StrEnum

from markupsafe import Markup

from .base import Component, check_href, check_present, check_sequence, check_text, join, make, rel_attr


class BannerKind(StrEnum):
    """The four tones of a banner: ok, err, warn, info."""

    OK = "ok"
    ERR = "err"
    WARN = "warn"
    INFO = "info"


def section(title: str | None = None, *children: object) -> Component:
    """A titled block that groups children; None title means untitled."""
    heading = Markup("")
    if title is not None:
        heading = Markup('<h2 class="wk-section-title">{}</h2>').format(check_text("title", title))
    body = join("section children", children)
    return make("section", Markup('<section class="wk-section">{}{}</section>').format(heading, body))


def title(text: str) -> Component:
    """The h1 of a page."""
    return make("title", Markup('<h1 class="wk-title">{}</h1>').format(check_text("title", text)))


def subsection(title: str, *children: object) -> Component:
    """A smaller heading block (h3) inside a section; children may be empty."""
    heading = Markup('<h3 class="wk-subsection-title">{}</h3>').format(check_text("title", title))
    body = join("subsection children", children)
    return make("subsection", Markup('<div class="wk-subsection">{}{}</div>').format(heading, body))


def panel(title: str | None = None, *children: object) -> Component:
    """A boxed block with the look of the stat cards; None title means untitled."""
    heading = Markup("")
    if title is not None:
        heading = Markup('<h2 class="wk-panel-title">{}</h2>').format(check_text("title", title))
    body = join("panel children", children)
    return make("panel", Markup('<section class="card wk-panel">{}{}</section>').format(heading, body))


def grid(*children: object) -> Component:
    """Responsive columns; at least one child."""
    body = join("grid children", children)
    if not body:
        raise ValueError("grid requires at least one child")
    return make("grid", Markup('<div class="wk-grid">{}</div>').format(body))


def details(summary: str, *children: object) -> Component:
    """A collapsible block, closed by default."""
    head = Markup("<summary>{}</summary>").format(check_text("summary", summary))
    body = join("details children", children)
    return make("details", Markup('<details class="wk-details">{}{}</details>').format(head, body))


def text(s: str) -> Component:
    """A paragraph."""
    return make("text", Markup('<p class="wk-text">{}</p>').format(check_text("text", s)))


def muted(s: str) -> Component:
    """An attenuated paragraph."""
    return make("muted", Markup('<p class="wk-text wk-muted">{}</p>').format(check_text("text", s)))


def bullet_list(items: Sequence[str]) -> Component:
    """A bulleted list of texts: not empty, no blank item."""
    entries = check_sequence("list items", items)
    if not entries:
        raise ValueError("list must not be empty")
    entry = Markup("<li>{}</li>")
    body = Markup("".join(entry.format(check_text("list item", item)) for item in entries))
    return make("list", Markup('<ul class="wk-list">{}</ul>').format(body))


def banner(kind: BannerKind, message: str) -> Component:
    """A message box in one of the four tones."""
    if not isinstance(kind, BannerKind):
        raise TypeError(f"banner kind must be a BannerKind, got {type(kind).__name__}")
    body = check_present("banner message", message)
    return make("banner", Markup('<div class="banner {}">{}</div>').format(kind.value, body))


def empty(s: str) -> Component:
    """The "no data" state."""
    return make("empty", Markup('<p class="wk-empty">{}</p>').format(check_present("empty text", s)))


def pre(s: str) -> Component:
    """A fixed-width scrollable block; may be empty, always a newline after the opening tag."""
    return make("pre", Markup('<pre class="wk-pre">\n{}</pre>').format(check_present("pre text", s)))


def link(text: str, href: str) -> Component:
    """A link: relative path or http/https href (absolute ones get rel=noopener)."""
    label = check_text("link text", text)
    target = check_href(href)
    html = Markup('<a class="wk-link" href="{}"{}>{}</a>').format(target, rel_attr(target), label)
    return make("link", html)


def chart(option: object, height_px: int | None = None) -> Component:
    """An ECharts chart: the option serialised into data-wk-chart, the height into data-wk-height."""
    height = 300 if height_px is None else _check_height(height_px)
    payload = json.dumps(option, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    html = Markup('<div class="wk-chart" data-wk-height="{}" data-wk-chart="{}"></div>').format(height, payload)
    return make("chart", html)


def _check_height(height_px: object) -> int:
    """Validate the chart height: an int in 120..1200."""
    if isinstance(height_px, bool) or not isinstance(height_px, int):
        raise TypeError(f"height_px must be an int, got {type(height_px).__name__}")
    if not 120 <= height_px <= 1200:
        raise ValueError("height_px must be between 120 and 1200")
    return height_px
