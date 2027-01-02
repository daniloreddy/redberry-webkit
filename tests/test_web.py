from __future__ import annotations

import hashlib

import pytest
from markupsafe import Markup

from redberry_webkit.web import (
    ASSET_CACHE_CONTROL,
    STATIC_DIR,
    ConfigField,
    FieldType,
    NavItem,
    WebLayout,
    api_tokens_field,
    detect_image_content_type,
    icon,
    login_error_message,
    parse_config_clears,
    parse_config_form,
    status_badge,
)


def test_api_tokens_field_is_a_password_naming_the_scope() -> None:
    field = api_tokens_field("/scrape*")
    assert field.key == "API_TOKENS"
    assert field.password
    assert "(/scrape*)" in field.help
    assert "API chiuse" in field.help


def _layout() -> WebLayout:
    return WebLayout(
        "My App",
        [NavItem("Home", "/ui/", icon("home")), NavItem("Log", "/ui/log", icon("list"))],
        extra_head='<link rel="stylesheet" href="/static/app.css">',
        footer_right="v1",
    )


def test_static_dir_ships_app_css() -> None:
    assert (STATIC_DIR / "app.css").is_file()


def test_vendored_assets_match_their_declared_hash() -> None:
    text = (STATIC_DIR / "THIRD-PARTY.md").read_text(encoding="utf-8")
    for name in ("htmx.min.js", "echarts.min.js"):
        digest = hashlib.sha256((STATIC_DIR / name).read_bytes()).hexdigest()
        assert digest in text


def test_render_page_marks_current_nav_and_uses_post_logout() -> None:
    html = _layout().render_page("Dashboard", "home", Markup("<p>hi</p>"))

    assert '<span class="nav-link active" title="Home" aria-label="Home">' in html
    assert '<a class="nav-link" href="/ui/log" title="Log" aria-label="Log">' in html
    assert '<form method="post" action="/auth/logout"' in html
    assert "<p>hi</p>" in html
    assert '<link rel="stylesheet" href="/static/app.css">' in html
    assert '<span class="footer-right">v1</span>' in html
    assert "<title>Dashboard — My App</title>" in html


def test_plain_str_content_is_escaped() -> None:
    html = _layout().render_page("T", "", "<script>alert(1)</script>")

    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_app_name_and_title_are_escaped() -> None:
    html = WebLayout("<b>x</b>").render_page('"q"', "", Markup(""))

    assert "<b>x</b>" not in html
    assert "&lt;b&gt;x&lt;/b&gt;" in html


def test_logo_and_favicon_flags() -> None:
    html = WebLayout("A", logo=b"<svg/>", favicon=b"<svg/>").render_page("T", "", Markup(""))

    assert 'src="/ui/_assets/logo"' in html
    assert 'href="/ui/_assets/favicon"' in html
    assert 'src="/ui/_assets/logo"' not in WebLayout("A").render_page("T", "", Markup(""))


def test_render_login_shows_error_and_has_no_topbar() -> None:
    html = _layout().render_login("invalid")

    assert "Password errata." in html
    assert 'action="/auth/login"' in html
    assert "topbar" not in html
    assert "Password errata." not in _layout().render_login()


def test_login_error_message_unknown_is_empty() -> None:
    assert login_error_message("nope") == ""
    assert login_error_message("blocked").startswith("Troppi tentativi falliti")


def test_render_config_fields() -> None:
    fields = [
        ConfigField("TZ", "Timezone", help="IANA name"),
        ConfigField("PORT", "Port", type=FieldType.NUMBER),
        ConfigField("DEBUG", "Debug", type=FieldType.BOOL),
        ConfigField("TOKEN", "Token", password=True),
    ]
    html = _layout().render_config(
        fields, {"TZ": "Europe/Rome", "PORT": "8000", "DEBUG": "true", "TOKEN": "***"}, banner="Saved"
    )

    assert 'name="TZ"' in html and 'value="Europe/Rome"' in html
    assert 'type="number"' in html
    assert 'name="DEBUG"' in html and " checked>" in html
    assert 'type="password"' in html and "***" not in html
    assert "IANA name" in html
    assert 'class="wk-banner ok"' in html


