"""Validation and rendering of the form components (COMPONENTS.md §form, §formInto)."""

from __future__ import annotations

from typing import cast

import pytest
from markupsafe import Markup

from redberry_webkit.components import ui
from redberry_webkit.components.forms import render_field


def test_password_never_appears_in_the_output() -> None:
    rendered = str(render_field(ui.FormField(name="pw", label="Password", kind="password", value="secret")))
    assert "secret" not in rendered
    assert "value=" not in rendered
    assert 'type="password"' in rendered
    html = str(ui.form("/ui/a", [ui.FormField.password("pw", "Password")], "Go").__html__())
    assert "secret" not in html


def test_textarea_value_starting_with_a_newline_keeps_it() -> None:
    rendered = str(render_field(ui.FormField.textarea("note", "Note", value="\nriga1\nriga2")))
    assert 'rows="4">\n\nriga1\nriga2</textarea>' in rendered


def test_empty_textarea_renders_a_single_newline() -> None:
    rendered = str(render_field(ui.FormField.textarea("note", "Note")))
    assert 'rows="4">\n</textarea>' in rendered


def test_a_file_field_makes_the_form_multipart() -> None:
    html = str(ui.form("/ui/a", [ui.FormField.file("f", "F")], "Go").__html__())
    assert 'enctype="multipart/form-data"' in html
    plain = str(ui.form("/ui/a", [ui.FormField.text("t", "T")], "Go").__html__())
    assert "enctype" not in plain


def test_a_dependent_field_gets_the_show_when_attributes() -> None:
    rendered = str(render_field(ui.FormField.text("b", "B", show_when=("a", "1"))))
    assert 'data-wk-show-when-field="a"' in rendered
    assert 'data-wk-show-when-value="1"' in rendered


def test_a_field_error_follows_the_help_line() -> None:
    rendered = str(render_field(ui.FormField.text("t", "T", help="help me"), "bad <value>"))
    assert "wk-has-error" in rendered
    assert rendered.index("wk-help") < rendered.index("wk-field-error")


def test_a_field_refuses_a_bad_name() -> None:
    for name in ["", "a b", "a<b", 'a"b', "é", "a/b"]:
        with pytest.raises(ValueError):
            ui.FormField.text(name, "Label")


def test_a_date_field_refuses_a_bad_value() -> None:
    for value in ["2026-13-01", "31/01/2026", "2026-1-5", "x", "20260131"]:
        with pytest.raises(ValueError):
            ui.FormField.date("d", "Date", value=value)
    ui.FormField.date("d", "Date", value="2026-01-31")


def test_a_file_field_refuses_a_bad_accept() -> None:
    for accept in ["a b", 'a"b', ".xls;x", "a<b"]:
        with pytest.raises(ValueError):
            ui.FormField.file("f", "File", accept=accept)


def test_only_a_file_field_takes_accept() -> None:
    with pytest.raises(ValueError):
        ui.FormField(name="t", label="T", kind="text", accept=".pdf")


def test_a_field_cannot_depend_on_itself() -> None:
    with pytest.raises(ValueError):
        ui.FormField.text("q", "Q", show_when=("q", "1"))


def test_show_when_refuses_a_bad_field_name() -> None:
    with pytest.raises(ValueError):
        ui.FormField.text("q", "Q", show_when=("a b", "1"))


def test_hidden_refuses_label_help_and_required() -> None:
    with pytest.raises(ValueError):
        ui.FormField(name="h", label="H", kind="hidden")
    with pytest.raises(ValueError):
        ui.FormField(name="h", label="", kind="hidden", help="help")
    with pytest.raises(ValueError):
        ui.FormField(name="h", label="", kind="hidden", required=True)


def test_hidden_cannot_have_show_when() -> None:
    with pytest.raises(ValueError):
        ui.FormField(name="h", label="", kind="hidden", value="1", show_when=("a", "1"))


def test_a_checkbox_refuses_a_help_line() -> None:
    with pytest.raises(ValueError):
        ui.FormField(name="c", label="C", kind="checkbox", help="help")


def test_a_select_needs_at_least_one_option() -> None:
    with pytest.raises(ValueError):
        ui.FormField.select("s", "S", [])


def test_only_a_select_field_takes_options() -> None:
    with pytest.raises(ValueError):
        ui.FormField(name="t", label="T", kind="text", options=(("a", "A"),))


def test_form_refuses_duplicate_field_names() -> None:
    with pytest.raises(ValueError):
        ui.form("/ui/a", [ui.FormField.text("q", "Q"), ui.FormField.text("q", "Q2")], "Go")
    with pytest.raises(ValueError):
        ui.form_into("out", "busy", "/ui/a", [ui.FormField.text("q", "Q"), ui.FormField.text("q", "Q2")], "Go")


def test_form_refuses_an_error_for_an_unknown_field() -> None:
    with pytest.raises(ValueError):
        ui.form("/ui/a", [ui.FormField.text("q", "Q")], "Go", ui.FormErrors(fields={"nope": "bad"}))


def test_form_refuses_an_error_for_a_hidden_field() -> None:
    with pytest.raises(ValueError):
        ui.form("/ui/a", [ui.FormField.hidden("h", "1")], "Go", ui.FormErrors(fields={"h": "bad"}))


def test_form_refuses_an_item_that_is_not_a_field() -> None:
    with pytest.raises(TypeError):
        ui.form("/ui/a", cast("list[ui.FormField]", ["q"]), "Go")
    with pytest.raises(TypeError):
        ui.form_into("out", "busy", "/ui/a", cast("list[ui.FormField]", ["q"]), "Go")


def test_a_field_value_refuses_none_a_number_and_markup() -> None:
    with pytest.raises((TypeError, ValueError)):
        ui.FormField.text("t", "T", value=Markup("<b>x</b>"))
    with pytest.raises((TypeError, ValueError)):
        ui.FormField.text("t", "T", value=cast("str", None))
    with pytest.raises((TypeError, ValueError)):
        ui.FormField.text("t", "T", value=cast("str", 3))


def test_an_option_label_refuses_markup() -> None:
    with pytest.raises(TypeError):
        ui.FormField.select("s", "S", cast("list[tuple[str, str]]", [("a", Markup("A"))]))


def test_form_errors_messages_refuse_markup() -> None:
    with pytest.raises(TypeError):
        ui.FormErrors(fields={"n": Markup("bad")})
    with pytest.raises(TypeError):
        ui.FormErrors(general=Markup("bad"))


def test_a_date_field_refuses_a_week_date() -> None:
    with pytest.raises(ValueError):
        ui.FormField.date("d", "Date", value="2026-W05-1")
