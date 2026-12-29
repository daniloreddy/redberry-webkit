"""Custom components: a script and/or stylesheet an app brings itself, declared with a reason and checked at startup."""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from markupsafe import Markup

from ..components.base import check_text
from ..components.classes import ALLOWED_CLASSES

logger = logging.getLogger(__name__)

_NAME_RE: Final = re.compile(r"[a-z][a-z0-9-]{1,30}")
_MIN_REASON: Final = 10
_WARN_ABOVE: Final = 3

_CLASS_REF: Final = re.compile(r"\.(-?[A-Za-z_][A-Za-z0-9_-]*)")
_CSS_VALUE_SEPARATORS: Final = re.compile(r"[\s,/]+")
_URL: Final = re.compile(r"url\s*\(", re.IGNORECASE)
_IMPORTANT: Final = re.compile(r"!\s*important", re.IGNORECASE)
_HEX_COLOUR: Final = re.compile(r"#[0-9A-Fa-f]")
_COLOUR_FUNCTION: Final = re.compile(
    r"(?<![A-Za-z0-9_-])(rgb|rgba|hsl|hsla|hwb|lab|lch|oklab|oklch|color|color-mix)\s*\(",
    re.IGNORECASE,
)
_PAGE_ELEMENT: Final = re.compile(r"(^|[\s>+~(,])(html|body)(?![A-Za-z0-9_-])", re.IGNORECASE)
_WS: Final = re.compile(r"\s+")
_BOM = "\ufeff"

_COLOUR_PROPERTIES: Final = frozenset(
    {
        "color",
        "background",
        "background-color",
        "border",
        "border-color",
        "outline",
        "outline-color",
        "fill",
        "stroke",
    }
)
_NAMED_COLOUR_TEXT: Final = (
    "aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue"
    " blueviolet brown burlywood cadetblue chartreuse chocolate coral cornflowerblue"
    " cornsilk crimson cyan darkblue darkcyan darkgoldenrod darkgray darkgreen"
    " darkgrey darkkhaki darkmagenta darkolivegreen darkorange darkorchid darkred"
    " darksalmon darkseagreen darkslateblue darkslategray darkslategrey"
    " darkturquoise darkviolet deeppink deepskyblue dimgray dimgrey dodgerblue"
    " firebrick floralwhite forestgreen fuchsia gainsboro ghostwhite gold goldenrod"
    " gray green greenyellow grey honeydew hotpink indianred indigo ivory khaki"
    " lavender lavenderblush lawngreen lemonchiffon lightblue lightcoral lightcyan"
    " lightgoldenrodyellow lightgray lightgreen lightgrey lightpink lightsalmon"
    " lightseagreen lightskyblue lightslategray lightslategrey lightsteelblue"
    " lightyellow lime limegreen linen magenta maroon mediumaquamarine mediumblue"
    " mediumorchid mediumpurple mediumseagreen mediumslateblue mediumspringgreen"
    " mediumturquoise mediumvioletred midnightblue mintcream mistyrose moccasin"
    " navajowhite navy oldlace olive olivedrab orange orangered orchid"
    " palegoldenrod palegreen paleturquoise palevioletred papayawhip peachpuff peru"
    " pink plum powderblue purple rebeccapurple red rosybrown royalblue saddlebrown"
    " salmon sandybrown seagreen seashell sienna silver skyblue slateblue slategray"
    " slategrey snow springgreen steelblue tan teal thistle tomato turquoise violet"
    " wheat white whitesmoke yellow yellowgreen"
)
#: The CSS named colours, checked only in colour properties and never in a value containing `var(`.
_NAMED_COLOURS: Final = frozenset(_NAMED_COLOUR_TEXT.split(" "))

_JS_RULES: Final = (
    ("innerHTML", re.compile("innerHTML")),
    ("outerHTML", re.compile("outerHTML")),
    ("insertAdjacentHTML", re.compile("insertAdjacentHTML")),
    ("document.write", re.compile(r"document\s*\.\s*write")),
    ("eval(", re.compile(r"(?<![A-Za-z0-9_$])eval\s*\(")),
    ("new Function", re.compile(r"new\s+Function(?![A-Za-z0-9_$])")),
    (".style", re.compile(r"\.\s*style(?![A-Za-z0-9_$])")),
    ("setAttribute('style'", re.compile(r"""setAttribute\s*\(\s*['"]style['"]""")),
    ("createElement('script')", re.compile(r"""createElement\s*\(\s*['"]script['"]""", re.IGNORECASE)),
    ("import(", re.compile(r"(?<![A-Za-z0-9_$])import\s*\(")),
    ("http://", re.compile("http://")),
    ("https://", re.compile("https://")),
)


