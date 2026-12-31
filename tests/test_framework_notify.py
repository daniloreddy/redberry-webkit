"""The declared notifications: NotifyInfo, the NOTIFY_* keys, the test button, the route and ctx.notifier."""

from __future__ import annotations

import logging
import socket
import subprocess
import sys
import threading
from collections.abc import Iterator
from dataclasses import FrozenInstanceError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import pytest
from fastapi.testclient import TestClient

from redberry_webkit import notify
from redberry_webkit.framework import (
    AppContext,
    AppInfo,
    ConfigKey,
    NoChannelsError,
    NotifyError,
    NotifyInfo,
    PageRequest,
    PageResponse,
    RunningApp,
    WebkitApp,
    build,
    resolve_keys,
    ui,
)
from redberry_webkit.web import ConfigAction, ConfigBanner, WebLayout

TOKEN = "123456:SECRET-BOT-TOKEN"
SMTP_PASSWORD = "SECRET-SMTP-PASSWORD"
NOTIFY_KEYS = (
    "NOTIFY_TELEGRAM_BOT_TOKEN",
    "NOTIFY_TELEGRAM_CHAT_ID",
    "NOTIFY_SMTP_HOST",
    "NOTIFY_SMTP_PORT",
    "NOTIFY_SMTP_USER",
    "NOTIFY_SMTP_PASSWORD",
    "NOTIFY_SMTP_FROM",
    "NOTIFY_SMTP_TO",
)
TEST_PATH = "/ui/config/notify-test"


class FakeTelegram:
    """A local Bot API: answers every sendMessage with `status` and records the posted texts."""

    def __init__(self, status: int, body: str = "") -> None:
        self.status = status
        self.body = body
        self.texts: list[str] = []
        self.url = ""


@pytest.fixture
def telegram() -> Iterator[FakeTelegram]:
    """Start a local Bot API per test; tests set `status`/`body` before the first send."""
    fake = FakeTelegram(200)
    outer = fake

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            form = parse_qs(self.rfile.read(length).decode("utf-8"))
            outer.texts.extend(form.get("text", []))
            payload = outer.body.encode("utf-8")
            self.send_response(outer.status)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    fake.url = f"http://127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield fake
    finally:
        server.shutdown()
        server.server_close()


def closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _App(WebkitApp):
    def __init__(self, root: Path, info: NotifyInfo | None) -> None:
        self._root = root
        self._info = info
        self.ctx: AppContext | None = None
        self.undeclared_error: str = ""

    def info(self) -> AppInfo:
        return AppInfo("Probe App", "probe_app", self._root)

    def notifications(self) -> NotifyInfo | None:
        return self._info

    def register(self, ctx: AppContext) -> None:
        self.ctx = ctx
        ctx.page("/", "Home", "home", _home)
        try:
            _ = ctx.notifier
        except RuntimeError as exc:
            self.undeclared_error = str(exc)


async def _home(req: PageRequest) -> PageResponse:
    return req.render(ui.text("Home body"))


def _build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, info: NotifyInfo | None) -> tuple[RunningApp, _App]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    env_file = tmp_path / "test.env"
    env_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env_file))
    monkeypatch.delenv("DEV", raising=False)
    app = _App(tmp_path, info)
    return build(app), app


def _client(running: RunningApp) -> TestClient:
    return TestClient(running.asgi, cookies=running.session_cookie(), headers={"Origin": "http://testserver"})


def _save(client: TestClient, values: dict[str, str]) -> None:
    response = client.post("/ui/config", data=values, follow_redirects=False)
    assert response.status_code == 303, response.text


def _configure_telegram(client: TestClient) -> None:
    _save(client, {"NOTIFY_TELEGRAM_BOT_TOKEN": TOKEN, "NOTIFY_TELEGRAM_CHAT_ID": "42"})


