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
