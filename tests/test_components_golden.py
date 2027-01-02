"""Golden files of the catalogue components (COMPONENTS.md): one case per golden file."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from golden_util import same_html

from redberry_webkit.components import ALLOWED_CLASSES, BannerKind, Component, ui
from redberry_webkit.web import STATIC_DIR

PROBE = 'a < b & "c"'
GOLDEN_DIR = Path(__file__).parent / "ui" / "golden" / "components"

_CSS_COMMENT = re.compile(r"/\*.*?\*/", re.S)
# A selector is what precedes an opening brace: the block values between the braces are never scanned,
# so a length such as `.6rem` is not taken for a class.
_CSS_SELECTOR = re.compile(r"([^{}]+)\{")
_CSS_CLASS = re.compile(r"\.([A-Za-z][A-Za-z0-9_-]*)")

_SEARCH_FIELDS: list[ui.FormField] = [
    ui.FormField.search("q", "Query", value="T"),
    ui.FormField.select("kind", "Kind", [("a", "Alpha"), ("b", "Beta")], value="b"),
    ui.FormField.date("from", "From", value="2026-01-31"),
    ui.FormField.hidden("state", "x&y"),
]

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
    "results": lambda: ui.results("list", ui.text("T")),
    "search-form": lambda: ui.search_form("/ui/items", list(_SEARCH_FIELDS), "Search"),
    "search-form-live": lambda: ui.search_form("/ui/items", list(_SEARCH_FIELDS), "Search", results_id="list"),
    "pager": lambda: ui.pager(ui.Pager(2, 25, 120, [25, 50, 100], "/ui/items?kind=a&q=x y")),
    "pager-single": lambda: ui.pager(ui.Pager(1, 25, 10, [25, 50, 100], "/ui/items?kind=a&q=x y")),
    "pager-empty": lambda: ui.pager(ui.Pager(1, 25, 0, [25, 50, 100], "/ui/items?kind=a&q=x y")),
    "live": lambda: ui.live(
        10,
        "/ui/live-test",
        UTC,
        ui.text("Body"),
        now=datetime(2026, 1, 2, 10, 20, 30, tzinfo=UTC),
    ),
    "custom": lambda: ui.custom("demo-rows", {"endpoint": "/ui/rows", "title": 'Say "hi" <b>'}),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_component_matches_golden(name: str) -> None:
    golden = (GOLDEN_DIR / f"{name}.html").read_text(encoding="utf-8")
    same_html(str(CASES[name]().__html__()), golden)


def test_every_golden_file_has_a_case() -> None:
    """The set of CASES keys equals the set of the golden file stems."""
    stems = {path.stem for path in GOLDEN_DIR.glob("*.html")}
    assert stems == set(CASES)


def test_every_golden_class_is_allowed() -> None:
    """Every class in the component and chrome goldens is in ALLOWED_CLASSES (custom `x-` classes excluded)."""
    used: set[str] = set()
    for path in sorted(GOLDEN_DIR.glob("*.html")) + sorted(GOLDEN_DIR.parent.glob("*.html")):
        for match in re.finditer(r'class="([^"]*)"', path.read_text(encoding="utf-8")):
            used.update(name for name in match.group(1).split() if not name.startswith("x-"))
    missing = used - set(ALLOWED_CLASSES)
    assert not missing, f"classes missing from ALLOWED_CLASSES: {sorted(missing)}"


def test_every_app_css_class_is_allowed() -> None:
    """Every class selector of the shared stylesheet is in ALLOWED_CLASSES."""
    css = _CSS_COMMENT.sub("", (STATIC_DIR / "app.css").read_text(encoding="utf-8"))
    used: set[str] = set()
    for match in _CSS_SELECTOR.finditer(css):
        selector = match.group(1).strip()
        if not selector.startswith("@"):
            used.update(_CSS_CLASS.findall(selector))
    missing = used - set(ALLOWED_CLASSES)
    assert not missing, f"classes missing from ALLOWED_CLASSES: {sorted(missing)}"
