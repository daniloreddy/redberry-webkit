"""Validation of the application's own `static/app.css`: only `:root` blocks redefining `--*` variables."""

from __future__ import annotations

import re

_SELECTORS = re.compile(r""":root(\[\s*data-theme\s*=\s*(["'])dark\2\s*\])?""")
_PROPERTY = re.compile(r"""--[A-Za-z0-9_-]+""")
_WS = re.compile(r"\s+")
_BOM = "\ufeff"


def validate_app_css(css: str) -> None:
    """Refuse anything but `:root` / `:root[data-theme="dark"]` blocks with `--*` properties, as `ValueError`.

    The message names the line and the reason of the first violation (`app.css line N: ...`), like webkit-j.
    """
    text = _blank_comments(css[1:] if css.startswith(_BOM) else css)
    n = len(text)
    i = 0
    while i < n:
        if text[i].isspace():
            i += 1
            continue
        # a prelude: everything up to '{' (a block) or ';' (a statement such as @import)
        start = i
        while i < n and text[i] not in "{;}":
            i += 1
        line = _line_at(text, start)
        prelude = _WS.sub(" ", text[start:i].strip())
        if prelude.startswith("@"):
            raise _refuse(line, "at-rules (@import, @media, @font-face, ...) are not allowed")
        if i >= n or text[i] != "{":
            raise _refuse(line, 'only :root and :root[data-theme="dark"] blocks are allowed')
        if not _SELECTORS.fullmatch(prelude):
            raise _refuse(line, f"selector '{prelude}' is not allowed: only :root and :root[data-theme=\"dark\"]")
        i = _block(text, i + 1)


def _block(text: str, start: int) -> int:
    """Validate the declarations of one block, from after its `{`; return the index after `}`."""
    n = len(text)
    i = start
    decl_start = start
    depth = 0
    quote = ""
    while i < n:
        c = text[i]
        if quote:
            if c == quote:
                quote = ""
        elif c in ("'", '"'):
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth = max(0, depth - 1)
        elif c == "{":
            raise _refuse(_line_at(text, i), "nested rules are not allowed")
        elif depth == 0 and c in (";", "}"):
            _declaration(text, decl_start, i)
            if c == "}":
                return i + 1
            decl_start = i + 1
        i += 1
    raise _refuse(_line_at(text, start), "unterminated block: missing }")


def _declaration(text: str, start: int, end: int) -> None:
    """Validate one declaration between two `;` (or the final `}`) of a block."""
    raw = text[start:end]
    if not raw.strip():
        return
    first = start
    while first < end and text[first].isspace():
        first += 1
    line = _line_at(text, first)
    colon = raw.find(":")
    name = raw[:colon].strip() if colon >= 0 else ""
    if not _PROPERTY.fullmatch(name):
        raise _refuse(line, "only --* custom properties are allowed")
    if not raw[colon + 1 :].strip():
        raise _refuse(line, f"custom property {name} has no value")


def _line_at(text: str, index: int) -> int:
    """The 1-based line number of `index` in `text`."""
    return text.count("\n", 0, index) + 1


def _blank_comments(css: str) -> str:
    """Replace every comment with spaces (line breaks kept), so line numbers stay exact."""
    out: list[str] = []
    i = 0
    n = len(css)
    while i < n:
        if css.startswith("/*", i):
            end = css.find("*/", i + 2)
            if end < 0:
                raise _refuse(_line_at(css, i), "unterminated comment")
            for j in range(i, end + 2):
                out.append("\n" if css[j] == "\n" else " ")
            i = end + 2
        else:
            out.append(css[i])
            i += 1
    return "".join(out)


def _refuse(line: int, reason: str) -> ValueError:
    """The violation error: `app.css line N: reason`."""
    return ValueError(f"app.css line {line}: {reason}")