@dataclass(frozen=True)
class CustomComponent:
    """A component an app brings itself because the catalogue does not cover the need: a script, a
    stylesheet or both, loaded in the head of every page from `static/custom/<name>.js`/`.css`.

    It needs the owner's approval: catalogue first, ask before declaring, and write in `reason` why
    the catalogue is not enough (at least 10 characters). At least one of `script`/`style` must be
    set; `build` checks that, the unique name and the files at startup, before the engine exists.
    """

    name: str
    reason: str
    script: bool = False
    style: bool = False

    def __post_init__(self) -> None:
        name = check_text("custom component name", self.name)
        if not _NAME_RE.fullmatch(name):
            raise ValueError(f"custom component name must match [a-z][a-z0-9-]{{1,30}}: {name}")
        reason = check_text("custom component reason", self.reason)
        if len(reason.strip()) < _MIN_REASON:
            raise ValueError(
                f"custom component '{name}' needs a reason of at least {_MIN_REASON} characters: "
                "why the catalogue is not enough"
            )

    @property
    def script_path(self) -> str:
        """The public path of the script: `/ui/_static/custom/<name>.js`."""
        return f"/ui/_static/custom/{self.name}.js"

    @property
    def style_path(self) -> str:
        """The public path of the stylesheet: `/ui/_static/custom/<name>.css`."""
        return f"/ui/_static/custom/{self.name}.css"


def validate_custom_css(name: str, css: str) -> None:
    """Refuse anything but plain rules scoped to the component's `x-<name>` classes, as `ValueError`.

    Plain rules only: no at-rules, no nested rules, no `url(`, no `!important`, no `position: fixed`,
    no `#id`, no `:root`/`html`/`body`, no bare `*` subject; every selector's first compound carries
    an `x-<name>` (or `x-<name>-...`) class and every class used is that family or in the catalogue;
    colours only through `var(--...)`. The message is `line N: reason` of the first violation.
    """
    text = _blank_comments(css[1:] if css.startswith(_BOM) else css)
    n = len(text)
    i = 0
    while i < n:
        if text[i].isspace():
            i += 1
            continue
        start = i
        while i < n and text[i] not in "{;}":
            i += 1
        line = _line_at(text, start)
        prelude = _WS.sub(" ", text[start:i].strip())
        if prelude.startswith("@"):
            raise _refuse(line, "at-rules (@media, @import, @font-face, @keyframes, ...) are not allowed")
        if i >= n or text[i] != "{":
            raise _refuse(line, "expected a rule: selector { declarations }")
        _selectors(name, prelude, line)
        i = _block(text, i + 1)


def validate_custom_js(name: str, js: str) -> None:
    """Refuse the APIs that inject markup or code, touch inline styles or reach another origin, as `ValueError`.

    A textual scan, comments and strings included: `innerHTML`, `outerHTML`, `insertAdjacentHTML`,
    `document.write`, `eval(`, `new Function`, `.style`, `setAttribute('style'`,
    `createElement('script')`, `import(`, `http://`, `https://`. It is not a parser, so a forbidden
    call built at run time (for example `window["eval"]`) is not seen. The message is
    `line N: reason` of the first violation.
    """
    for index, line in enumerate(js.split("\n")):
        for label, pattern in _JS_RULES:
            if pattern.search(line):
                raise ValueError(f"line {index + 1}: '{label}' is not allowed (the scan applies also inside comments)")


def load_custom(components: Sequence[CustomComponent], static_dir: Path) -> Markup:
    """Validate the declared custom components and return the head tags that load them.

    Per component in declaration order the stylesheet comes first, then the script (`defer`). Checks
    unique names, that each component sets at least one flag, and that every file exists and passes
    its validation; a refusal names the component, the file and the line. Logs one info line per
    component and one warning above three components.
    """
    items = list(components)
    _check_unique_names(items)
    tags: list[str] = []
    for comp in items:
        if not comp.script and not comp.style:
            raise ValueError(f"custom component '{comp.name}': needs script, style or both")
        if comp.style:
            _validate_file(static_dir, comp.name, "css")
            tags.append(f'<link rel="stylesheet" href="{comp.style_path}">')
        if comp.script:
            _validate_file(static_dir, comp.name, "js")
            tags.append(f'<script src="{comp.script_path}" defer></script>')
    _log_components(items)
    return Markup("".join(tags))


def _check_unique_names(items: Sequence[CustomComponent]) -> None:
    """Refuse two components with the same name: the file base name would collide."""
    seen: set[str] = set()
    for comp in items:
        if comp.name in seen:
            raise ValueError(f"duplicate custom component name: {comp.name}")
        seen.add(comp.name)


def _validate_file(static_dir: Path, name: str, ext: str) -> None:
    """Read and validate one component file; the error names the component, the file and the line."""
    path = static_dir / "custom" / f"{name}.{ext}"
    rel = f"{static_dir.name}/custom/{name}.{ext}"
    if not path.is_file():
        raise ValueError(f"custom component '{name}': missing file {rel}")
    try:
        text = path.read_text(encoding="utf-8")
        if ext == "css":
            validate_custom_css(name, text)
        else:
            validate_custom_js(name, text)
    except ValueError as exc:
        raise ValueError(f"custom component '{name}': {rel}: {exc}") from None