def test_keys_order_labels_and_defaults() -> None:
    keys = resolve_keys((), api_rate_limit="5/second", api_scope="/api/*", notifications=True)
    names = [k.key for k in keys]
    assert names == [
        "LOG_LEVEL",
        "METRICS_RETENTION_DAYS",
        "UI_RATE_LIMIT",
        *NOTIFY_KEYS,
        "API_TOKENS",
        "RATE_LIMIT",
    ]
    by_key = {k.key: k for k in keys}
    assert by_key["NOTIFY_TELEGRAM_BOT_TOKEN"].label == "Telegram: bot token"
    assert by_key["NOTIFY_TELEGRAM_CHAT_ID"].label == "Telegram: chat id"
    assert by_key["NOTIFY_SMTP_HOST"].label == "Email: host SMTP"
    assert by_key["NOTIFY_SMTP_PORT"].label == "Email: porta SMTP"
    assert by_key["NOTIFY_SMTP_USER"].label == "Email: utente SMTP"
    assert by_key["NOTIFY_SMTP_PASSWORD"].label == "Email: password SMTP"
    assert by_key["NOTIFY_SMTP_FROM"].label == "Email: mittente"
    assert by_key["NOTIFY_SMTP_TO"].label == "Email: destinatari"
    assert by_key["NOTIFY_SMTP_PORT"].default == "587"
    for key in ("NOTIFY_TELEGRAM_BOT_TOKEN", "NOTIFY_SMTP_PASSWORD"):
        assert by_key[key].is_secret
    assert not by_key["NOTIFY_SMTP_HOST"].is_secret


def test_notify_keys_are_after_ui_rate_limit_and_before_the_mcp_keys() -> None:
    names = [k.key for k in resolve_keys((), notifications=True, mcp=True)]
    assert names.index("NOTIFY_TELEGRAM_BOT_TOKEN") == names.index("UI_RATE_LIMIT") + 1
    assert names.index("NOTIFY_SMTP_TO") < names.index("MCP_AUTH_TOKENS")


def test_undeclared_app_has_no_notify_key() -> None:
    assert not {k.key for k in resolve_keys(())} & set(NOTIFY_KEYS)


@pytest.mark.parametrize("name", NOTIFY_KEYS)
def test_notify_keys_are_reserved_declared_or_not(name: str) -> None:
    with pytest.raises(ValueError, match="reserved by the framework"):
        resolve_keys((ConfigKey.text(name, "l"),))
    with pytest.raises(ValueError, match="reserved by the framework"):
        resolve_keys((ConfigKey.text(name, "l"),), notifications=True)


def test_notify_info_is_frozen() -> None:
    info = NotifyInfo()
    assert info.telegram_base_url == ""
    with pytest.raises(FrozenInstanceError):
        info.telegram_base_url = "x"  # type: ignore[misc]


