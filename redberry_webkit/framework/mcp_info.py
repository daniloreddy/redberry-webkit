"""The declared MCP endpoint: `McpInfo`, its path checks and the check for the optional `mcp` extra."""

from __future__ import annotations

import importlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

_BAD_PATH_CHARS: Final = re.compile(r"[{}?#%\\\s\x00-\x1f\x7f-\x9f]")
_RATE_LIMIT_RE: Final = re.compile(r"(\d+)/(second|minute|hour|day)")
_RESERVED_PATHS: Final = ("/ui", "/auth", "/login", "/static", "/health")


@dataclass(frozen=True)
class McpInfo:
    """The MCP endpoint an app declares: server factory, path, body cap, default rate limit and default cap."""

    build_server: Callable[[], MCPServer]
    max_request_body_size: int = 4 << 20
    path: str = "/mcp"
    rate_limit: str = "60/minute"
    max_concurrent: int = 8

    def __post_init__(self) -> None:
        path = self.path
        malformed = not path.startswith("/") or path.endswith("/") or ".." in path or "//" in path
        if malformed or _BAD_PATH_CHARS.search(path):
            raise ValueError(
                "McpInfo.path must start with /, not end with / and have no .., //, braces, ?, #, %, backslash, "
                f"whitespace or control characters: {path!r}"
            )
        if any(path == taken or path.startswith(f"{taken}/") for taken in _RESERVED_PATHS):
            raise ValueError(f"McpInfo.path is reserved by the framework: {path!r}")
        match = _RATE_LIMIT_RE.fullmatch(self.rate_limit)
        if match is None or int(match.group(1)) == 0:
            raise ValueError(f"McpInfo.rate_limit must be N/second|minute|hour|day with N >= 1: {self.rate_limit!r}")
        if self.max_concurrent < 1:
            raise ValueError(f"McpInfo.max_concurrent must be at least 1: {self.max_concurrent!r}")
        if self.max_request_body_size <= 0:
            raise ValueError(f"McpInfo.max_request_body_size must be positive: {self.max_request_body_size!r}")


def check_declared_path(path: str, api_prefix: str | None) -> None:
    """Refuse an MCP path that equals the API prefix or lies under it, or that the API prefix lies under."""
    if api_prefix is None:
        return
    if path == api_prefix or path.startswith(f"{api_prefix}/") or api_prefix.startswith(f"{path}/"):
        raise ValueError(f"McpInfo.path {path!r} collides with the API prefix {api_prefix!r}")


def require_mcp() -> None:
    """Import `redberry_webkit.mcp`; raises `RuntimeError` when the optional extra is not installed."""
    try:
        importlib.import_module("redberry_webkit.mcp")
    except ImportError as exc:
        raise RuntimeError('MCP declared but the extra is missing: install "redberry-webkit[app,mcp]"') from exc