def test_render_config_escapes_values() -> None:
    html = _layout().render_config([ConfigField("K", "L")], {"K": '"><script>x</script>'})

    assert "<script>x</script>" not in html


def test_parse_config_form_types() -> None:
    fields = [
        ConfigField("A", "A"),
        ConfigField("N", "N", type=FieldType.NUMBER),
        ConfigField("B", "B", type=FieldType.BOOL),
        ConfigField("P", "P", password=True),
        ConfigField("EMPTY", "E"),
    ]

    updates, error = parse_config_form(fields, {"A": " x ", "N": "5", "B": "on", "P": ""})

    assert error == ""
    assert updates == {"A": "x", "N": "5", "B": "true"}


_LEVEL = ConfigField("LEVEL", "Livello", type=FieldType.SELECT, options=("DEBUG", "INFO", "WARNING"))


def test_render_config_select_marks_current_option() -> None:
    html = _layout().render_config([_LEVEL], {"LEVEL": "INFO"})

    assert '<select name="LEVEL">' in html
    assert '<option value="INFO" selected>INFO</option>' in html
    assert '<option value="DEBUG">DEBUG</option>' in html
    assert "non in elenco" not in html


@pytest.mark.parametrize(("stored", "placeholder"), [("WARN", "WARN (non in elenco)"), ("", "(non impostato)")])
def test_render_config_select_keeps_unlisted_value_with_placeholder(stored: str, placeholder: str) -> None:
    # Without the placeholder the browser would preselect DEBUG and any save would silently overwrite the value.
    html = _layout().render_config([_LEVEL], {"LEVEL": stored} if stored else {})

    assert f'<option value="" selected>{placeholder}</option>' in html
    assert html.count(" selected>") == 1


def test_render_config_select_escapes_unlisted_value() -> None:
    html = _layout().render_config([_LEVEL], {"LEVEL": "<b>x</b>"})

    assert "<b>x</b>" not in html


