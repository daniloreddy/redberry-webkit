"""Validation and refusals of the data components (COMPONENTS.md §Data)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import cast

import pytest
from markupsafe import Markup

from redberry_webkit.components import ui


def test_cell_cannot_be_built_outside_the_static_methods() -> None:
    with pytest.raises(TypeError, match="built only with the static methods of Cell"):
        ui.Cell(object(), "text", (), Markup(""))


def test_progress_percent_must_be_an_int() -> None:
    with pytest.raises(TypeError):
        ui.Cell.progress(cast("int", 45.5), "45 %")
    with pytest.raises(TypeError):
        ui.Cell.progress(True, "45 %")


def test_progress_percent_bounds() -> None:
    with pytest.raises(ValueError):
        ui.Cell.progress(101, "x")
    with pytest.raises(ValueError):
        ui.Cell.progress(-1, "x")


def test_progress_text_must_not_be_blank() -> None:
    with pytest.raises(ValueError):
        ui.Cell.progress(45, "   ")


def test_cell_link_needs_text_and_a_safe_href() -> None:
    with pytest.raises(ValueError):
        ui.Cell.link(" ", "/ui/a")
    with pytest.raises(ValueError):
        ui.Cell.link("x", "javascript:x")


def test_status_kind_must_be_a_status_kind() -> None:
    with pytest.raises(TypeError):
        ui.status(cast("ui.StatusKind", "ok"), "T")
    with pytest.raises(TypeError):
        ui.Cell.status(cast("ui.StatusKind", "ok"), "T")


def test_status_text_must_not_be_blank() -> None:
    with pytest.raises(ValueError):
        ui.status(ui.StatusKind.OK, " ")


def test_status_detail_is_allowed_only_with_err() -> None:
    for kind in (ui.StatusKind.OK, ui.StatusKind.WARN, ui.StatusKind.INFO):
        with pytest.raises(ValueError):
            ui.status(kind, "T", "boom")
        with pytest.raises(ValueError):
            ui.Cell.status(kind, "T", "boom")
    with pytest.raises(ValueError):
        ui.status(ui.StatusKind.ERR, "T", " ")


def test_table_row_length_must_match_the_columns() -> None:
    with pytest.raises(ValueError, match="expected 1"):
        ui.table([ui.Column.left("A")], [[ui.Cell.text("x"), ui.Cell.text("y")]])


def test_table_needs_at_least_one_column() -> None:
    with pytest.raises(ValueError):
        ui.table([], [])


def test_table_items_must_be_cells() -> None:
    with pytest.raises(TypeError):
        ui.table([ui.Column.left("A")], cast("Sequence[Sequence[ui.Cell]]", [["raw"]]))


def test_table_refuses_bare_strings() -> None:
    with pytest.raises(TypeError):
        ui.table(cast("Sequence[ui.Column]", "Name"), [])
    with pytest.raises(TypeError):
        ui.table([ui.Column.left("A")], cast("Sequence[Sequence[ui.Cell]]", "abc"))
    with pytest.raises(TypeError):
        ui.table([ui.Column.left("A")], [cast("Sequence[ui.Cell]", "abc")])


def test_sortable_column_needs_a_sort_state() -> None:
    columns = [ui.Column.left("Name", "name")]
    rows = [[ui.Cell.text("x")]]
    with pytest.raises(ValueError, match="sortable column needs a sort state"):
        ui.table(columns, rows)
    with pytest.raises(ValueError, match="sortable column needs a sort state"):
        ui.table(columns, rows, ui.Sort("name"))
    with pytest.raises(ValueError, match="sortable column needs a sort state"):
        ui.table(columns, rows, None, "/ui/items")


def test_base_href_must_not_carry_sort_or_dir() -> None:
    columns = [ui.Column.left("Name", "name")]
    rows = [[ui.Cell.text("x")]]
    with pytest.raises(ValueError):
        ui.table(columns, rows, ui.Sort("name"), "/ui/items?sort=x")
    with pytest.raises(ValueError):
        ui.table(columns, rows, ui.Sort("name"), "/ui/items?dir=asc")


def test_sort_key_must_be_a_sortable_column() -> None:
    with pytest.raises(ValueError, match="sort key"):
        ui.table([ui.Column.left("Name", "name")], [[ui.Cell.text("x")]], ui.Sort("other"), "/ui/i")


def test_header_link_reverses_direction_when_sort_is_descending() -> None:
    rendered = str(
        ui.table(
            [ui.Column.left("Name", "name"), ui.Column.right_aligned("Qty", "qty")],
            [[ui.Cell.text("a"), ui.Cell.number("1")]],
            ui.Sort("qty", True),
            "/ui/items",
        ).__html__()
    )
    assert 'href="/ui/items?sort=qty&amp;dir=asc"' in rendered
    assert 'aria-sort="descending"' in rendered
    assert "▼" in rendered
    assert 'href="/ui/items?sort=name&amp;dir=asc"' in rendered
    assert 'aria-sort="none"' in rendered


def test_card_rejects_a_wrong_tone() -> None:
    with pytest.raises(TypeError):
        ui.Card("A", "1", cast("ui.Tone | None", "primary"))


def test_column_label_must_not_be_blank() -> None:
    with pytest.raises(ValueError):
        ui.Column.left(" ")


def test_sort_key_must_match_the_pattern() -> None:
    with pytest.raises(ValueError):
        ui.Column.left("Name", "Bad Key")
    with pytest.raises(ValueError):
        ui.Sort("Bad Key")


def test_key_values_rejects_a_bare_string() -> None:
    with pytest.raises(TypeError):
        ui.key_values(cast("Sequence[tuple[str, str]]", "ab"))


def test_key_values_pairs_must_be_pairs() -> None:
    with pytest.raises(TypeError):
        ui.key_values(cast("Sequence[tuple[str, str]]", [("a", "1"), "b"]))
    with pytest.raises(ValueError):
        ui.key_values(cast("Sequence[tuple[str, str]]", [("a", "1"), ("b",)]))


def test_card_label_and_value_must_not_be_blank() -> None:
    with pytest.raises(ValueError):
        ui.Card(" ", "1")
    with pytest.raises(ValueError):
        ui.Card("A", "  ")


def test_key_values_label_must_not_be_blank_but_value_may_be_empty() -> None:
    with pytest.raises(ValueError):
        ui.key_values([(" ", "1")])
    assert "<dd></dd>" in str(ui.key_values([("Name", "")]).__html__())
