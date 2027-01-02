"""The declared MCP endpoint: McpInfo, the config keys, the /mcp mount and the optional extra."""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver import MCPServer

from redberry_webkit.config import ConfigManager
from redberry_webkit.framework import (
    ApiInfo,
    AppContext,
    AppInfo,
    McpInfo,
    PageRequest,
    PageResponse,
    RunningApp,
    WebkitApp,
    build,
    resolve_keys,
    ui,
)
from redberry_webkit.mcp import McpGuard
from redberry_webkit.metrics import MetricsStore

TOKEN = "sekret"
MCP_KEYS = ("MCP_AUTH_TOKENS", "MCP_RATE_LIMIT", "MCP_MAX_CONCURRENT")


def _server() -> MCPServer:
    server = MCPServer("probe")

    @server.tool(name="probe_echo", description="Echo the text")
    async def probe_echo(text: str) -> str:
        return text

    return server


async def _home(req: PageRequest) -> PageResponse:
    return req.render(ui.text("Home body"))


class _App(WebkitApp):
    def __init__(self, root: Path, info: McpInfo | None, api_prefix: str | None = None) -> None:
        self._root = root
        self._info = info
        self._api_prefix = api_prefix

    def info(self) -> AppInfo:
        return AppInfo("Probe App", "probe_app", self._root)

    def api(self) -> ApiInfo | None:
        return ApiInfo(self._api_prefix) if self._api_prefix else None

    def mcp(self) -> McpInfo | None:
        return self._info

    def register(self, ctx: AppContext) -> None:
        ctx.page("/", "Home", "home", _home)


def _build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, info: McpInfo | None, *, tokens: str = TOKEN, extra: str = ""
) -> RunningApp:
    env_file = tmp_path / "test.env"
    env_file.write_text(f"MCP_AUTH_TOKENS={tokens}\n{extra}", encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env_file))
    monkeypatch.delenv("DEV", raising=False)
    return build(_App(tmp_path, info))


def _call(client: TestClient, token: str = TOKEN, path: str = "/mcp") -> Any:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {token}",
    }
    params = {"name": "probe_echo", "arguments": {"text": "hi"}}
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
    return client.post(path, json=body, headers=headers)


def _records(client: TestClient, running: RunningApp) -> list[Any]:
    # The app lives on the client's own loop in another thread: asyncio.run here would
    # wait on a lock released from that thread and could sleep forever.
    assert client.portal is not None
    return client.portal.call(running._web.metrics.get_history)


class _Config:
    """A plain stand-in for ConfigManager: only `get` is used by the guard."""

    def __init__(self, values: dict[str, str]) -> None:
        self._values = values

    def get(self, key: str, default: str = "") -> str:
        return self._values.get(key, default)


def _guard(values: dict[str, str], *, rate: str = "60/minute", cap: int = 8) -> McpGuard:
    async def inner(scope: Any, receive: Any, send: Any) -> None:
        return None

    return McpGuard(
        inner,
        cast(ConfigManager, _Config(values)),
        cast(MetricsStore, None),
        set(),
        default_rate_limit=rate,
        default_max_concurrent=cap,
    )


def _config_page(running: RunningApp) -> str:
    with TestClient(running.asgi, cookies=running.session_cookie()) as client:
        response = client.get("/ui/config")
    assert response.status_code == 200
    return response.text


def test_declared_keys_are_on_the_config_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    page = _config_page(_build(tmp_path, monkeypatch, McpInfo(_server)))
    for key in MCP_KEYS:
        assert f'name="{key}"' in page
    assert TOKEN not in page


def test_undeclared_keys_are_not_on_the_config_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    page = _config_page(_build(tmp_path, monkeypatch, None))
    for key in MCP_KEYS:
        assert key not in page