def test_parse_config_form_select() -> None:
    assert parse_config_form([_LEVEL], {"LEVEL": "WARNING"}) == ({"LEVEL": "WARNING"}, "")
    assert parse_config_form([_LEVEL], {"LEVEL": ""}) == ({}, "")
    assert parse_config_form([_LEVEL], {"LEVEL": "TRACE"}) == ({}, "Valore non valido per Livello")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"type": FieldType.SELECT},
        {"type": FieldType.SELECT, "options": ("A", " ")},
        {"type": FieldType.SELECT, "options": ("A",), "password": True},
        {"options": ("A",)},
    ],
)
def test_config_field_rejects_invalid_select_definition(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        ConfigField("K", "K", **kwargs)  # type: ignore[arg-type]


_MSG = ConfigField("MSG", "Messaggio", type=FieldType.TEXTAREA)


def test_render_config_textarea_keeps_lines_and_escapes() -> None:
    html = _layout().render_config([_MSG], {"MSG": "Ciao {{name}}\n<b>riga 2</b>"})

    assert '<textarea name="MSG" rows="6">Ciao {{name}}\n&lt;b&gt;riga 2&lt;/b&gt;</textarea>' in html


def test_parse_config_form_textarea_normalizes_line_endings() -> None:
    assert parse_config_form([_MSG], {"MSG": "  a\r\nb\rc\n  "}) == ({"MSG": "a\nb\nc"}, "")
    assert parse_config_form([_MSG], {"MSG": " \r\n "}) == ({}, "")


def test_parse_config_form_text_keeps_carriage_returns_untouched() -> None:
    # Only textareas are normalized: a single-line field never receives line breaks from a browser.
    assert parse_config_form([ConfigField("T", "T")], {"T": "a\r\nb"}) == ({"T": "a\r\nb"}, "")


def test_config_field_rejects_textarea_password() -> None:
    with pytest.raises(ValueError):
        ConfigField("K", "K", type=FieldType.TEXTAREA, password=True)


def test_parse_config_form_unchecked_bool_is_false() -> None:
    updates, error = parse_config_form([ConfigField("B", "B", type=FieldType.BOOL)], {})

    assert error == ""
    assert updates == {"B": "false"}


def test_parse_config_form_non_numeric_rejected() -> None:
    updates, error = parse_config_form([ConfigField("N", "Porta", type=FieldType.NUMBER)], {"N": "abc"})

    assert updates == {}
    assert error == "Valore non numerico per Porta"


def test_status_badge_ok_and_error() -> None:
    assert status_badge("ok") == '<span class="wk-status ok">ok</span>'
    badge = status_badge("error", 'bad "x" <b>')

    assert 'class="wk-status err"' in badge
    assert 'data-error="bad &#34;x&#34; &lt;b&gt;"' in badge
    assert "<b>" not in badge
    assert 'class="wk-status warn"' in status_badge("timeout")


def test_icon_unknown_is_empty() -> None:
    assert icon("nope") == ""
    assert icon("home").startswith("<svg")


def test_every_builtin_icon_renders_an_svg() -> None:
    from redberry_webkit.web.icons import _PATHS

    assert "mail" in _PATHS
    for name in _PATHS:
        assert icon(name).startswith("<svg"), name


def test_menu_and_button_labels_are_accessible() -> None:
    html = _layout().render_page("T", "", Markup(""))

    assert 'title="Tema chiaro/scuro" aria-label="Tema chiaro/scuro"' in html
    assert 'title="Esci" aria-label="Esci"' in html


def test_logo_only_in_topbar_not_on_login_page() -> None:
    layout = WebLayout("A", logo=b"<svg/>")

    assert 'class="app-logo"' in layout.render_page("T", "", Markup(""))
    assert "app-logo" not in layout.render_login()


def test_htmx_loaded_by_pages_not_by_login() -> None:
    html = _layout().render_page("T", "", "x")

    assert "/ui/_assets/htmx.min.js" in html
    assert "/ui/_assets/htmx.min.js" not in _layout().render_login()
    assert "echarts" not in html
    assert "echarts" not in _layout().render_login()


def test_detect_image_content_type_shared_format_set() -> None:
    assert detect_image_content_type(bytes.fromhex("89504e470d0a1a0a") + b"x") == "image/png"
    assert detect_image_content_type(bytes.fromhex("ffd8ffe0")) == "image/jpeg"
    assert detect_image_content_type(b"GIF89a...") == "image/gif"
    assert detect_image_content_type(bytes.fromhex("00000100") + b"x") == "image/x-icon"
    assert detect_image_content_type(b"RIFF" + bytes(4) + b"WEBPVP8 ") == "image/webp"
    assert detect_image_content_type(b"<svg></svg>") == "image/svg+xml"
    assert detect_image_content_type(b'<?xml version="1.0"?><svg/>') == "image/svg+xml"
    assert detect_image_content_type("\N{ZERO WIDTH NO-BREAK SPACE}  <svg/>".encode()) == "image/svg+xml"
    assert detect_image_content_type(b"hello") == "application/octet-stream"
    assert detect_image_content_type(b"") == "application/octet-stream"


def test_layout_asset_lookup() -> None:
    layout = WebLayout("A", logo=b"<svg/>")

    assert layout.asset("logo") == (b"<svg/>", "image/svg+xml")
    assert layout.asset("favicon") is None
    assert layout.asset("other") is None
    assert ASSET_CACHE_CONTROL == "public, max-age=86400"


def test_parse_config_clears_only_password_fields_with_ticked_box() -> None:
    fields = [ConfigField("TOKEN", "Token", password=True), ConfigField("NOTE", "Note")]

    assert parse_config_clears(fields, {"TOKEN__clear": "on", "NOTE__clear": "on"}) == ["TOKEN"]
    assert parse_config_clears(fields, {"TOKEN": "x"}) == []


def test_password_field_renders_clear_checkbox() -> None:
    html = _layout().render_config([ConfigField("TOKEN", "Token", password=True)], {"TOKEN": "secret"})

    assert 'name="TOKEN__clear"' in html
    assert 'autocomplete="new-password"' in html
    assert "secret" not in html
