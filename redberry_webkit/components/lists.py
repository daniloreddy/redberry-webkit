"""The list components of the catalogue (COMPONENTS.md §Lists and search): results, search form, pager."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from markupsafe import Markup

from .base import (
    Component,
    check_local_path,
    check_region_id,
    check_sequence,
    check_text,
    join,
    make,
    reject_parameters,
)
from .forms import FormField, render_field

_SEARCH_TYPES: Final = frozenset({"text", "number", "search", "select", "date", "hidden"})


@dataclass(frozen=True, slots=True)
class Pager:
    """The state of a paged list: the requested page, the size, the total, the sizes and the base href.

    `page` is clamped into [1, pages()] at construction, so the app passes the raw user input.
    """

    page: int
    page_size: int
    total: int
    page_sizes: Sequence[int]
    base_href: str

    def __post_init__(self) -> None:
        """Check the arguments and clamp `page` into [1, pages()]."""
        size = _check_int("pager page size", self.page_size)
        if size < 1:
            raise ValueError(f"pager page size must be at least 1: {size}")
        total = _check_int("pager total", self.total)
        if total < 0:
            raise ValueError(f"pager total must not be negative: {total}")
        object.__setattr__(self, "page_sizes", _check_page_sizes(self.page_sizes))
        base = check_local_path("pager base_href", self.base_href)
        reject_parameters("pager base_href", base, "page", "per_page")
        page = _check_int("pager page", self.page)
        object.__setattr__(self, "page", max(1, min(page, _pages_of(total, size))))

    @property
    def pages(self) -> int:
        """The number of pages: max(1, ceil(total / page_size))."""
        return _pages_of(self.total, self.page_size)

    @property
    def offset(self) -> int:
        """The number of rows to skip in the application's query: (page - 1) * page_size."""
        return (self.page - 1) * self.page_size

    @property
    def first(self) -> int:
        """The 1-based number of the first row shown, 0 when total is 0."""
        return 0 if self.total == 0 else self.offset + 1

    @property
    def last(self) -> int:
        """The 1-based number of the last row shown, 0 when total is 0, capped at total."""
        return 0 if self.total == 0 else min(self.total, self.offset + self.page_size)


def results(id: str, *children: object) -> Component:
    """A replaceable region: links and forms inside it refresh only this region and push the URL (htmx boost)."""
    region = check_region_id(id)
    body = join("results children", children)
    html = Markup(
        '<div id="wk-r-{}" class="wk-results" hx-boost="true" hx-target="#wk-r-{}"'
        ' hx-select="#wk-r-{}" hx-swap="outerHTML">{}</div>'
    ).format(region, region, region, body)
    return make("results", html)


def search_form(
    action: str, fields: Sequence[FormField], submit_label: str, results_id: str | None = None
) -> Component:
    """A GET search form: the fields build the query; with `results_id` it also refreshes that region while typing."""
    target = check_local_path("search form action", action)
    if "?" in target:
        raise ValueError(f"search form action must not contain '?': {target}")
    label = check_text("search form submit label", submit_label)
    checked = _check_search_fields(fields)
    live_attrs = Markup("")
    if results_id is not None:
        region = check_region_id(results_id)
        live_attrs = Markup(
            ' hx-get="{}" hx-trigger="input delay:300ms, submit" hx-target="#wk-r-{}"'
            ' hx-select="#wk-r-{}" hx-swap="outerHTML" hx-push-url="true"'
        ).format(target, region, region)
    body = Markup("".join(render_field(field) for field in checked))
    submit = Markup('<button class="wk-btn wk-btn-secondary" type="submit">{}</button>').format(label)
    html = Markup('<form class="wk-search" method="get" action="{}"{}>{}{}</form>').format(
        target, live_attrs, body, submit
    )
    return make("searchform", html)


