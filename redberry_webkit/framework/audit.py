"""UI audit: the guard that checks a page's HTML uses only what the component catalogue offers."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Final

from ..components.classes import ALLOWED_CLASSES
from .custom import CustomComponent

_LIBRARY_SCRIPTS: Final = frozenset(
    {
        "/ui/_assets/app.js",
        "/ui/_assets/htmx.min.js",
        "/ui/_assets/echarts.min.js",
    }
)

#: The theme anti-flash snippet of the chrome, without whitespace: the only inline script allowed.
_THEME_BOOT: Final = (
    "(function(){vars=localStorage.getItem('dark_mode');vard=s===null?true:s==='true';"
    "document.documentElement.setAttribute('data-theme',d?'dark':'light');})();"
)

_WS: Final = re.compile(r"\s+")


def ui_violations(html: str, custom: Sequence[CustomComponent] = ()) -> list[str]:
    """Every violation in the page's HTML, one readable line each: unknown classes (not of the
    catalogue nor of a declared custom component), `<style>` tags, `style=` attributes on any
    element (no exception: the height of a chart is `data-wk-height`), inline event attributes
    (`onclick=` ...) and scripts that are not the library's, not a declared custom one and not the
    chrome's theme snippet. Empty when the page is clean.

    A tool for tests, not a runtime check: an application test fetches each page and asserts that
    this is empty. The parser is minimal (`html.parser`): it reads tags, their attributes and the
    body of `<script>`/`<style>`; it is not a validating HTML parser.
    """
    tags = _parse(html)
    customs = list(custom)
    found: list[str] = []
    seen: set[str] = set()
    for tag in tags:
        for name in tag.classes:
            if name not in ALLOWED_CLASSES and name not in seen and not _custom_class(name, customs):
                seen.add(name)
                found.append(f"unknown class: {name}")
    for tag in tags:
        if tag.name == "style":
            found.append("<style> tag")
        if tag.has_style:
            found.append(f"style attribute on <{tag.name}>")
        for event in tag.events:
            found.append(f"inline event attribute {event} on <{tag.name}>")
        if tag.name == "script" and not _allowed_script(tag, customs):
            found.append("script not from the library")
    return found


@dataclass
class _Tag:
    """One tag of the page: its name, the classes it carries and the attributes the audit reads."""

    name: str
    classes: tuple[str, ...]
    has_style: bool
    events: tuple[str, ...]
    src: str | None
    body: str = ""


class _AuditParser(HTMLParser):
    """Collects the tags of a page; the body of `<script>`/`<style>` arrives as data of the tag."""

    def __init__(self) -> None:
        """Start with no tags and no current one."""
        super().__init__(convert_charrefs=True)
        self.tags: list[_Tag] = []
        self._current: _Tag | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Record one start tag with its classes, style flag, event attributes and `src`."""
        classes: list[str] = []
        events: list[str] = []
        has_style = False
        src: str | None = None
        for name, value in attrs:
            name = name.lower()
            if name == "class" and value:
                classes.extend(value.split())
            elif name == "style":
                has_style = True
            elif name == "src" and src is None:
                src = value
            if name.startswith("on"):
                events.append(name)
        parsed = _Tag(tag.lower(), tuple(classes), has_style, tuple(events), src)
        self.tags.append(parsed)
        self._current = parsed if parsed.name in ("script", "style") else None

    def handle_endtag(self, tag: str) -> None:
        """Stop collecting a body at the end tag of the script/style being read."""
        if self._current is not None and self._current.name == tag.lower():
            self._current = None

    def handle_data(self, data: str) -> None:
        """Append the text to the body of the script/style being read (none otherwise)."""
        if self._current is not None:
            self._current.body += data


def _parse(html: str) -> list[_Tag]:
    """The tags of `html`, in document order."""
    parser = _AuditParser()
    parser.feed(html)
    parser.close()
    return parser.tags


def _custom_class(name: str, customs: Sequence[CustomComponent]) -> bool:
    """Whether a class belongs to a declared custom component: `x-<name>` or `x-<name>-...`."""
    return any(name == f"x-{comp.name}" or name.startswith(f"x-{comp.name}-") for comp in customs)


def _allowed_script(tag: _Tag, customs: Sequence[CustomComponent]) -> bool:
    """Whether a `<script>` tag is one of the library's, a declared custom one, or the theme snippet."""
    if tag.src is not None:
        return tag.src in _LIBRARY_SCRIPTS or any(comp.script and tag.src == comp.script_path for comp in customs)
    return _WS.sub("", tag.body) == _THEME_BOOT
