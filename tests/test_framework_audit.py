"""The UI audit: every rule of `ui_violations`, its exceptions, and a small app whose pages come out clean."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from redberry_webkit.framework import (
    AppContext,
    AppInfo,
    Card,
    Cell,
    Column,
    CustomComponent,
    PageRequest,
    PageResponse,
    StatusKind,
    WebkitApp,
    build,
    ui,
    ui_violations,
)

SAME_ORIGIN = {"Sec-Fetch-Site": "same-origin"}

REASON = "the catalogue does not cover this need"
VALID_CSS = ".x-demo { color: var(--wk-accent); padding: 4px; }"
VALID_JS = "const el = document.querySelector('.x-demo');"

#: The chrome's theme snippet as `web/templates/_head.html` writes it: the whitespace must not matter.
THEME_SNIPPET = """
<script>
(function () {
  var s = localStorage.getItem('dark_mode');
  var d = s === null ? true : s === 'true';
  document.documentElement.setAttribute('data-theme', d ? 'dark' : 'light');
})();
</script>
"""


# --- the rules -------------------------------------------------------------------------------


def test_clean_page_has_no_violations() -> None:
    html = '<div class="wk-text">Hello</div><script src="/ui/_assets/app.js"></script>' + THEME_SNIPPET
    assert ui_violations(html) == []


def test_unknown_class_is_reported() -> None:
    assert ui_violations('<div class="weird">x</div>') == ["unknown class: weird"]


def test_known_class_is_allowed() -> None:
    assert ui_violations('<div class="wk-text wk-muted">x</div>') == []


def test_custom_component_classes_are_allowed() -> None:
    customs = (CustomComponent("demo", REASON, script=True, style=True),)
    html = '<div class="x-demo x-demo-inner x-demo-badge"></div>'
    assert ui_violations(html, customs) == []
    assert ui_violations('<div class="x-other"></div>', customs) == ["unknown class: x-other"]


def test_unknown_class_is_reported_once() -> None:
    html = '<div class="weird"></div><span class="weird"></span>'
    assert ui_violations(html) == ["unknown class: weird"]


def test_style_tag_is_refused() -> None:
    assert ui_violations("<style>.a { color: red }</style>") == ["<style> tag"]


def test_style_attribute_is_refused() -> None:
    assert ui_violations('<div style="color: red">x</div>') == ["style attribute on <div>"]


def test_inline_event_attribute_is_refused() -> None:
    html = '<button onclick="go()">x</button>'
    assert ui_violations(html) == ["inline event attribute onclick on <button>"]


def test_tag_and_attribute_names_are_case_insensitive() -> None:
    html = '<DIV CLASS="weird" STYLE="x" ONCLICK="y"></DIV>'
    assert ui_violations(html) == [
        "unknown class: weird",
        "style attribute on <div>",
        "inline event attribute onclick on <div>",
    ]


# --- the script exception --------------------------------------------------------------------


@pytest.mark.parametrize(
    "src",
    ["/ui/_assets/app.js", "/ui/_assets/htmx.min.js", "/ui/_assets/echarts.min.js"],
)
def test_library_scripts_are_allowed(src: str) -> None:
    assert ui_violations(f'<script src="{src}"></script>') == []


def test_foreign_script_is_refused() -> None:
    html = '<script src="/ui/_assets/evil.js"></script>'
    assert ui_violations(html) == ["script not from the library"]


def test_custom_script_is_allowed_when_declared() -> None:
    customs = (CustomComponent("demo", REASON, script=True),)
    html = f'<script src="{customs[0].script_path}"></script>'
    assert ui_violations(html, customs) == []


def test_script_of_a_style_only_component_is_refused() -> None:
    customs = (CustomComponent("demo", REASON, style=True),)
    html = f'<script src="{customs[0].script_path}"></script>'
    assert ui_violations(html, customs) == ["script not from the library"]


def test_theme_snippet_is_the_only_inline_script_allowed() -> None:
    assert ui_violations(THEME_SNIPPET) == []
    assert ui_violations("<script>alert(1)</script>") == ["script not from the library"]


def test_all_messages_together_in_order() -> None:
    html = '<style></style><div class="weird" style="x" onclick="y"></div><script src="/evil.js"></script>'
    assert ui_violations(html) == [
        "unknown class: weird",
        "<style> tag",
        "style attribute on <div>",
        "inline event attribute onclick on <div>",
        "script not from the library",
    ]


# --- the whole app ---------------------------------------------------------------------------


class _DemoApp(WebkitApp):
    """A small app with two pages and one custom component, for the full-page audit."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def info(self) -> AppInfo:
        return AppInfo("Demo App", "demo_app", self._root)

    def register(self, ctx: AppContext) -> None:
        ctx.page("/", "Home", "home", _home).get("/live", _live)
        ctx.page("/items", "Items", "list", _items)

    def custom(self) -> Sequence[CustomComponent]:
        return (CustomComponent("demo", REASON, script=True, style=True),)


async def _home(req: PageRequest) -> PageResponse:
    return req.render(
        ui.section("Home", ui.text("Hello"), ui.muted("World")),
        ui.status(StatusKind.OK, "Up"),
        ui.chart({"series": [1]}, 200),
        ui.custom("demo", {"key": "value"}),
        req.live(5, "/live", ui.text("tick")),
    )


async def _live(req: PageRequest) -> PageResponse:
    return req.fragment(ui.text("tick"))


async def _items(req: PageRequest) -> PageResponse:
    return req.render(
        ui.cards(Card(label="Items", value="3")),
        ui.table([Column.left("Name")], [[Cell.text("a")]]),
    )


def test_every_page_of_a_small_app_is_clean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "project"
    custom_dir = root / "static" / "custom"
    custom_dir.mkdir(parents=True)
    (custom_dir / "demo.js").write_text(VALID_JS, encoding="utf-8")
    (custom_dir / "demo.css").write_text(VALID_CSS, encoding="utf-8")
    env_file = tmp_path / "test.env"
    env_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env_file))
    monkeypatch.delenv("DEV", raising=False)
    running = build(_DemoApp(root))
    with TestClient(running.asgi, headers=SAME_ORIGIN) as client:
        client.cookies.update(running.session_cookie())
        for href in running.page_hrefs():
            response = client.get(href)
            assert response.status_code == 200, href
            assert ui_violations(response.text, running.custom_components) == [], href
