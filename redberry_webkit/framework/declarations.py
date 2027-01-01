"""What an app declares about itself and its config keys, and what the framework derives from them."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from redberry_webkit.components.base import check_present, check_text
from redberry_webkit.framework.mcp_info import require_mcp
from redberry_webkit.framework.notify_info import require_notify
from redberry_webkit.web import ConfigField, FieldType, api_tokens_field, metrics_retention_field

_SLUG_RE = re.compile(r"[a-z][a-z0-9_]*")
_KEY_RE = re.compile(r"[A-Z][A-Z0-9_]*")
_INT_RE = re.compile(r"-?\d+")

#: Boot-time keys: they live only in the environment, never in the config file.
_BOOT_KEYS = frozenset({"HOST", "PORT", "DEV", "TZ", "ENV_FILE", "TRUSTED_PROXIES", "AUTH_SECURE_COOKIE", "DATA_DIR"})
#: Keys the framework owns: an app may never declare them, even without API or MCP.
_FRAMEWORK_KEYS = frozenset(
    {
        "LOG_LEVEL",
        "UI_RATE_LIMIT",
        "METRICS_RETENTION_DAYS",
        "API_TOKENS",
        "RATE_LIMIT",
        "MCP_AUTH_TOKENS",
        "MCP_RATE_LIMIT",
        "MCP_MAX_CONCURRENT",
        "NOTIFY_TELEGRAM_BOT_TOKEN",
        "NOTIFY_TELEGRAM_CHAT_ID",
        "NOTIFY_SMTP_HOST",
        "NOTIFY_SMTP_PORT",
        "NOTIFY_SMTP_USER",
        "NOTIFY_SMTP_PASSWORD",
        "NOTIFY_SMTP_FROM",
        "NOTIFY_SMTP_TO",
    }
)


@dataclass(frozen=True)
class AppInfo:
    """What an app declares about itself: display name, URL slug, project root, footer text, language, session duration.

    `token_ttl` is the duration of the login session (JWT and cookie), at least one second.
    """

    name: str
    slug: str
    project_root: Path
    footer_right: str = ""
    lang: str = "it"
    token_ttl: timedelta = timedelta(days=7)

    def __post_init__(self) -> None:
        check_text("AppInfo.name", self.name)
        check_present("AppInfo.footer_right", self.footer_right)
        if not _SLUG_RE.fullmatch(self.slug):
            raise ValueError(f"AppInfo.slug must match [a-z][a-z0-9_]*: {self.slug!r}")
        if self.token_ttl.total_seconds() < 1:
            raise ValueError("AppInfo.token_ttl must be at least one second")


@dataclass(frozen=True)
class ConfigKey:
    """One config key an app declares; `config_fields()`, `defaults()` and `secret_keys()` derive from them.

    Build with the static methods (`text`, `number`, `bool`, `textarea`, `select`, `secret`, `hidden`),
    which validate the default value for the type. The secret flag is the `is_secret` field: a dataclass
    cannot have a field and a static method with the same name (`secret`).
    """

    key: str
    default: str
    label: str
    help: str
    type: FieldType
    is_secret: bool
    editable: bool
    options: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not _KEY_RE.fullmatch(self.key):
            raise ValueError(f"config key must match [A-Z][A-Z0-9_]*: {self.key!r}")

    @staticmethod
    def text(key: str, label: str, *, default: str = "", help: str = "") -> ConfigKey:
        """A free-text key."""
        return ConfigKey(key, default, label, help, FieldType.TEXT, False, True)

    @staticmethod
    def number(key: str, label: str, *, default: int | str = "", help: str = "") -> ConfigKey:
        """A numeric key; the default must be an integer or empty (stored as its string form)."""
        return ConfigKey(key, _number_default(key, default), label, help, FieldType.NUMBER, False, True)

    @staticmethod
    def bool(key: str, label: str, *, default: bool = False, help: str = "") -> ConfigKey:
        """A true/false key, stored as `"true"`/`"false"`."""
        return ConfigKey(key, "true" if default else "false", label, help, FieldType.BOOL, False, True)

    @staticmethod
    def textarea(key: str, label: str, *, default: str = "", help: str = "") -> ConfigKey:
        """A multi-line text key."""
        return ConfigKey(key, default, label, help, FieldType.TEXTAREA, False, True)

    @staticmethod
    def select(key: str, label: str, options: Sequence[str], *, default: str, help: str = "") -> ConfigKey:
        """A key whose value is one of `options`; the default must be one of them."""
        opts = tuple(options)
        if not opts:
            raise ValueError(f"config key {key}: a select needs at least one option")
        if any(not o.strip() for o in opts):
            raise ValueError(f"config key {key}: select options must not be blank")
        if default not in opts:
            raise ValueError(f"config key {key}: the default must be one of the options: {default!r}")
        return ConfigKey(key, default, label, help, FieldType.SELECT, False, True, opts)

    @staticmethod
    def secret(key: str, label: str, *, help: str = "") -> ConfigKey:
        """A secret text key; the config page never echoes its current value."""
        return ConfigKey(key, "", label, help, FieldType.TEXT, True, True)

    @staticmethod
    def hidden(key: str, *, default: str = "") -> ConfigKey:
        """A key with no config-page field."""
        return ConfigKey(key, default, "", "", FieldType.TEXT, False, False)


def _number_default(key: str, default: int | str) -> str:
    """Validate a `number` default (an integer or empty) and return its string form."""
    if isinstance(default, bool):
        raise ValueError(f"config key {key}: a number default must be an integer or empty")
    if isinstance(default, int):
        return str(default)
    if default == "" or _INT_RE.fullmatch(default):
        return default
    raise ValueError(f"config key {key}: a number default must be an integer or empty: {default!r}")


def resolve_keys(
    app_keys: Sequence[ConfigKey],
    *,
    api_rate_limit: str | None = None,
    api_scope: str = "",
    mcp: bool = False,
    mcp_path: str = "/mcp",
    mcp_rate_limit: str = "60/minute",
    mcp_max_concurrent: int = 8,
    notifications: bool = False,
) -> list[ConfigKey]:
    """The app's keys plus the framework's; refuses duplicates and boot/framework-reserved keys, naming the key.

    `notifications` adds the `NOTIFY_*` keys after `UI_RATE_LIMIT`; it needs the `notify` extra. `mcp` adds
    `MCP_AUTH_TOKENS`, `MCP_RATE_LIMIT` and `MCP_MAX_CONCURRENT` after them, with the declared path in their help
    and the declared rate limit and cap as defaults; it needs the `mcp` extra. `api_rate_limit` adds `API_TOKENS`
    and `RATE_LIMIT` last (that value as the `RATE_LIMIT` default); `api_scope` names the protected routes in the
    `API_TOKENS` help.
    """
    seen: set[str] = set()
    for k in app_keys:
        if k.key in _BOOT_KEYS:
            raise ValueError(f"config key {k.key} is boot-time (environment only), not a config key")
        if k.key in _FRAMEWORK_KEYS:
            raise ValueError(f"config key {k.key} is reserved by the framework")
        if k.key in seen:
            raise ValueError(f"duplicate config key: {k.key}")
        seen.add(k.key)
    keys = list(app_keys)
    keys.append(
        ConfigKey.text(
            "LOG_LEVEL",
            "Livello di log",
            default="INFO",
            help=(
                "DEBUG, INFO, WARN o ERROR. Applicato entro 5 secondi; un valore non valido mantiene il livello attuale"
            ),
        )
    )
    retention = metrics_retention_field()
    keys.append(ConfigKey.number("METRICS_RETENTION_DAYS", retention.label, default="30", help=retention.help))
    keys.append(
        ConfigKey.text(
            "UI_RATE_LIMIT",
            "Rate limit UI",
            default="60/minute",
            help="Per IP sulle azioni (POST) di /ui/* (es. 60/minute)",
        )
    )
    if notifications:
        keys.extend(_notify_keys())
    if mcp:
        keys.extend(_mcp_keys(mcp_path, mcp_rate_limit, mcp_max_concurrent))
    if api_rate_limit is not None:
        tokens = api_tokens_field(api_scope)
        keys.append(ConfigKey.secret("API_TOKENS", tokens.label, help=tokens.help))
        keys.append(
            ConfigKey.text(
                "RATE_LIMIT", "Rate limit API", default=api_rate_limit, help=f"Per IP su {api_scope} (es. 60/minute)"
            )
        )
    return keys


def _notify_keys() -> list[ConfigKey]:
    """The notification keys, labels and helps as in the other webkits; needs the `notify` extra."""
    require_notify()
    return [
        ConfigKey.secret(
            "NOTIFY_TELEGRAM_BOT_TOKEN", "Telegram: bot token", help="Canale attivo solo con token + chat id"
        ),
        ConfigKey.text("NOTIFY_TELEGRAM_CHAT_ID", "Telegram: chat id"),
        ConfigKey.text(
            "NOTIFY_SMTP_HOST",
            "Email: host SMTP",
            help=(
                "Attivo con host + destinatari + mittente (o utente). Porta 465 = TLS implicito, altrimenti STARTTLS"
            ),
        ),
        ConfigKey.number("NOTIFY_SMTP_PORT", "Email: porta SMTP", default=587),
        ConfigKey.text("NOTIFY_SMTP_USER", "Email: utente SMTP"),
        ConfigKey.secret("NOTIFY_SMTP_PASSWORD", "Email: password SMTP"),
        ConfigKey.text("NOTIFY_SMTP_FROM", "Email: mittente", help="Vuoto = utente SMTP"),
        ConfigKey.text("NOTIFY_SMTP_TO", "Email: destinatari", help="Separati da virgola"),
    ]


def _mcp_keys(path: str, rate_limit: str, max_concurrent: int) -> list[ConfigKey]:
    """The MCP guard keys with the declared path and defaults, described by `redberry_webkit.mcp`; needs the extra."""
    require_mcp()
    from redberry_webkit.mcp import mcp_config_defaults, mcp_config_fields

    defaults = mcp_config_defaults(rate_limit, max_concurrent)
    return [
        ConfigKey(f.key, defaults[f.key], f.label, f.help, f.type, f.password, True) for f in mcp_config_fields(path)
    ]


def defaults(keys: Sequence[ConfigKey]) -> dict[str, str]:
    """Every key mapped to its default value (what `AppSpec.config_defaults` takes)."""
    return {k.key: k.default for k in keys}


def secret_keys(keys: Sequence[ConfigKey]) -> set[str]:
    """The keys marked secret (what `AppSpec.secret_keys` takes)."""
    return {k.key for k in keys if k.is_secret}


def config_fields(keys: Sequence[ConfigKey]) -> list[ConfigField]:
    """The config-page fields of the editable keys (what `AppSpec.config_fields` takes); a hidden key has no field."""
    return [
        ConfigField(k.key, k.label, help=k.help, type=k.type, password=k.is_secret, options=k.options)
        for k in keys
        if k.editable
    ]