def test_missing_extra_is_a_clear_error() -> None:
    # A None entry in sys.modules makes `import httpx` fail as if the extra were not installed.
    code = (
        "import sys\n"
        "sys.modules['httpx'] = None\n"
        "from redberry_webkit.framework import resolve_keys\n"
        "try:\n"
        "    resolve_keys((), notifications=True)\n"
        "except RuntimeError as exc:\n"
        "    print(type(exc.__cause__).__name__)\n"
        "    print(exc)\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60)
    cause, message = out.stdout.splitlines()
    assert cause in {"ImportError", "ModuleNotFoundError"}
    assert message == 'notifications declared but the extra is missing: install "redberry-webkit[app,notify]"'


def test_notify_errors_exported_by_the_framework_are_the_notify_classes() -> None:
    assert NotifyError is notify.NotifyError
    assert NoChannelsError is notify.NoChannelsError
    assert issubclass(NoChannelsError, NotifyError)


def test_importing_the_framework_does_not_import_notify() -> None:
    code = "import sys, redberry_webkit.framework; print('redberry_webkit.notify' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60)
    assert out.stdout.split() == ["False"]


def test_button_and_route_only_when_declared(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plain, _ = _build(tmp_path / "plain", monkeypatch, None)
    with _client(plain) as client:
        page = client.get("/ui/config").text
        assert "Invia notifica di prova" not in page
        assert "notify-test" not in page
        assert client.post(TEST_PATH).status_code == 404

    declared, _ = _build(tmp_path / "declared", monkeypatch, NotifyInfo())
    with _client(declared) as client:
        page = client.get("/ui/config").text
        assert "Invia notifica di prova" in page
        assert f'action="{TEST_PATH}"' in page
        assert "Telegram: bot token" in page


def test_undeclared_notifier_raises_and_declared_one_works_after_register(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, plain = _build(tmp_path / "plain", monkeypatch, None)
    assert plain.undeclared_error.startswith("no notifications declared")

    running, declared = _build(tmp_path / "declared", monkeypatch, NotifyInfo())
    assert declared.undeclared_error == ""
    assert declared.ctx is not None
    assert declared.ctx.notifier.channels() == []
    with _client(running) as client:
        _configure_telegram(client)
    assert [c.name for c in declared.ctx.notifier.channels()] == ["telegram"]


@pytest.mark.parametrize(
    ("telegram_status", "email", "want", "not_want"),
    [
        (None, False, ["Nessun canale configurato"], ["inviata", "Invio non riuscito"]),
        (200, False, ["Notifica di prova inviata: telegram"], ["Invio non riuscito"]),
        (500, False, ["Invio non riuscito su: telegram (vedi log)"], ["inviata"]),
        (
            200,
            True,
            ["Notifica di prova inviata: telegram", "Invio non riuscito su: email (vedi log)"],
            [],
        ),
    ],
)
def test_banners(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    telegram: FakeTelegram,
    telegram_status: int | None,
    email: bool,
    want: list[str],
    not_want: list[str],
) -> None:
    telegram.status = telegram_status or 200
    running, _ = _build(tmp_path, monkeypatch, NotifyInfo(telegram_base_url=telegram.url))
    with _client(running) as client:
        if telegram_status is not None:
            _configure_telegram(client)
        if email:
            _save(
                client,
                {
                    "NOTIFY_SMTP_HOST": "127.0.0.1",
                    "NOTIFY_SMTP_PORT": str(closed_port()),
                    "NOTIFY_SMTP_FROM": "sender@example.com",
                    "NOTIFY_SMTP_TO": "rcpt@example.com",
                },
            )
        response = client.post(TEST_PATH)
    assert response.status_code == 200
    for text in want:
        assert text in response.text
    for text in not_want:
        assert text not in response.text
    if telegram_status == 200:
        assert telegram.texts == ["Notifica di prova\n\nMessaggio di prova inviato da Probe App."]


def test_refused_requests_send_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, telegram: FakeTelegram) -> None:
    running, _ = _build(tmp_path, monkeypatch, NotifyInfo(telegram_base_url=telegram.url))
    with _client(running) as client:
        _configure_telegram(client)
    with TestClient(running.asgi, headers={"Origin": "http://testserver"}) as anonymous:
        refused = anonymous.post(TEST_PATH, follow_redirects=False)
    assert refused.status_code in (302, 303)
    assert refused.headers["location"] == "/login"
    with _client(running) as client:
        foreign = client.post(TEST_PATH, headers={"Origin": "https://evil.example"})
    assert foreign.status_code == 403
    assert telegram.texts == []


def test_no_secret_in_page_or_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, telegram: FakeTelegram
) -> None:
    caplog.set_level(logging.DEBUG)
    telegram.status = 500
    telegram.body = f"rejected {TOKEN}"
    running, _ = _build(tmp_path, monkeypatch, NotifyInfo(telegram_base_url=telegram.url))
    with _client(running) as client:
        _save(
            client,
            {
                "NOTIFY_TELEGRAM_BOT_TOKEN": TOKEN,
                "NOTIFY_TELEGRAM_CHAT_ID": "42",
                "NOTIFY_SMTP_PASSWORD": SMTP_PASSWORD,
            },
        )
        result = client.post(TEST_PATH).text
        page = client.get("/ui/config").text
    # httpx logs the raw URL (token included) at INFO; the app's CredentialFilter scrubs it, caplog does not.
    logs = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("redberry_webkit"))
    assert "Invio non riuscito su: telegram" in result
    for secret in (TOKEN, SMTP_PASSWORD):
        assert secret not in result
        assert secret not in page
        assert secret not in logs


def test_config_page_renders_banners_and_action_only_when_given() -> None:
    layout = WebLayout("Probe")
    plain = layout.render_config([], {})
    assert "notify-test" not in plain
    assert "Invia notifica di prova" not in plain
    full = layout.render_config(
        [],
        {},
        banners=[ConfigBanner("first", ok=True), ConfigBanner("second", ok=False)],
        action=ConfigAction("Invia notifica di prova", TEST_PATH),
    )
    assert '<p class="wk-banner ok">first</p>' in full
    assert '<p class="wk-banner err">second</p>' in full
    assert f'<form method="post" action="{TEST_PATH}">' in full
    assert full.count('action="/ui/config"') == 1


def test_pages_without_notifications_render_the_same_settings_form() -> None:
    layout = WebLayout("Probe")
    explicit = layout.render_config([], {}, banners=(), action=None)
    assert explicit == layout.render_config([], {})
