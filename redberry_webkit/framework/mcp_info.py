"""The declared MCP endpoint: `McpInfo` and the check for the optional `mcp` extra."""

from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer


@dataclass(frozen=True)
class McpInfo:
    """The MCP endpoint an app declares: the server factory and the request body cap of `/mcp`."""

    build_server: Callable[[], MCPServer]
    max_request_body_size: int = 4 << 20


def require_mcp() -> None:
    """Import `redberry_webkit.mcp`; raises `RuntimeError` when the optional extra is not installed."""
    try:
        importlib.import_module("redberry_webkit.mcp")
    except ImportError as exc:
        raise RuntimeError('MCP declared but the extra is missing: install "redberry-webkit[app,mcp]"') from exc