def test_keys_carry_the_mcp_defaults_and_secret_flag() -> None:
    keys = {k.key: k for k in resolve_keys((), mcp=True)}
    assert keys["MCP_AUTH_TOKENS"].is_secret
    assert keys["MCP_AUTH_TOKENS"].default == ""
    assert keys["MCP_RATE_LIMIT"].default == "60/minute"
    assert keys["MCP_MAX_CONCURRENT"].default == "8"
    assert not set(MCP_KEYS) & {k.key for k in resolve_keys(())}


def test_mcp_without_tokens_is_503(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    running = _build(tmp_path, monkeypatch, McpInfo(_server), tokens="")
    with TestClient(running.asgi) as client:
        response = _call(client)
    assert response.status_code == 503
    assert "MCP_AUTH_TOKENS not configured" in response.json()["detail"]


def test_mcp_works_with_a_valid_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    running = _build(tmp_path, monkeypatch, McpInfo(_server))
    with TestClient(running.asgi) as client:
        response = _call(client)
        refused = _call(client, "wrong")
    assert response.status_code == 200, response.text
    assert response.json()["result"]["content"][0]["text"] == "hi"
    assert refused.status_code == 401


def test_max_request_body_size_reaches_the_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    running = _build(tmp_path, monkeypatch, McpInfo(_server, max_request_body_size=16))
    with TestClient(running.asgi) as client:
        assert _call(client).status_code == 413


def test_mcp_not_declared_is_404(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    running = _build(tmp_path, monkeypatch, None)
    with TestClient(running.asgi) as client:
        assert _call(client).status_code == 404


def test_importing_the_framework_does_not_import_mcp() -> None:
    code = "import sys, redberry_webkit.framework; print('mcp' in sys.modules, 'redberry_webkit.mcp' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60)
    assert out.stdout.split() == ["False", "False"]


def test_missing_extra_is_a_clear_error() -> None:
    # A None entry in sys.modules makes `import mcp` fail as if the extra were not installed.
    code = (
        "import sys\n"
        "sys.modules['mcp'] = None\n"
        "from redberry_webkit.framework import resolve_keys\n"
        "try:\n"
        "    resolve_keys((), mcp=True)\n"
        "except RuntimeError as exc:\n"
        "    print(type(exc.__cause__).__name__)\n"
        "    print(exc)\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60)
    cause, message = out.stdout.splitlines()
    assert cause in {"ImportError", "ModuleNotFoundError"}
    assert message == 'MCP declared but the extra is missing: install "redberry-webkit[app,mcp]"'


def test_declared_path_serves_the_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    running = _build(tmp_path, monkeypatch, McpInfo(_server, path="/tools/mcp"))
    with TestClient(running.asgi) as client:
        served = _call(client, path="/tools/mcp")
        default = _call(client)
    assert served.status_code == 200, served.text
    assert served.json()["result"]["content"][0]["text"] == "hi"
    assert default.status_code == 404


@pytest.mark.parametrize(
    "path", ["/ui", "/ui/x", "/auth", "/login", "/static/x", "/health", "/", "/a/", "/a/../b", "/a//b", "/a b", "mcp"]
)
def test_declared_path_refuses_reserved_and_malformed_paths(path: str) -> None:
    with pytest.raises(ValueError):
        McpInfo(_server, path=path)


def test_path_under_or_over_the_api_prefix_refuses_the_start(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="collides"):
        build(_App(tmp_path, McpInfo(_server, path="/api/mcp"), api_prefix="/api"))
    with pytest.raises(ValueError, match="collides"):
        build(_App(tmp_path, McpInfo(_server, path="/api"), api_prefix="/api/v1"))


@pytest.mark.parametrize(
    "kwargs",
    [{"rate_limit": "0/minute"}, {"rate_limit": "60/week"}, {"max_concurrent": 0}, {"max_request_body_size": 0}],
)
def test_invalid_defaults_are_refused(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        McpInfo(_server, **kwargs)


def test_keys_carry_the_declared_defaults_and_path_in_help() -> None:
    keys = {
        k.key: k
        for k in resolve_keys((), mcp=True, mcp_path="/tools/mcp", mcp_rate_limit="5/second", mcp_max_concurrent=3)
    }
    assert keys["MCP_RATE_LIMIT"].default == "5/second"
    assert keys["MCP_MAX_CONCURRENT"].default == "3"
    assert "/tools/mcp" in keys["MCP_RATE_LIMIT"].help
    assert "/tools/mcp" in keys["MCP_AUTH_TOKENS"].help


def test_key_order_is_notifications_then_mcp_then_api() -> None:
    names = [
        k.key for k in resolve_keys((), api_rate_limit="60/minute", api_scope="/api/*", notifications=True, mcp=True)
    ]
    order = [
        "UI_RATE_LIMIT",
        "NOTIFY_TELEGRAM_BOT_TOKEN",
        "NOTIFY_SMTP_TO",
        "MCP_AUTH_TOKENS",
        "MCP_RATE_LIMIT",
        "MCP_MAX_CONCURRENT",
        "API_TOKENS",
        "RATE_LIMIT",
    ]
    assert [names.index(name) for name in order] == sorted(names.index(name) for name in order)


def test_each_request_is_one_mcp_row_refusals_included(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    running = _build(tmp_path, monkeypatch, McpInfo(_server))
    with TestClient(running.asgi) as client:
        assert _call(client).status_code == 200
        assert _call(client, "wrong").status_code == 401
        records = _records(client, running)
    assert sorted((r.status, r.error_message) for r in records) == [("error", "HTTP 401"), ("ok", None)]
    assert all(r.extra is not None and r.extra["kind"] == "mcp" for r in records)
    assert all(TOKEN not in str(r.extra) and "wrong" not in str(r.extra) for r in records)


def test_rate_limit_runs_before_the_token_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    running = _build(tmp_path, monkeypatch, McpInfo(_server), extra="MCP_RATE_LIMIT=1/minute\n")
    with TestClient(running.asgi) as client:
        first = _call(client, "wrong")
        second = _call(client, "wrong")
        records = _records(client, running)
    assert first.status_code == 401
    assert second.status_code == 429
    assert second.headers["Retry-After"]
    assert sorted(r.error_message or "" for r in records) == ["HTTP 401", "HTTP 429"]


def test_invalid_rate_limit_uses_the_declared_default_warned_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    running = _build(tmp_path, monkeypatch, McpInfo(_server, rate_limit="2/minute"), extra="MCP_RATE_LIMIT=nope\n")
    with caplog.at_level(logging.WARNING, logger="redberry_webkit.mcp"), TestClient(running.asgi) as client:
        codes = [_call(client).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    assert len([r for r in caplog.records if "MCP_RATE_LIMIT" in r.getMessage()]) == 1


@pytest.mark.parametrize("raw", ["0", "-3", "many"])
def test_invalid_max_concurrent_uses_the_declared_default_warned_once(
    raw: str, caplog: pytest.LogCaptureFixture
) -> None:
    guard = _guard({"MCP_MAX_CONCURRENT": raw}, cap=3)
    with caplog.at_level(logging.WARNING, logger="redberry_webkit.mcp"):
        assert guard._max_concurrent() == 3
        assert guard._max_concurrent() == 3
    assert len([r for r in caplog.records if "MCP_MAX_CONCURRENT" in r.getMessage()]) == 1


def test_valid_and_blank_max_concurrent_are_read_live() -> None:
    assert _guard({"MCP_MAX_CONCURRENT": "5"}, cap=3)._max_concurrent() == 5
    assert _guard({"MCP_MAX_CONCURRENT": ""}, cap=3)._max_concurrent() == 3
    assert _guard({}, cap=4)._max_concurrent() == 4


def test_declared_path_is_exempt_from_the_engine_body_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    running = _build(tmp_path, monkeypatch, McpInfo(_server, path="/tools/mcp"))
    assert "/tools/mcp" in running._web.body_limit_exempt


def test_no_tool_refuses_the_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    running = _build(tmp_path, monkeypatch, McpInfo(lambda: MCPServer("empty")))
    with pytest.raises(RuntimeError, match="no tool is registered"), TestClient(running.asgi):
        pass
