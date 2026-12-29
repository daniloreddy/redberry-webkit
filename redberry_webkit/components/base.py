"""Sealed component type and the construction-time checks shared by the catalogue."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Final

from markupsafe import Markup

_SEAL: Final = object()

_RE_HREF_SCHEME: Final = re.compile(r"https?://.*", re.IGNORECASE)
_RE_REGION_ID: Final = re.compile(r"[a-z][a-z0-9-]*")
_RE_SORT_KEY: Final = re.compile(r"[a-z0-9_.-]+")


class Component:
    """A catalogue component: sealed, built only by `make` inside the library."""

    __slots__ = ("_kind", "_html")

    def __init__(self, seal: object, kind: str, html: Markup) -> None:
        """Refuse anything not built through `make` (which passes the private `_SEAL`)."""
        if seal is not _SEAL:
            raise TypeError("components are built only with the functions of ui")
        self._kind = kind
        self._html = html

    @property
    def kind(self) -> str:
        """The kind name of this component."""
        return self._kind

    def __html__(self) -> Markup:
        """The rendered HTML of this component."""
        return self._html


def make(kind: str, html: Markup) -> Component:
    """Build a Component; library-internal, apps use the functions of `ui`."""
    return Component(_SEAL, kind, html)


def join(what: str, children: Iterable[object], allowed: frozenset[str] | None = None) -> Markup:
    """Flatten lists/tuples of children into one Markup; anything else is a TypeError."""
    parts: list[Markup] = []
    for child in children:
        if isinstance(child, (list, tuple)):
            parts.append(join(what, child, allowed))
        elif isinstance(child, Component):
            if allowed is not None and child.kind not in allowed:
                raise ValueError(f"{what} does not allow components of kind {child.kind!r}")
            parts.append(child.__html__())
        else:
            raise TypeError(f"{what} accepts only components, got {type(child).__name__}")
    return Markup("".join(parts))


def check_present(what: str, value: object) -> str:
    """Return a required string; empty is allowed (Checks.java present)."""
    if value is None:
        raise ValueError(f"{what} is required")
    if not isinstance(value, str):
        raise TypeError(f"{what} must be a string, got {type(value).__name__}")
    if hasattr(value, "__html__"):
        raise TypeError(f"{what} must be a plain string, not HTML markup")
    return value


def check_text(what: str, value: object) -> str:
    """Return a required, non-blank string (Checks.java text)."""
    text = check_present(what, value)
    if not text.strip():
        raise ValueError(f"{what} must not be blank")
    return text


def check_sequence(what: str, value: object) -> Sequence[object]:
    """Return a required sequence; a str/bytes is refused (iterating one would yield characters)."""
    if value is None:
        raise ValueError(f"{what} is required")
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{what} must be a sequence, got {type(value).__name__}")
    return value


def check_href(href: object) -> str:
    """Return an href: a relative path (single `/`) or an http/https address."""
    value = check_present("href", href)
    _reject_unsafe_chars("href", value)
    relative = value.startswith("/") and not value.startswith("//")
    if not relative and not _RE_HREF_SCHEME.fullmatch(value):
        raise ValueError(f"href must be a relative path or an http/https address: {_describe(value)}")
    return value


def check_local_path(what: str, path: object) -> str:
    """Return a path the application posts to: starts with a single `/`."""
    value = check_present(what, path)
    _reject_unsafe_chars(what, value)
    if not value.startswith("/") or value.startswith("//"):
        raise ValueError(f"{what} must be a path starting with a single '/'")
    return value


def check_region_id(id: object) -> str:
    """Return the id of a results region: `[a-z][a-z0-9-]*`."""
    value = check_present("results id", id)
    if not _RE_REGION_ID.fullmatch(value):
        raise ValueError(f"results id must match [a-z][a-z0-9-]*: {value}")
    return value


def check_sort_key(key: object) -> str:
    """Return a sort key: `[a-z0-9_.-]+`."""
    value = check_present("sort key", key)
    if not _RE_SORT_KEY.fullmatch(value):
        raise ValueError(f"sort key must match [a-z0-9_.-]+: {_describe(value)}")
    return value


def reject_parameters(what: str, href: str, *names: str) -> None:
    """Refuse a query parameter of href whose name is one of names."""
    q = href.find("?")
    if q < 0:
        return
    hash_at = href.find("#", q)
    query = href[q + 1 : len(href) if hash_at < 0 else hash_at]
    for pair in query.split("&"):
        eq = pair.find("=")
        name = pair if eq < 0 else pair[:eq]
        for forbidden in names:
            if name == forbidden:
                raise ValueError(f"{what} must not contain the parameter '{name}': {href}")


def rel_attr(href: str) -> Markup:
    """` rel="noopener noreferrer"` for an absolute http/https address, else empty."""
    if _RE_HREF_SCHEME.fullmatch(href):
        return Markup(' rel="noopener noreferrer"')
    return Markup("")


def _reject_unsafe_chars(what: str, value: str) -> None:
    r"""Refuse backslash and control characters (browsers read `/\` and a tab inside `//` as another site)."""
    if any(ch == "\\" or ch < " " or ch == "\x7f" for ch in value):
        raise ValueError(f"{what} must not contain a backslash or a control character")


def _describe(value: str) -> str:
    """Shorten a value for error messages (Checks.java describe)."""
    return value if len(value) <= 40 else value[:40] + "..."
