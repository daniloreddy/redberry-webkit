"""AppInfo/ConfigKey validation, and the keys and fields the framework derives from an app's declarations."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from markupsafe import Markup

from redberry_webkit.framework import AppInfo, ConfigKey, config_fields, defaults, resolve_keys, secret_keys
from redberry_webkit.web import FieldType

ROOT = Path("/srv/app")


def test_app_info_accepts_a_minimal_declaration() -> None:
    info = AppInfo("My App", "my_app", ROOT)
    assert info.footer_right == ""
    assert info.lang == "it"
    assert info.token_ttl == timedelta(days=7)
    assert info.token_ttl.total_seconds() == 604800


@pytest.mark.parametrize("ttl", [timedelta(0), timedelta(seconds=-1), timedelta(minutes=-5)])
def test_app_info_refuses_a_token_ttl_under_one_second(ttl: timedelta) -> None:
    with pytest.raises(ValueError, match="token_ttl must be at least one second"):
        AppInfo("My App", "my_app", ROOT, token_ttl=ttl)


def test_app_info_accepts_a_token_ttl_of_one_second() -> None:
    info = AppInfo("My App", "my_app", ROOT, token_ttl=timedelta(seconds=1))
    assert info.token_ttl == timedelta(seconds=1)


@pytest.mark.parametrize("name", ["", "   ", "\t\n"])
def test_app_info_refuses_a_blank_name(name: str) -> None:
    with pytest.raises(ValueError, match="name must not be blank"):
        AppInfo(name, "my_app", ROOT)


def test_app_info_refuses_markup_name_and_footer_right() -> None:
    with pytest.raises(TypeError, match="plain string"):
        AppInfo(Markup("My App"), "my_app", ROOT)
    with pytest.raises(TypeError, match="plain string"):
        AppInfo("My App", "my_app", ROOT, footer_right=Markup("<b>x</b>"))


@pytest.mark.parametrize("slug", ["", "MyApp", "1app", "my-app", "my app", "my.app", "_app"])
def test_app_info_refuses_a_bad_slug(slug: str) -> None:
    with pytest.raises(ValueError, match=r"slug must match \[a-z\]\[a-z0-9_\]\*"):
        AppInfo("My App", slug, ROOT)


@pytest.mark.parametrize("key", ["", "lower", "1APP", "MY-KEY", "MY KEY", "_KEY"])
def test_config_key_refuses_a_bad_name(key: str) -> None:
    with pytest.raises(ValueError, match=r"key must match \[A-Z\]\[A-Z0-9_\]\*"):
        ConfigKey.text(key, "Label")


def test_number_default_must_be_an_integer_or_empty() -> None:
    with pytest.raises(ValueError, match="integer or empty"):
        ConfigKey.number("K", "L", default="abc")
    with pytest.raises(ValueError, match="integer or empty"):
        ConfigKey.number("K", "L", default="1.5")


def test_number_default_accepts_an_int_and_is_stored_as_a_string() -> None:
    assert ConfigKey.number("K", "L", default=30).default == "30"
    assert ConfigKey.number("K", "L", default="30").default == "30"
    assert ConfigKey.number("K", "L").default == ""


def test_bool_default_is_stored_as_true_or_false() -> None:
    assert ConfigKey.bool("K", "L", default=True).default == "true"
    assert ConfigKey.bool("K", "L", default=False).default == "false"
    assert ConfigKey.bool("K", "L").default == "false"


def test_select_default_must_be_one_of_the_options() -> None:
    with pytest.raises(ValueError, match="one of the options"):
        ConfigKey.select("K", "L", ("a", "b"), default="c")
    assert ConfigKey.select("K", "L", ("a", "b"), default="b").default == "b"


def test_select_needs_options() -> None:
    with pytest.raises(ValueError, match="at least one option"):
        ConfigKey.select("K", "L", (), default="")


def test_resolve_keys_refuses_duplicates() -> None:
    keys = [ConfigKey.text("MY_KEY", "L"), ConfigKey.text("MY_KEY", "L2")]
    with pytest.raises(ValueError, match="duplicate config key: MY_KEY"):
        resolve_keys(keys)


@pytest.mark.parametrize(
    "key",
    ["HOST", "PORT", "DEV", "TZ", "ENV_FILE", "TRUSTED_PROXIES", "AUTH_SECURE_COOKIE", "DATA_DIR"],
)
def test_resolve_keys_refuses_boot_keys_even_without_api_or_mcp(key: str) -> None:
    with pytest.raises(ValueError, match=key):
        resolve_keys([ConfigKey.text(key, "L")])


@pytest.mark.parametrize(
    "key",
    ["METRICS_RETENTION_DAYS", "API_TOKENS", "RATE_LIMIT", "MCP_AUTH_TOKENS", "MCP_RATE_LIMIT", "MCP_MAX_CONCURRENT"],
)
def test_resolve_keys_refuses_framework_keys_even_without_api_or_mcp(key: str) -> None:
    with pytest.raises(ValueError, match=key):
        resolve_keys([ConfigKey.text(key, "L")])


def test_resolve_keys_appends_the_common_keys() -> None:
    keys = resolve_keys([ConfigKey.text("MY_KEY", "L")])
    assert [k.key for k in keys] == ["MY_KEY", "LOG_LEVEL", "METRICS_RETENTION_DAYS", "UI_RATE_LIMIT"]
    by_key = {k.key: k for k in keys}
    assert by_key["LOG_LEVEL"].default == "INFO"
    assert by_key["LOG_LEVEL"].label == "Livello di log"
    assert by_key["UI_RATE_LIMIT"].default == "60/minute"
    assert by_key["UI_RATE_LIMIT"].label == "Rate limit UI"
    assert by_key["UI_RATE_LIMIT"].help == "Per IP sulle azioni (POST) di /ui/* (es. 60/minute)"
    retention = by_key["METRICS_RETENTION_DAYS"]
    assert retention.type is FieldType.NUMBER
    assert retention.default == "30"
    assert retention.label == "Conservazione metriche (giorni)"
    assert retention.help == "Minimo 1 giorno. Le richieste più vecchie vengono cancellate (controllo ogni 6 ore)"


@pytest.mark.parametrize("key", ["LOG_LEVEL", "UI_RATE_LIMIT"])
def test_resolve_keys_refuses_the_common_keys_declared_by_the_app(key: str) -> None:
    with pytest.raises(ValueError, match=key):
        resolve_keys([ConfigKey.text(key, "L")])


def test_resolve_keys_without_api_has_no_api_keys() -> None:
    keys = resolve_keys([])
    assert [k.key for k in keys] == ["LOG_LEVEL", "METRICS_RETENTION_DAYS", "UI_RATE_LIMIT"]


def test_resolve_keys_adds_the_api_keys_with_the_given_rate_limit() -> None:
    keys = resolve_keys([], api_rate_limit="60/minute", api_scope="/v1/*")
    assert [k.key for k in keys] == ["LOG_LEVEL", "METRICS_RETENTION_DAYS", "UI_RATE_LIMIT", "API_TOKENS", "RATE_LIMIT"]
    tokens, rate = keys[3], keys[4]
    assert tokens.is_secret is True
    assert tokens.default == ""
    assert tokens.label == "API token (Bearer, separati da virgola)"
    assert "/v1/*" in tokens.help
    assert rate.type is FieldType.TEXT
    assert rate.default == "60/minute"
    assert rate.label == "Rate limit API"
    assert rate.help == "Per IP su /v1/* (es. 60/minute)"


def test_derive_defaults_secret_keys_and_fields() -> None:
    keys = [
        ConfigKey.text("MY_KEY", "My key", default="v"),
        ConfigKey.secret("MY_SECRET", "My secret"),
        ConfigKey.hidden("MY_HIDDEN", default="h"),
    ]
    assert defaults(keys) == {"MY_KEY": "v", "MY_SECRET": "", "MY_HIDDEN": "h"}
    assert secret_keys(keys) == {"MY_SECRET"}
    fields = config_fields(keys)
    assert [f.key for f in fields] == ["MY_KEY", "MY_SECRET"]
    assert fields[1].password is True


def test_hidden_key_has_no_field_and_select_carries_its_options() -> None:
    keys = [ConfigKey.select("MODE", "Mode", ("a", "b"), default="a"), ConfigKey.hidden("H", default="1")]
    fields = config_fields(keys)
    assert len(fields) == 1
    assert fields[0].type is FieldType.SELECT
    assert fields[0].options == ("a", "b")
