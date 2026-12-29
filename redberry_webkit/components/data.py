"""The data components of the catalogue (COMPONENTS.md §Data): cards, table, status, key values."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Self

from markupsafe import Markup, escape

from .base import (
    Component,
    check_href,
    check_local_path,
    check_present,
    check_sequence,
    check_sort_key,
    check_text,
    join,
    make,
    reject_parameters,
    rel_attr,
)

_SEAL: Final = object()

_ACTION_KINDS: Final = frozenset({"button", "postbutton", "actionbutton", "link"})


class Tone(StrEnum):
    """The five tones of a stat card value."""

    PRIMARY = "primary"
    POSITIVE = "positive"
    NEGATIVE = "negative"
    INFO = "info"
    WARNING = "warning"


class StatusKind(StrEnum):
    """The four kinds of a status pill: ok, err, warn, info."""

    OK = "ok"
    ERR = "err"
    WARN = "warn"
    INFO = "info"


@dataclass(frozen=True, slots=True)
class Card:
    """A stat card: a small muted label above a large value, optionally toned."""

    label: str
    value: str
    tone: Tone | None = None

    def __post_init__(self) -> None:
        """Check the label, the value and the optional tone."""
        check_text("card label", self.label)
        check_text("card value", self.value)
        if self.tone is not None and not isinstance(self.tone, Tone):
            raise TypeError(f"card tone must be a Tone, got {type(self.tone).__name__}")


@dataclass(frozen=True, slots=True)
class Column:
    """A table header: a label, an alignment and an optional sort key."""

    label: str
    right: bool = False
    sort_key: str | None = None

    def __post_init__(self) -> None:
        """Check the label, the alignment and the optional sort key."""
        check_text("column label", self.label)
        _check_bool("Column.right", self.right)
        if self.sort_key is not None:
            check_sort_key(self.sort_key)

    @classmethod
    def left(cls, label: str, sortable: str | None = None) -> Self:
        """A left-aligned column, sortable by `sortable` when given."""
        return cls(label, right=False, sort_key=sortable)

    @classmethod
    def right_aligned(cls, label: str, sortable: str | None = None) -> Self:
        """A right-aligned column, sortable by `sortable` when given."""
        return cls(label, right=True, sort_key=sortable)


@dataclass(frozen=True, slots=True)
class Sort:
    """The current sort of a table: a column key (None for none) and a direction."""

    key: str | None = None
    desc: bool = False

    def __post_init__(self) -> None:
        """Check the optional key and the direction."""
        if self.key is not None:
            check_sort_key(self.key)
        _check_bool("Sort.desc", self.desc)


class Cell:
    """A table cell: sealed, built only by its static methods."""

    __slots__ = ("_kind", "_classes", "_html")

    def __init__(self, seal: object, kind: str, classes: tuple[str, ...], html: Markup) -> None:
        """Refuse anything not built through the static methods (which pass the private `_SEAL`)."""
        if seal is not _SEAL:
            raise TypeError("cells are built only with the static methods of Cell")
        self._kind = kind
        self._classes = classes
        self._html = html

    @staticmethod
    def text(s: str) -> Cell:
        """A plain data cell; may be empty."""
        return Cell(_SEAL, "text", (), escape(check_present("cell text", s)))

    @staticmethod
    def number(s: str) -> Cell:
        """A numeric data cell (tabular figures); may be empty."""
        return Cell(_SEAL, "number", ("wk-num",), escape(check_present("cell text", s)))

    @staticmethod
    def muted(s: str) -> Cell:
        """An attenuated data cell; may be empty."""
        return Cell(_SEAL, "muted", ("wk-muted",), escape(check_present("cell text", s)))

    @staticmethod
    def link(text: str, href: str) -> Cell:
        """A link cell: the text may not be blank, the href follows the rule of `link`."""
        label = check_text("cell link text", text)
        target = check_href(href)
        html = Markup('<a class="wk-link" href="{}"{}>{}</a>').format(target, rel_attr(target), label)
        return Cell(_SEAL, "link", (), html)

    @staticmethod
    def status(kind: StatusKind, text: str, detail: str | None = None) -> Cell:
        """A status pill cell; `detail` is allowed only with kind err."""
        return Cell(_SEAL, "status", (), _status_html(kind, text, detail))

    @staticmethod
    def progress(percent: int, text: str) -> Cell:
        """A native progress bar with its formatted value; `percent` an int in 0..100."""
        value = _check_percent(percent)
        label = check_text("progress text", text)
        html = Markup(
            '<progress class="wk-progress" max="100" value="{}" aria-label="{}"></progress>'
            ' <span class="wk-num">{}</span>'
        ).format(value, label, label)
        return Cell(_SEAL, "progress", (), html)

    @staticmethod
    def actions(*children: object) -> Cell:
        """A cell of action buttons: only button, postbutton, actionbutton and link, at least one."""
        body = join("cell actions", children, _ACTION_KINDS)
        if not body:
            raise ValueError("an actions cell needs at least one child")
        return Cell(_SEAL, "actions", ("wk-actions",), body)


def cards(*items: Card) -> Component:
    """A grid of stat cards; a card without a tone is untoned."""
    parts: list[Markup] = []
    for card in items:
        if not isinstance(card, Card):
            raise TypeError(f"cards accepts only Card, got {type(card).__name__}")
        tone = "" if card.tone is None else f" wk-tone-{card.tone.value}"
        parts.append(
            Markup(
                '<div class="stat-card{}"><div class="stat-label">{}</div><div class="stat-value">{}</div></div>'
            ).format(tone, card.label, card.value)
        )
    return make("cards", Markup('<div class="stat-row">{}</div>').format(Markup("".join(parts))))


def table(
    columns: Sequence[Column],
    rows: Sequence[Sequence[Cell]],
    sort: Sort | None = None,
    base_href: str | None = None,
) -> Component:
    """A table of cells; a sortable column needs a sort state and a base href."""
    cols = _check_columns(columns)
    body = _check_rows(rows, len(cols))
    sortable = {col.sort_key for col in cols if col.sort_key is not None}
    if sortable and (sort is None or base_href is None):
        raise ValueError("sortable column needs a sort state")
    if sort is not None and not isinstance(sort, Sort):
        raise TypeError(f"sort must be a Sort, got {type(sort).__name__}")
    if base_href is not None:
        base = check_local_path("table base_href", base_href)
        reject_parameters("table base_href", base, "sort", "dir")
    else:
        base = ""
    state = Sort() if sort is None else sort
    if state.key is not None and state.key not in sortable:
        raise ValueError(f"table sort key is not the key of any sortable column: {state.key}")
    headers = Markup("".join(_header_html(col, state, base) for col in cols))
    if body:
        body_html = Markup(
            "".join(
                "<tr>" + "".join(_cell_html(col, cell) for col, cell in zip(cols, row, strict=True)) + "</tr>"
                for row in body
            )
        )
    else:
        body_html = Markup('<tr><td class="wk-empty" colspan="{}">Nessun dato</td></tr>').format(len(cols))
    html = Markup(
        '<div class="wk-table-wrap"><table class="wk-table"><thead><tr>{}</tr></thead><tbody>{}</tbody></table></div>'
    ).format(headers, body_html)
    return make("table", html)


def status(kind: StatusKind, text: str, detail: str | None = None) -> Component:
    """A status pill; `detail` is allowed only with kind err."""
    return make("status", _status_html(kind, text, detail))


def key_values(pairs: Sequence[tuple[str, str]]) -> Component:
    """A label/value list for detail pages; every pair is a (label, value) tuple."""
    entries = check_sequence("key values", pairs)
    parts: list[Markup] = []
    for pair in entries:
        if not isinstance(pair, (tuple, list)):
            raise TypeError(f"key value pair must be a (label, value) tuple, got {type(pair).__name__}")
        if len(pair) != 2:
            raise ValueError("key value pair must be a (label, value) tuple")
        label, value = pair
        label_text = check_text("key value label", label)
        value_text = check_present("key value value", value)
        parts.append(Markup("<dt>{}</dt><dd>{}</dd>").format(label_text, value_text))
    return make("keyvalues", Markup('<dl class="wk-kv">{}</dl>').format(Markup("".join(parts))))


def _status_html(kind: object, text: object, detail: object) -> Markup:
    """The pill markup, identical to `web.status_badge`: an error detail becomes title/data-error."""
    if not isinstance(kind, StatusKind):
        raise TypeError(f"status kind must be a StatusKind, got {type(kind).__name__}")
    label = check_text("status text", text)
    if detail is None:
        return Markup('<span class="wk-status {}">{}</span>').format(kind.value, label)
    detail_text = check_text("status detail", detail)
    if kind is not StatusKind.ERR:
        raise ValueError("status detail is allowed only with kind err")
    return Markup('<span class="wk-status {}" role="button" tabindex="0" title="{}" data-error="{}">{}</span>').format(
        kind.value, detail_text, detail_text, label
    )


def _header_html(col: Column, state: Sort, base: str) -> Markup:
    """One header cell: a plain label, or a sort link with aria-sort and an arrow."""
    right = Markup(' class="wk-right"') if col.right else Markup("")
    if col.sort_key is None:
        return Markup("<th{}>{}</th>").format(right, col.label)
    current = col.sort_key == state.key
    if current:
        direction = "asc" if state.desc else "desc"
        aria = "descending" if state.desc else "ascending"
        arrow = "▼" if state.desc else "▲"
    else:
        direction, aria, arrow = "asc", "none", ""
    separator = "&" if "?" in base else "?"
    href = f"{base}{separator}sort={col.sort_key}&dir={direction}"
    classes = "wk-sortable" + (" wk-right" if col.right else "")
    return Markup('<th class="{}" aria-sort="{}"><a class="wk-sort" href="{}">{}<span>{}</span></a></th>').format(
        classes, aria, href, col.label, arrow
    )


def _cell_html(col: Column, cell: Cell) -> Markup:
    """One data cell: `wk-right` first in a right column, except for a progress cell."""
    classes: list[str] = []
    if cell._kind == "progress":
        classes.append("wk-progress-cell")
        if col.right:
            classes.append("wk-right")
    else:
        if col.right:
            classes.append("wk-right")
        classes.extend(cell._classes)
    if classes:
        return Markup(f'<td class="{" ".join(classes)}">{cell._html}</td>')
    return Markup(f"<td>{cell._html}</td>")


def _check_columns(columns: object) -> list[Column]:
    """Validate the columns: a sequence of Column, at least one."""
    items = check_sequence("table columns", columns)
    cols: list[Column] = []
    for column in items:
        if not isinstance(column, Column):
            raise TypeError(f"table columns must be Column, got {type(column).__name__}")
        cols.append(column)
    if not cols:
        raise ValueError("a table needs at least one column")
    return cols


def _check_rows(rows: object, column_count: int) -> list[list[Cell]]:
    """Validate the rows: a sequence of rows, each a sequence of exactly `column_count` Cells."""
    items = check_sequence("table rows", rows)
    body: list[list[Cell]] = []
    for index, row in enumerate(items):
        cells = check_sequence(f"table row {index}", row)
        if len(cells) != column_count:
            raise ValueError(f"table row {index} has {len(cells)} cells, expected {column_count}")
        row_cells: list[Cell] = []
        for cell in cells:
            if not isinstance(cell, Cell):
                raise TypeError(f"table row {index} contains {type(cell).__name__}, expected Cell")
            row_cells.append(cell)
        body.append(row_cells)
    return body


def _check_percent(percent: object) -> int:
    """Validate a progress percent: an int (not a bool) in 0..100."""
    if isinstance(percent, bool) or not isinstance(percent, int):
        raise TypeError(f"progress percent must be an int, got {type(percent).__name__}")
    if not 0 <= percent <= 100:
        raise ValueError("progress percent must be between 0 and 100")
    return percent


def _check_bool(what: str, value: object) -> None:
    """Validate a boolean field."""
    if not isinstance(value, bool):
        raise TypeError(f"{what} must be a bool, got {type(value).__name__}")