def _log_components(items: Sequence[CustomComponent]) -> None:
    """Log one info line per component, and one warning when more than three are declared."""
    for comp in items:
        logger.info("custom component %s: %s", comp.name, comp.reason)
    if len(items) > _WARN_ABOVE:
        logger.warning(
            "%d custom components declared (more than %d): propose the reusable ones for the catalogue",
            len(items),
            _WARN_ABOVE,
        )


def _selectors(name: str, prelude: str, line: int) -> None:
    """Validate every comma-separated selector of a rule's prelude."""
    for raw in _split_top(prelude, ","):
        selector = raw.strip()
        if not selector:
            raise _refuse(line, "empty selector")
        plain = _blank_brackets(selector)
        if "#" in plain:
            raise _refuse(line, f"selector '{selector}': #id selectors are not allowed")
        if ":root" in plain or _PAGE_ELEMENT.search(plain):
            raise _refuse(line, f"selector '{selector}': :root, html and body are not allowed")
        compounds = _compounds(plain)
        if compounds[-1] == "*":
            raise _refuse(line, f"selector '{selector}': a bare * subject is not allowed")
        if not _has_own_class(compounds[0], name):
            raise _refuse(
                line,
                f"selector '{selector}': the first compound selector must contain a class x-{name} or x-{name}-...",
            )
        for match in _CLASS_REF.finditer(plain):
            cls = match.group(1)
            if not _is_own(cls, name) and cls not in ALLOWED_CLASSES:
                raise _refuse(
                    line,
                    f"class '{cls}' is not allowed: only x-{name}* and the classes of the catalogue",
                )


def _is_own(cls: str, name: str) -> bool:
    """Whether a class belongs to the component's family: `x-<name>` or `x-<name>-...`."""
    return cls == f"x-{name}" or cls.startswith(f"x-{name}-")


def _has_own_class(compound: str, name: str) -> bool:
    """Whether a compound selector carries at least one class of the component's family."""
    return any(_is_own(match.group(1), name) for match in _CLASS_REF.finditer(compound))


def _compounds(selector: str) -> list[str]:
    """The compound selectors of one selector, split on whitespace and combinators outside `(...)`."""
    out: list[str] = []
    cur: list[str] = []
    depth = 0
    for c in selector:
        if c == "(":
            depth += 1
        elif c == ")":
            depth = max(0, depth - 1)
        if depth == 0 and (c.isspace() or c in ">+~"):
            if cur:
                out.append("".join(cur))
                cur = []
        else:
            cur.append(c)
    if cur:
        out.append("".join(cur))
    if not out:
        out.append("")
    return out


def _split_top(s: str, sep: str) -> list[str]:
    """Split `s` on `sep` at bracket depth 0, so a comma inside `(...)`/`[...]` never splits."""
    out: list[str] = []
    depth = 0
    frm = 0
    for i, c in enumerate(s):
        if c in ("(", "["):
            depth += 1
        elif c in (")", "]"):
            depth = max(0, depth - 1)
        elif c == sep and depth == 0:
            out.append(s[frm:i])
            frm = i + 1
    out.append(s[frm:])
    return out


def _blank_brackets(selector: str) -> str:
    """Empty the inside of `[...]` so an attribute value is never read as class or id."""
    out: list[str] = []
    depth = 0
    for c in selector:
        if c == "[":
            depth += 1
            out.append(c)
        elif c == "]" and depth > 0:
            depth -= 1
            out.append(c)
        elif depth == 0:
            out.append(c)
    return "".join(out)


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
    if colon < 0:
        raise _refuse(line, "declaration without ':'")
    prop = raw[:colon].strip().lower()
    value = raw[colon + 1 :].strip()
    if _URL.search(value):
        raise _refuse(line, "url( is not allowed")
    if _IMPORTANT.search(value):
        raise _refuse(line, "!important is not allowed")
    if _HEX_COLOUR.search(value):
        raise _refuse(line, "literal colour (#hex) is not allowed: use var(--...)")
    fn = _COLOUR_FUNCTION.search(value)
    if fn:
        raise _refuse(line, f"literal colour function {fn.group(1).lower()}( is not allowed: use var(--...)")
    lower = value.lower()
    if prop == "position" and _WS.sub(" ", lower) == "fixed":
        raise _refuse(line, "position: fixed is not allowed: a component stays in the page flow")
    if prop in _COLOUR_PROPERTIES and "var(" not in lower:
        for token in _CSS_VALUE_SEPARATORS.split(lower):
            if token in _NAMED_COLOURS:
                raise _refuse(line, f"named colour '{token}' is not allowed in {prop}: use var(--...)")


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
    """The violation error: `line N: reason`."""
    return ValueError(f"line {line}: {reason}")
