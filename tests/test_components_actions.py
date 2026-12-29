"""Validation and refusals of the action components (COMPONENTS.md §Actions)."""

from __future__ import annotations

from typing import cast

import pytest

from redberry_webkit.components import ui


def test_post_button_refuses_an_external_action() -> None:
    with pytest.raises(ValueError):
        ui.post_button("x", "https://example.com/p")
    with pytest.raises(ValueError):
        ui.post_button("x", "//example.com/p")


def test_action_button_refuses_an_external_action() -> None:
    with pytest.raises(ValueError):
        ui.action_button("x", "https://example.com/p", "out")


def test_post_button_refuses_a_bad_hidden_name() -> None:
    with pytest.raises(ValueError):
        ui.post_button("x", "/a", hidden={"bad name": "1"})
    with pytest.raises(ValueError):
        ui.post_button("x", "/a", hidden={"a/b": "1"})


def test_post_button_refuses_a_non_mapping_hidden() -> None:
    with pytest.raises(TypeError):
        ui.post_button("x", "/a", hidden=cast("dict[str, str]", [("a", "1")]))


def test_segments_need_at_least_one_item() -> None:
    with pytest.raises(ValueError):
        ui.segments("P", [])


def test_segments_allow_at_most_one_active() -> None:
    with pytest.raises(ValueError):
        ui.segments("P", [ui.Segment("a", "/a", True), ui.Segment("b", "/b", True)])


def test_toolbar_refuses_non_action_children() -> None:
    with pytest.raises(ValueError):
        ui.toolbar(ui.text("x"))
    with pytest.raises(ValueError):
        ui.toolbar(ui.button("Ok", "/a"), ui.segments("P", [ui.Segment("a", "/a")]))


def test_cell_actions_refuse_segments() -> None:
    with pytest.raises(ValueError):
        ui.Cell.actions(ui.segments("P", [ui.Segment("a", "/a")]))


def test_cell_actions_refuse_text() -> None:
    with pytest.raises(ValueError):
        ui.Cell.actions(ui.text("x"))


def test_cell_actions_need_at_least_one_child() -> None:
    with pytest.raises(ValueError):
        ui.Cell.actions()
    with pytest.raises(ValueError):
        ui.Cell.actions([])


def test_action_button_refuses_a_bad_results_id() -> None:
    with pytest.raises(ValueError):
        ui.action_button("x", "/a", "Bad")
    with pytest.raises(ValueError):
        ui.action_button("x", "/a", "1out")


def test_button_variant_must_be_a_button_variant() -> None:
    with pytest.raises(TypeError):
        ui.button("x", "/a", cast("ui.ButtonVariant", "primary"))
    with pytest.raises(TypeError):
        ui.post_button("x", "/a", cast("ui.ButtonVariant", "primary"))
    with pytest.raises(TypeError):
        ui.action_button("x", "/a", "out", cast("ui.ButtonVariant", "primary"))


def test_segment_fields_are_checked() -> None:
    with pytest.raises(ValueError):
        ui.Segment(" ", "/a")
    with pytest.raises(ValueError):
        ui.Segment("a", "javascript:alert(1)")


def test_button_label_must_not_be_blank() -> None:
    with pytest.raises(ValueError):
        ui.button(" ", "/a")
    with pytest.raises(ValueError):
        ui.post_button(" ", "/a")
    with pytest.raises(ValueError):
        ui.action_button(" ", "/a", "out")


def test_blank_confirm_is_refused() -> None:
    with pytest.raises(ValueError):
        ui.post_button("x", "/a", confirm=" ")
    with pytest.raises(ValueError):
        ui.action_button("x", "/a", "out", confirm=" ")
