"""The declared MCP endpoint: McpInfo, the config keys, the /mcp mount and the optional extra."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver import MCPServer

from redberry_webkit.framework import (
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
    def __init__(self, root: Path, info: McpInfo | None) -> None:
        self._root = root
        self._info = info

    def info(self) -> AppInfo:
        return AppInfo("Probe App", "probe_app", self._root)

    def mcp(self) -> McpInfo | None:
        return self._info

    def register(self, ctx: AppContext) -> None:
        ctx.page("/", "Home", "home", _home)


def _build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, info: McpInfo | None, *, tokens: str = TOKEN) -> RunningApp:
    env_file = tmp_path / "test.env"
    env_file.write_text(f"MCP_AUTH_TOKENS={tokens}\n", encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env_file))
    monkeypatch.delenv("DEV", raising=False)
    return build(_App(tmp_path, info))


def _call(client: TestClient, token: str = TOKEN) -> Any:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {token}",
    }
    params = {"name": "probe_echo", "arguments": {"text": "hi"}}
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
    return client.post("/mcp", json=body, headers=headers)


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
