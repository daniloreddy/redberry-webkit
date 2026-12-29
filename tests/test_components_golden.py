"""Golden files of the structure components and chart (COMPONENTS.md §Structure, §Charts)."""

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
    "chart": lambda: ui.chart({"title": {"text": 'A "b" <c>'}, "series": [{"type": "bar", "data": [1, 2]}]}),
    "chart-height": lambda: ui.chart({"series": [{"type": "line", "data": [3]}]}, 200),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_component_matches_golden(name: str) -> None:
    golden = (GOLDEN_DIR / f"{name}.html").read_text(encoding="utf-8")
    same_html(str(CASES[name]().__html__()), golden)
