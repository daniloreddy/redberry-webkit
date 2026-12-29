"""Golden files of the catalogue components (COMPONENTS.md §Structure, §Charts, §Data, §Actions, §Forms)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from golden_util import same_html

from redberry_webkit.components import BannerKind, Component, ui

PROBE = 'a < b & "c"'
GOLDEN_DIR = Path(__file__).parent / "ui" / "golden" / "components"

CASES: dict[str, Callable[[], Component]] = {
    "section": lambda: ui.section("Orders & <stock>", ui.text(PROBE), ui.muted("Updated")),
    "section-untitled": lambda: ui.section(None, ui.text("Plain")),
    "title": lambda: ui.title(PROBE),
    "panel": lambda: ui.panel("Escalation <7>", ui.text(PROBE)),
    "panel-untitled": lambda: ui.panel(None, ui.muted("Updated")),
    "grid": lambda: ui.grid(ui.panel("A", ui.text("x")), ui.panel("B", ui.text("x"))),
    "subsection": lambda: ui.subsection("Account <1>", ui.text(PROBE), ui.muted("Updated")),
    "details": lambda: ui.details(
        "More <info>",
        ui.text(PROBE),
        ui.chart({"series": [{"type": "line", "data": [1, 2]}]}),
    ),
    "text": lambda: ui.text(PROBE),
    "muted": lambda: ui.muted(PROBE),
    "list": lambda: ui.bullet_list([PROBE, "Second"]),
    "banner-ok": lambda: ui.banner(BannerKind.OK, PROBE),
    "banner-err": lambda: ui.banner(BannerKind.ERR, PROBE),
    "banner-warn": lambda: ui.banner(BannerKind.WARN, PROBE),
    "banner-info": lambda: ui.banner(BannerKind.INFO, PROBE),
    "empty": lambda: ui.empty("No <data>"),
    "pre": lambda: ui.pre('line1 <x>\n\nline3 & "q"'),
    "pre-empty": lambda: ui.pre(""),
    "link-internal": lambda: ui.link('Open "x"', "/ui/items?id=1&a=b"),
    "link-external": lambda: ui.link("Docs", "https://example.com/a"),
    "cards": lambda: ui.cards(
        ui.Card("Orders", "42"),
        ui.Card("Errors <24h>", '"7" & more', ui.Tone.NEGATIVE),
    ),
    "cards-tones": lambda: ui.cards(
        ui.Card("Primary", "1", ui.Tone.PRIMARY),
        ui.Card("Positive", "1", ui.Tone.POSITIVE),
        ui.Card("Negative", "1", ui.Tone.NEGATIVE),
        ui.Card("Info", "1", ui.Tone.INFO),
        ui.Card("Warning", "1", ui.Tone.WARNING),
    ),
    "table": lambda: ui.table(
        [
            ui.Column.left("Name & id"),
            ui.Column.right_aligned("Qty"),
            ui.Column.left("Note"),
            ui.Column.left("Link"),
            ui.Column.left("State"),
        ],
        [
            [
                ui.Cell.text("Alpha <1>"),
                ui.Cell.number("1.234"),
                ui.Cell.muted("n/a"),
                ui.Cell.link("Open", "/ui/a/1"),
                ui.Cell.status(ui.StatusKind.OK, "OK"),
            ],
            [
                ui.Cell.text("Beta"),
                ui.Cell.number("5"),
                ui.Cell.muted("-"),
                ui.Cell.link("Docs", "https://example.com"),
                ui.Cell.status(ui.StatusKind.ERR, "Failed", "boom <1>"),
            ],
        ],
    ),
    "table-empty": lambda: ui.table(
        [ui.Column.left("Name"), ui.Column.right_aligned("Qty")],
        [],
    ),
    "table-sortable": lambda: ui.table(
        [
            ui.Column.left("Name", "name"),
            ui.Column.right_aligned("Qty", "qty"),
            ui.Column.left("Note"),
        ],
        [[ui.Cell.text("Alpha"), ui.Cell.number("1"), ui.Cell.muted("-")]],
        ui.Sort("qty", False),
        "/ui/items?q=a",
    ),
    "table-progress": lambda: ui.table(
        [ui.Column.left("Folder"), ui.Column.right_aligned("Usage")],
        [
            [ui.Cell.text("INBOX"), ui.Cell.progress(45, "45 %")],
            [ui.Cell.text("Sent <1>"), ui.Cell.progress(0, "0 %")],
        ],
    ),
    "status-ok": lambda: ui.status(ui.StatusKind.OK, PROBE),
    "status-warn": lambda: ui.status(ui.StatusKind.WARN, "Slow"),
    "status-info": lambda: ui.status(ui.StatusKind.INFO, "Streaming"),
    "status-err": lambda: ui.status(ui.StatusKind.ERR, "Failed"),
    "status-err-detail": lambda: ui.status(ui.StatusKind.ERR, "Failed", 'boom <1> & "x"'),
    "keyvalues": lambda: ui.key_values([("Name", "Alpha <1>"), ("Count", "1.234"), ("Quote", '"q" & r')]),
    "button-primary": lambda: ui.button('New "item"', "/ui/new"),
    "button-secondary": lambda: ui.button("Back", "/ui/new", ui.ButtonVariant.SECONDARY),
    "button-danger": lambda: ui.button("Remove", "/ui/new", ui.ButtonVariant.DANGER),
    "button-small": lambda: ui.button("Open", "/ui/a", ui.ButtonVariant.SECONDARY, small=True),
    "post-button": lambda: ui.post_button("Refresh <all>", "/ui/items/1/refresh"),
    "post-button-confirm": lambda: ui.post_button(
        "Delete", "/ui/items/1/delete", ui.ButtonVariant.DANGER, 'Really "delete"?'
    ),
    "post-button-hidden": lambda: ui.post_button(
        "Move", "/ui/rules/move", ui.ButtonVariant.PRIMARY, None, {"id": "7", "direction": "up"}
    ),
    "post-button-small": lambda: ui.post_button(
        "Delete", "/ui/a/1/delete", ui.ButtonVariant.DANGER, "Sure?", {"id": "7"}, small=True
    ),
    "segments": lambda: ui.segments(
        "Period <days>",
        [
            ui.Segment("7g", "/ui/p?days=7"),
            ui.Segment("30g", "/ui/p?days=30&x=1", active=True),
            ui.Segment("90g", "/ui/p?days=90"),
        ],
    ),
    "action-button": lambda: ui.action_button(
        "Send test", "/ui/notify-test", "out", ui.ButtonVariant.SECONDARY, 'Send "now"?'
    ),
    "action-button-plain": lambda: ui.action_button("Send test", "/ui/notify-test", "out", ui.ButtonVariant.PRIMARY),
    "toolbar": lambda: ui.toolbar(
        ui.button("New", "/ui/new"),
        ui.post_button("Refresh", "/ui/refresh", ui.ButtonVariant.SECONDARY),
        ui.link("Help", "/ui/help"),
    ),
    "table-actions": lambda: ui.table(
        [ui.Column.left("Name"), ui.Column.left("Actions")],
        [
            [
                ui.Cell.text("Alpha"),
                ui.Cell.actions(
                    ui.button("Edit <1>", "/ui/a/1", ui.ButtonVariant.SECONDARY),
                    ui.post_button(
                        "Delete",
                        "/ui/a/1/delete",
                        ui.ButtonVariant.DANGER,
                        'Really "delete"?',
                        {"id": "7"},
                    ),
                ),
            ]
        ],
    ),
    "form": lambda: ui.form(
        "/ui/items",
        [
            ui.FormField.text("name", "Name", value='A "b" & c', help="Shown <everywhere>", required=True),
            ui.FormField.number("qty", "Quantity", value="3"),
            ui.FormField.password("pw", "Password"),
            ui.FormField.checkbox("active", "Active", checked=True),
            ui.FormField.select("kind", "Kind", [("a", "Alpha"), ("b", "Beta <2>")], value="b"),
            ui.FormField.textarea("note", "Note", value="line1 <x>"),
        ],
        "Save",
    ),
    "form-errors": lambda: ui.form(
        "/ui/items",
        [
            ui.FormField.text("name", "Name", required=True),
            ui.FormField.number("qty", "Quantity", value="x"),
        ],
        "Save",
        ui.FormErrors(fields={"name": "Required <field>"}, general='Check "the form"'),
    ),
    "form-fields": lambda: ui.form(
        "/ui/upload",
        [
            ui.FormField.date("since", "Since", value="2026-01-31"),
            ui.FormField.search("q", "Search", value="T"),
            ui.FormField.hidden("back", 'a=1&b="2"'),
            ui.FormField.file("doc", "Document", accept=".xls,.csv", required=True),
        ],
        "Send",
    ),
    "form-dependent": lambda: ui.form(
        "/ui/notify",
        [
            ui.FormField.select("channel", "Channel", [("email", "Email"), ("sms", "SMS")], value="sms"),
            ui.FormField.text("address", "Address <to>", show_when=("channel", "email")),
        ],
        "Save",
    ),
    "form-into": lambda: ui.form_into(
        "out",
        "Working…",
        "/ui/convert",
        [
            ui.FormField.file("doc", "Document", accept=".pdf", required=True),
            ui.FormField.select("lang", "Language", [("it", "Italiano"), ("en", "English")]),
        ],
        "Convert",
    ),
    "chart": lambda: ui.chart({"title": {"text": 'A "b" <c>'}, "series": [{"type": "bar", "data": [1, 2]}]}),
    "chart-height": lambda: ui.chart({"series": [{"type": "line", "data": [3]}]}, 200),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_component_matches_golden(name: str) -> None:
    golden = (GOLDEN_DIR / f"{name}.html").read_text(encoding="utf-8")
    same_html(str(CASES[name]().__html__()), golden)
