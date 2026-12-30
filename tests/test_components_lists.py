"""Validation and behaviour of the list components (COMPONENTS.md §Lists and search, §Live)."""

from __future__ import annotations

from datetime import UTC

import pytest

from redberry_webkit.components import ui

BASE = "/ui/items?kind=a&q=x y"


def test_page_below_one_is_clamped_to_one() -> None:
    pager = ui.Pager(0, 25, 120, [25, 50, 100], BASE)
    assert pager.page == 1
    assert pager.offset == 0
    assert pager.first == 1
    assert pager.last == 25


def test_page_above_the_last_is_clamped_to_the_last() -> None:
    pager = ui.Pager(999, 25, 120, [25, 50, 100], BASE)
    assert pager.pages == 5
    assert pager.page == 5
    assert pager.offset == 100
    assert pager.first == 101
    assert pager.last == 120


def test_an_empty_list_has_no_rows() -> None:
    pager = ui.Pager(3, 25, 0, [25, 50, 100], BASE)
    assert pager.pages == 1
    assert pager.page == 1
    assert pager.first == 0
    assert pager.last == 0


def test_a_base_href_with_a_paging_parameter_is_refused() -> None:
    for base in ["/ui/items?page=2", "/ui/items?kind=a&per_page=25"]:
        with pytest.raises(ValueError):
            ui.Pager(1, 25, 10, [25], base)


def test_a_search_form_refuses_a_checkbox() -> None:
    with pytest.raises(ValueError):
        ui.search_form("/ui/items", [ui.FormField.checkbox("active", "Active")], "Search")


def test_live_refuses_seconds_below_the_minimum() -> None:
    with pytest.raises(ValueError):
        ui.live(1, "/ui/live-test", UTC, ui.text("Body"))


def test_live_refuses_a_fragment_path_outside_ui() -> None:
    with pytest.raises(ValueError):
        ui.live(10, "/admin/live", UTC, ui.text("Body"))


def _pager_nav_span(page: int, total: int) -> str:
    html = str(ui.pager(ui.Pager(page, 25, total, [25, 50, 100], "/ui/items")).__html__())
    start = html.find('<span class="wk-pager-nav">')
    if start < 0:
        return ""
    return html[start : html.index('<span class="wk-muted wk-pager-sizes">')]


def _link(rel: str, page: int, glyph: str) -> str:
    href = f"/ui/items?page={page}&amp;per_page=25"
    return f'<a class="wk-btn wk-btn-secondary" rel="{rel}" href="{href}">{glyph}</a>'


def _disabled(glyph: str) -> str:
    return f'<span class="wk-btn wk-btn-secondary" aria-disabled="true">{glyph}</span>'


def _nav(first: str, prev: str, page: int, next_: str, last: str) -> str:
    current = f'<span class="wk-muted">Pagina {page} di 5</span>'
    return f'<span class="wk-pager-nav">{first}{prev}{current}{next_}{last}</span>'


def test_the_first_page_disables_first_and_previous() -> None:
    expected = _nav(_disabled("«"), _disabled("‹"), 1, _link("next", 2, "›"), _link("last", 5, "»"))
    assert _pager_nav_span(1, 120) == expected


def test_a_middle_page_links_every_step() -> None:
    expected = _nav(_link("first", 1, "«"), _link("prev", 2, "‹"), 3, _link("next", 4, "›"), _link("last", 5, "»"))
    assert _pager_nav_span(3, 120) == expected


def test_the_last_page_disables_next_and_last() -> None:
    expected = _nav(_link("first", 1, "«"), _link("prev", 4, "‹"), 5, _disabled("›"), _disabled("»"))
    assert _pager_nav_span(5, 120) == expected


def test_a_single_page_has_no_navigation() -> None:
    assert _pager_nav_span(1, 25) == ""
