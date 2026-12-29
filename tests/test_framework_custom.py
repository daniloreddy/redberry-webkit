"""Custom components: the declaration, the CSS/JS startup checks, `load_custom` and a page that mounts one."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from markupsafe import Markup

from redberry_webkit.framework import (
    AppContext,
    AppInfo,
    CustomComponent,
    PageRequest,
    PageResponse,
    WebkitApp,
    build,
    ui,
)
from redberry_webkit.framework.custom import load_custom, validate_custom_css, validate_custom_js

SAME_ORIGIN = {"Sec-Fetch-Site": "same-origin"}

REASON = "the catalogue does not cover this need"
VALID_CSS = ".x-demo { color: var(--wk-accent); padding: 4px; }"
VALID_JS = "const el = document.querySelector('.x-demo');"


def _static(tmp_path: Path) -> Path:
    """An empty `static/custom` directory to declare component files against."""
    static = tmp_path / "static"
    (static / "custom").mkdir(parents=True, exist_ok=True)
    return static


def _write(static: Path, filename: str, content: str) -> None:
    """Write one component file under `static/custom`."""
    (static / "custom" / filename).write_text(content, encoding="utf-8")


# --- validate_custom_css: one test per rule ------------------------------------------------


def test_css_at_rule_is_refused() -> None:
    with pytest.raises(ValueError, match=r"line 1: at-rules"):
        validate_custom_css("demo", "@media (max-width: 100px) { .x-demo { color: red; } }")


def test_css_import_at_rule_is_refused() -> None:
    with pytest.raises(ValueError, match=r"line 1: at-rules"):
        validate_custom_css("demo", '@import url("other.css");')


def test_css_nested_rule_is_refused() -> None:
    with pytest.raises(ValueError, match="nested rules are not allowed"):
        validate_custom_css("demo", ".x-demo { .x-demo-inner { color: red; } }")


def test_css_url_is_refused() -> None:
    with pytest.raises(ValueError, match="url\\( is not allowed"):
        validate_custom_css("demo", ".x-demo { background: url(a.png); }")


def test_css_important_is_refused() -> None:
    with pytest.raises(ValueError, match="!important is not allowed"):
        validate_custom_css("demo", ".x-demo { color: var(--x) !important; }")


def test_css_position_fixed_is_refused() -> None:
    with pytest.raises(ValueError, match="position: fixed is not allowed"):
        validate_custom_css("demo", ".x-demo { position: fixed; }")


def test_css_id_selector_is_refused() -> None:
    with pytest.raises(ValueError, match="#id selectors are not allowed"):
        validate_custom_css("demo", "#demo { color: red; }")


@pytest.mark.parametrize("selector", [":root", "html", "body"])
def test_css_root_html_body_is_refused(selector: str) -> None:
    with pytest.raises(ValueError, match=":root, html and body are not allowed"):
        validate_custom_css("demo", f"{selector} {{ color: red; }}")


def test_css_bare_star_subject_is_refused() -> None:
    with pytest.raises(ValueError, match="a bare \\* subject is not allowed"):
        validate_custom_css("demo", "* { color: red; }")


def test_css_hex_colour_is_refused() -> None:
    with pytest.raises(ValueError, match=r"literal colour \(#hex\) is not allowed"):
        validate_custom_css("demo", ".x-demo { color: #fff; }")


def test_css_colour_function_is_refused() -> None:
    with pytest.raises(ValueError, match=r"literal colour function rgb\("):
        validate_custom_css("demo", ".x-demo { color: rgb(1, 2, 3); }")


def test_css_colour_mix_function_is_refused() -> None:
    with pytest.raises(ValueError, match=r"literal colour function color-mix\("):
        validate_custom_css("demo", ".x-demo { color: color-mix(in srgb, red, blue); }")


def test_css_first_compound_must_carry_the_own_class() -> None:
    with pytest.raises(ValueError, match="the first compound selector must contain a class x-demo"):
        validate_custom_css("demo", ".other { color: red; }")


def test_css_foreign_class_is_refused() -> None:
    with pytest.raises(ValueError, match="class 'mystery' is not allowed"):
        validate_custom_css("demo", ".x-demo .mystery { color: red; }")


def test_css_named_colour_is_refused() -> None:
    with pytest.raises(ValueError, match="named colour 'red' is not allowed in color"):
        validate_custom_css("demo", ".x-demo { color: red; }")


def test_css_allowed_catalogue_class_is_accepted() -> None:
    validate_custom_css("demo", ".x-demo .wk-text { color: var(--wk-accent); }")


def test_css_valid_rule_is_accepted() -> None:
    validate_custom_css("demo", VALID_CSS)


# --- validate_custom_js: one test per rule -------------------------------------------------


def test_js_innerhtml_is_refused() -> None:
    with pytest.raises(ValueError, match="'innerHTML' is not allowed"):
        validate_custom_js("demo", 'el.innerHTML = "x";')


def test_js_outerhtml_is_refused() -> None:
    with pytest.raises(ValueError, match="'outerHTML' is not allowed"):
        validate_custom_js("demo", 'el.outerHTML = "x";')


def test_js_insertadjacenthtml_is_refused() -> None:
    with pytest.raises(ValueError, match="'insertAdjacentHTML' is not allowed"):
        validate_custom_js("demo", 'el.insertAdjacentHTML("beforeend", "x");')


def test_js_document_write_is_refused() -> None:
    with pytest.raises(ValueError, match="'document.write' is not allowed"):
        validate_custom_js("demo", 'document.write("x");')


def test_js_eval_is_refused() -> None:
    with pytest.raises(ValueError, match="'eval\\(' is not allowed"):
        validate_custom_js("demo", 'eval("x");')


def test_js_new_function_is_refused() -> None:
    with pytest.raises(ValueError, match="'new Function' is not allowed"):
        validate_custom_js("demo", 'const f = new Function("x");')


def test_js_style_is_refused() -> None:
    with pytest.raises(ValueError, match="'.style' is not allowed"):
        validate_custom_js("demo", 'el.style.color = "red";')


def test_js_setattribute_style_is_refused() -> None:
    with pytest.raises(ValueError, match="setAttribute"):
        validate_custom_js("demo", 'el.setAttribute("style", "color:red");')


def test_js_createelement_script_is_refused() -> None:
    with pytest.raises(ValueError, match="createElement"):
        validate_custom_js("demo", 'document.createElement("script");')


def test_js_import_is_refused() -> None:
    with pytest.raises(ValueError, match=r"'import\(' is not allowed"):
        validate_custom_js("demo", 'import("./x.js");')


def test_js_http_is_refused() -> None:
    with pytest.raises(ValueError, match="'http://' is not allowed"):
        validate_custom_js("demo", 'fetch("http://example.com");')


def test_js_https_is_refused() -> None:
    with pytest.raises(ValueError, match="'https://' is not allowed"):
        validate_custom_js("demo", 'fetch("https://example.com");')


def test_js_valid_dom_code_is_accepted() -> None:
    validate_custom_js("demo", 'const el = document.querySelector(".x-demo");\nel.textContent = "hi";')


# --- CustomComponent construction ----------------------------------------------------------


def test_short_reason_is_refused() -> None:
    with pytest.raises(ValueError, match="needs a reason of at least 10 characters"):
        CustomComponent(name="demo", reason="nope", script=True)


def test_bad_name_is_refused() -> None:
    with pytest.raises(ValueError, match=r"must match \[a-z\]\[a-z0-9-\]\{1,30\}"):
        CustomComponent(name="Demo", reason=REASON, script=True)


def test_markup_name_is_a_type_error() -> None:
    with pytest.raises(TypeError, match="plain string"):
        CustomComponent(name=Markup("<b>x</b>"), reason=REASON, script=True)


def test_markup_reason_is_a_type_error() -> None:
    with pytest.raises(TypeError, match="plain string"):
        CustomComponent(name="demo", reason=Markup("<b>x</b>"), script=True)


def test_paths_are_under_ui_static_custom() -> None:
    comp = CustomComponent(name="demo-rows", reason=REASON, script=True, style=True)
    assert comp.script_path == "/ui/_static/custom/demo-rows.js"
    assert comp.style_path == "/ui/_static/custom/demo-rows.css"


# --- load_custom ---------------------------------------------------------------------------


def test_missing_file_is_refused(tmp_path: Path) -> None:
    static = _static(tmp_path)
    comp = CustomComponent(name="demo", reason=REASON, script=True)
    with pytest.raises(ValueError, match=r"custom component 'demo': missing file static/custom/demo\.js"):
        load_custom([comp], static)


def test_invalid_file_names_the_component_file_and_line(tmp_path: Path) -> None:
    static = _static(tmp_path)
    _write(static, "demo.css", ".x-demo { color: red; }")
    comp = CustomComponent(name="demo", reason=REASON, style=True)
    with pytest.raises(ValueError, match=r"custom component 'demo': static/custom/demo\.css: line 1: named colour"):
        load_custom([comp], static)


def test_duplicate_name_is_refused(tmp_path: Path) -> None:
    static = _static(tmp_path)
    _write(static, "demo.js", VALID_JS)
    comps = [
        CustomComponent(name="demo", reason=REASON, script=True),
        CustomComponent(name="demo", reason="a second reason here", style=True),
    ]
    with pytest.raises(ValueError, match="duplicate custom component name: demo"):
        load_custom(comps, static)


def test_no_flag_is_refused(tmp_path: Path) -> None:
    static = _static(tmp_path)
    comp = CustomComponent(name="demo", reason=REASON)
    with pytest.raises(ValueError, match=r"custom component 'demo': needs script, style or both"):
        load_custom([comp], static)


def test_head_tag_order_is_stylesheet_then_script_per_component(tmp_path: Path) -> None:
    static = _static(tmp_path)
    _write(static, "alpha.css", ".x-alpha { color: var(--wk-accent); }")
    _write(static, "alpha.js", "const a = document.querySelector('.x-alpha');")
    _write(static, "beta.js", "const b = document.querySelector('.x-beta');")
    comps = [
        CustomComponent(name="alpha", reason=REASON, script=True, style=True),
        CustomComponent(name="beta", reason=REASON, script=True),
    ]
    head = load_custom(comps, static)
    assert str(head) == (
        '<link rel="stylesheet" href="/ui/_static/custom/alpha.css">'
        '<script src="/ui/_static/custom/alpha.js" defer></script>'
        '<script src="/ui/_static/custom/beta.js" defer></script>'
    )


def test_load_custom_logs_each_component_and_warns_above_three(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    static = _static(tmp_path)
    comps = []
    for i in range(4):
        name = f"comp{i}"
        _write(static, f"{name}.js", f"const x = document.querySelector('.x-{name}');")
        comps.append(CustomComponent(name=name, reason=REASON, script=True))
    with caplog.at_level(logging.INFO, logger="redberry_webkit.framework.custom"):
        load_custom(comps, static)
    assert "custom component comp0: the catalogue does not cover this need" in caplog.text
    assert "4 custom components declared (more than 3)" in caplog.text


# --- a page that mounts a declared custom component ---------------------------------------


class _CustomApp(WebkitApp):
    """An app declaring one custom component and a page that mounts it."""

    def __init__(self, root: Path, comps: Sequence[CustomComponent]) -> None:
        self._root = root
        self._comps = list(comps)

    def info(self) -> AppInfo:
        return AppInfo("Custom App", "custom_app", self._root)

    def register(self, ctx: AppContext) -> None:
        ctx.page("/", "Home", "home", _render_mount)

    def custom(self) -> Sequence[CustomComponent]:
        return self._comps


async def _render_mount(req: PageRequest) -> PageResponse:
    return req.render(ui.custom("demo-rows", {"endpoint": "/ui/rows"}))


def test_page_mounts_a_declared_custom_component(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "project"
    custom = root / "static" / "custom"
    custom.mkdir(parents=True)
    (custom / "demo-rows.js").write_text("const el = document.querySelector('.x-demo-rows');", encoding="utf-8")
    env_file = tmp_path / "test.env"
    env_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env_file))
    monkeypatch.delenv("DEV", raising=False)
    comps = [CustomComponent(name="demo-rows", reason="the catalogue has no rows widget", script=True)]
    running = build(_CustomApp(root, comps))
    with TestClient(running.asgi, headers=SAME_ORIGIN) as client:
        client.cookies.update(running.session_cookie())
        html = client.get("/ui/").text
    assert '<div class="x-demo-rows" data-x-endpoint="/ui/rows"></div>' in html
    assert '<script src="/ui/_static/custom/demo-rows.js" defer></script>' in html
    assert running.custom_components == tuple(comps)