def pager(pager: Pager) -> Component:
    """First/previous/next/last links, the count and the page-size choice of a list inside a results region."""
    if not isinstance(pager, Pager):
        raise TypeError(f"pager must be a Pager, got {type(pager).__name__}")
    pages = pager.pages
    count = "0 di 0" if pager.total == 0 else f"{pager.first}–{pager.last} di {pager.total}"
    nav = _pager_nav(pager, pages)
    sizes = Markup(
        "".join(
            Markup('<strong aria-current="true">{}</strong>').format(size)
            if size == pager.page_size
            else Markup('<a href="{}">{}</a>').format(_pager_href(pager, 1, size), size)
            for size in pager.page_sizes
        )
    )
    html = Markup(
        '<nav class="wk-pager" aria-label="Paginazione"><span class="wk-muted">{}</span>{}'
        '<span class="wk-muted wk-pager-sizes">Per pagina: {}</span></nav>'
    ).format(count, nav, sizes)
    return make("pager", html)


def _pager_nav(pager: Pager, pages: int) -> Markup:
    """The navigation span (absent with one page): first/prev, current page, next/last; unavailable ones disabled."""
    page = pager.page
    if pages <= 1:
        return Markup("")
    size = pager.page_size
    at_start = page <= 1
    at_end = page >= pages
    items = [
        _pager_item("first", None if at_start else _pager_href(pager, 1, size), "«"),
        _pager_item("prev", None if at_start else _pager_href(pager, page - 1, size), "‹"),
        Markup('<span class="wk-muted">Pagina {} di {}</span>').format(page, pages),
        _pager_item("next", None if at_end else _pager_href(pager, page + 1, size), "›"),
        _pager_item("last", None if at_end else _pager_href(pager, pages, size), "»"),
    ]
    return Markup('<span class="wk-pager-nav">{}</span>').format(Markup("".join(items)))


def _pager_item(rel: str, href: str | None, glyph: str) -> Markup:
    """One navigation item: a link with the `rel` of its step, or a disabled span when `href` is None."""
    if href is None:
        return Markup('<span class="wk-btn wk-btn-secondary" aria-disabled="true">{}</span>').format(glyph)
    return Markup('<a class="wk-btn wk-btn-secondary" rel="{}" href="{}">{}</a>').format(rel, href, glyph)


def _pager_href(pager: Pager, page: int, size: int) -> str:
    """The href of a pager link: base href plus `page=N&per_page=S`, always in this order."""
    separator = "&" if "?" in pager.base_href else "?"
    return f"{pager.base_href}{separator}page={page}&per_page={size}"


def _check_search_fields(fields: Sequence[FormField]) -> list[FormField]:
    """Check the fields: each a FormField of an allowed kind, the names unique."""
    entries = check_sequence("search form fields", fields)
    checked: list[FormField] = []
    seen: set[str] = set()
    for item in entries:
        if not isinstance(item, FormField):
            raise TypeError(f"search form fields must be FormField, got {type(item).__name__}")
        if item.kind not in _SEARCH_TYPES:
            raise ValueError(f"a search form does not take a {item.kind} field: {item.name}")
        if item.name in seen:
            raise ValueError(f"duplicate field name: {item.name}")
        seen.add(item.name)
        checked.append(item)
    return checked


def _check_page_sizes(page_sizes: object) -> tuple[int, ...]:
    """Validate the page sizes: a non-empty sequence of ints, each at least 1."""
    entries = check_sequence("pager page sizes", page_sizes)
    if not entries:
        raise ValueError("pager page sizes must not be empty")
    sizes: list[int] = []
    for item in entries:
        size = _check_int("pager page size", item)
        if size < 1:
            raise ValueError(f"pager page sizes must be at least 1: {size}")
        sizes.append(size)
    return tuple(sizes)


def _check_int(what: str, value: object) -> int:
    """Validate an int argument (a bool is not an int here)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{what} must be an int, got {type(value).__name__}")
    return value


def _pages_of(total: int, page_size: int) -> int:
    """The number of pages: max(1, ceil(total / page_size))."""
    return max(1, -(-total // page_size))
