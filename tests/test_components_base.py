"""Sealing, child checks and input validation of the structure components."""

from __future__ import annotations

import pytest
from markupsafe import Markup

from redberry_webkit.components import BannerKind, Component, ui


def test_component_cannot_be_built_outside_the_library() -> None:
    with pytest.raises(TypeError, match="components are built only with the functions of ui"):
        Component(object(), "x", Markup(""))


def test_component_does_not_store_the_seal() -> None:
    component = ui.text("x")
    assert not hasattr(component, "_seal")


def test_bullet_list_refuses_a_bare_string() -> None:
    with pytest.raises(TypeError, match="must be a sequence"):
        ui.bullet_list("abc")


def test_section_rejects_raw_html_children() -> None:
    with pytest.raises(TypeError):
        ui.section("A", "raw")
    with pytest.raises(TypeError):
        ui.section("A", Markup("<b>x</b>"))


def test_blank_title_raises() -> None:
    with pytest.raises(ValueError):
        ui.title("   ")
    with pytest.raises(ValueError):
        ui.section(" ", ui.text("x"))
    with pytest.raises(ValueError):
        ui.panel("", ui.text("x"))


def test_link_refuses_unsafe_hrefs() -> None:
    for href in ("javascript:x", "//evil", "/\\evil", "/ui/a\tb"):
        with pytest.raises(ValueError):
            ui.link("x", href)


def test_grid_requires_a_child() -> None:
    with pytest.raises(ValueError):
        ui.grid()


def test_chart_height_bounds() -> None:
    with pytest.raises(ValueError):
        ui.chart({"series": []}, 100)


def test_chart_rejects_nan() -> None:
    with pytest.raises(ValueError):
        ui.chart({"series": [{"data": [float("nan")]}]})


def test_banner_message_must_not_be_blank() -> None:
    with pytest.raises(ValueError):
        ui.banner(BannerKind.OK, "  ")


def test_empty_text_must_not_be_blank() -> None:
    with pytest.raises(ValueError):
        ui.empty(" ")


def test_pre_accepts_an_empty_string() -> None:
    assert str(ui.pre("").__html__()) == '<pre class="wk-pre">\n</pre>'
