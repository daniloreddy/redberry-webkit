"""validate_app_css: only `:root` blocks redefining `--*` custom properties, with the webkit-j messages."""

from __future__ import annotations

import pytest

from redberry_webkit.framework import validate_app_css


def test_class_selector_is_refused() -> None:
    with pytest.raises(ValueError, match=r"app\.css line 1: selector '\.card' is not allowed"):
        validate_app_css(".card { --x: 1px; }")


def test_import_at_rule_is_refused() -> None:
    with pytest.raises(ValueError, match=r"app\.css line 1: at-rules"):
        validate_app_css('@import url("other.css");')


def test_media_at_rule_is_refused() -> None:
    with pytest.raises(ValueError, match=r"app\.css line 1: at-rules"):
        validate_app_css("@media (max-width: 100px) { :root { --x: 1px; } }")


def test_property_without_double_dash_is_refused() -> None:
    with pytest.raises(ValueError, match=r"app\.css line 1: only --\* custom properties are allowed"):
        validate_app_css(":root { color: red; }")


def test_nested_block_is_refused() -> None:
    with pytest.raises(ValueError, match=r"app\.css line 1: nested rules are not allowed"):
        validate_app_css(":root { .a { --x: 1px; } }")


def test_missing_closing_brace_is_refused() -> None:
    with pytest.raises(ValueError, match=r"app\.css line 1: unterminated block: missing \}"):
        validate_app_css(":root { --x: 1px;")


def test_unclosed_comment_is_refused() -> None:
    with pytest.raises(ValueError, match=r"app\.css line 1: unterminated comment"):
        validate_app_css(":root { --x: 1px; } /* oops")


def test_line_number_is_exact_after_a_multiline_comment() -> None:
    css = ":root {\n  /* multi\n     line\n     comment */\n  color: red;\n}\n"
    with pytest.raises(ValueError, match=r"app\.css line 5: only --\* custom properties are allowed"):
        validate_app_css(css)


def test_semicolon_inside_quotes_is_allowed() -> None:
    validate_app_css(':root { --font: "a;b"; }')


def test_semicolon_inside_url_is_allowed() -> None:
    validate_app_css(":root { --bg: url(data:image/png;base64,aaa;bbb); }")


def test_valid_file_with_both_blocks_is_accepted() -> None:
    css = """:root {
  --bg: #fff;
  --accent: blue;
}

:root[data-theme="dark"] {
  --bg: #111;
}
"""
    validate_app_css(css)


def test_empty_file_is_accepted() -> None:
    validate_app_css("")
