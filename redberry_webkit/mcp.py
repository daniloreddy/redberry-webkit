"""In-process MCP server for a webkit app: ASGI guard, /mcp mount and shared config keys.

Optional extra ``redberry-webkit[mcp]`` (needs the ``app`` extra too). The project builds its own ``MCPServer`` with
its tools (the SDK's ``mcp.server.mcpserver.MCPServer``, mcp >= 2); this module adds the transport side that is
identical for every service: global rate limit -> global concurrency cap -> Bearer (``MCP_AUTH_TOKENS``,
fail-closed) -> streamable-HTTP handler at ``/mcp`` (stateless JSON). See ``~/.claude/guidelines/py-mcp.md``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextvars import ContextVar
from typing import TYPE_CHECKING

from limits.storage import MemoryStorage
from limits.strategies import FixedWindowRateLimiter
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import ValidationError
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from .auth import verify_api_token as verify_bearer_token
from .config import ConfigManager
from .metrics import MetricsStore
from .rate_limit import parse_rate_limit
from .request_metrics import record_request
from .request_view import request_meta
from .web import ConfigField, FieldType

if TYPE_CHECKING:
    from fastapi import FastAPI

    from .bootstrap import WebApp

logger = logging.getLogger(__name__)

MCP_PATH = "/mcp"
DEFAULT_MAX_REQUEST_BODY_SIZE = 4 << 20
DEFAULT_RATE_LIMIT = "60/minute"
DEFAULT_MAX_CONCURRENT = 8
CONCURRENCY_WAIT_S = 2.0


def mcp_config_defaults(
    rate_limit: str = DEFAULT_RATE_LIMIT, max_concurrent: int = DEFAULT_MAX_CONCURRENT
) -> dict[str, str]:
    """The MCP config keys with their defaults; the declared rate limit and cap replace the built-in ones."""
    return {
        "MCP_AUTH_TOKENS": "",
        "MCP_RATE_LIMIT": rate_limit,
        "MCP_MAX_CONCURRENT": str(max_concurrent),
    }


def mcp_config_fields(path: str = MCP_PATH) -> list[ConfigField]:
    """The MCP config fields; the help of the rate limit names the declared path."""
    return [
        ConfigField(
            "MCP_AUTH_TOKENS",
            "Token MCP",
            help=(
                "Separati da virgola. Vuoto = endpoint "
                f"{path} chiuso (503). Genera un token con: python -m app generate-token"
            ),
            password=True,
        ),
        ConfigField(
            "MCP_RATE_LIMIT",
            "Rate limit MCP",
            help=f"Globale su {path} (es. 60/minute)",
        ),
        ConfigField(
            "MCP_MAX_CONCURRENT",
            "Richieste MCP contemporanee",
            help="Oltre il limite: attesa di 2 secondi, poi 503",
            type=FieldType.NUMBER,
        ),
    ]


MCP_CONFIG_DEFAULTS: dict[str, str] = mcp_config_defaults()
"""Spread into ``AppSpec.config_defaults``."""

MCP_CONFIG_FIELDS: list[ConfigField] = mcp_config_fields()
"""Extend ``AppSpec.config_fields`` with these to edit the MCP guards from /ui/config (path ``/mcp``)."""

_client_info: ContextVar[tuple[str, str]] = ContextVar("redberry_mcp_client_info", default=("", ""))


def current_client() -> tuple[str, str]:
    """(client IP, User-Agent) of the request being served; ("", "") outside a guarded /mcp request."""
    return _client_info.get()


def validation_message(exc: ValidationError) -> str:
    """First pydantic error as ``field: reason`` (never the rejected value, which is the caller's data)."""
    err = exc.errors()[0]
    loc = ".".join(str(p) for p in err["loc"])
    msg = str(err["msg"]).removeprefix("Value error, ")
    return f"{loc}: {msg}" if loc and err["type"] != "value_error" else msg


class McpGuard:
    """ASGI wrapper for the MCP path: metrics -> global rate limit -> global concurrency cap -> bearer -> handler.

    The two DoS guards are global (constant key), not per-IP: behind a tunnel every request shares one IP. They run
    before the bearer check so a flood with wrong tokens is limited too. Limits are read live from config; an invalid
    value falls back to the declared default (`default_rate_limit`, `default_max_concurrent`), warned once per value.
    """

    def __init__(
        self,
        app: ASGIApp,
        config: ConfigManager,
        metrics: MetricsStore,
        trusted_proxies: set[str],
        *,
        default_rate_limit: str = DEFAULT_RATE_LIMIT,
        default_max_concurrent: int = DEFAULT_MAX_CONCURRENT,
    ) -> None:
        self._app = app
        self._config = config
        self._metrics = metrics
        self._trusted_proxies = trusted_proxies
        self._default_rate_limit = default_rate_limit
        self._default_max_concurrent = default_max_concurrent
        self._limiter = FixedWindowRateLimiter(MemoryStorage())
        self._inflight = 0
        self._bad_rate_limits: set[str] = set()
        self._bad_max_concurrent: set[str] = set()

    def _rate_limited(self) -> int | None:
        """Seconds until the window resets when over MCP_RATE_LIMIT, else None. Unparseable value = the default."""
        raw = self._config.get("MCP_RATE_LIMIT", "").strip()
        item = None
        if raw:
            try:
                item = parse_rate_limit(raw)
            except ValueError:
                # Log only once per bad value: a flood of requests would otherwise flood the log.
                if raw not in self._bad_rate_limits:
                    self._bad_rate_limits.add(raw)
                    logger.warning(
                        "MCP_RATE_LIMIT %r is not parseable; using the default %s", raw, self._default_rate_limit
                    )
        if item is None:
            item = parse_rate_limit(self._default_rate_limit)
        if self._limiter.hit(item, "global"):
            return None
        stats = self._limiter.get_window_stats(item, "global")
        return max(1, int(stats.reset_time - time.time()) + 1)

    def _max_concurrent(self) -> int:
        """MCP_MAX_CONCURRENT read live. Blank = the default; not a number or below 1 = the default, warned once."""
        raw = self._config.get("MCP_MAX_CONCURRENT", "").strip()
        if not raw:
            return self._default_max_concurrent
        try:
            value = int(raw)
        except ValueError:
            value = 0
        if value >= 1:
            return value
        if raw not in self._bad_max_concurrent:
            self._bad_max_concurrent.add(raw)
            logger.warning(
                "MCP_MAX_CONCURRENT %r is not a number of at least 1; using the default %d",
                raw,
                self._default_max_concurrent,
            )
        return self._default_max_concurrent

    async def _acquire(self) -> bool:
        limit = self._max_concurrent()
        deadline = time.monotonic() + CONCURRENCY_WAIT_S
        while self._inflight >= limit:
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(0.02)
        self._inflight += 1
        return True

    def _auth_error(self, headers: Headers) -> JSONResponse | None:
        raw = self._config.get("MCP_AUTH_TOKENS", "")
        tokens = {t.strip() for t in raw.split(",") if t.strip()}
        if not tokens:
            return JSONResponse({"detail": "MCP disabled: MCP_AUTH_TOKENS not configured"}, status_code=503)
        if not verify_bearer_token(headers.get("authorization", ""), tokens):
            return JSONResponse(
                {"detail": "Invalid or missing API token"}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
            )
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        async def guarded(_ip: str, receive: Receive, send: Send) -> None:
            await self._guarded(scope, receive, send)

        await record_request(self._metrics, self._trusted_proxies, "mcp", scope, receive, send, guarded)

    async def _guarded(self, scope: Scope, receive: Receive, send: Send) -> None:
        retry_after = self._rate_limited()
        if retry_after is not None:
            await JSONResponse(
                {"detail": "rate limit exceeded"}, status_code=429, headers={"Retry-After": str(retry_after)}
            )(scope, receive, send)
            return
        if not await self._acquire():
            await JSONResponse({"detail": "server busy"}, status_code=503, headers={"Retry-After": "1"})(
                scope, receive, send
            )
            return
        try:
            headers = Headers(scope=scope)
            error = self._auth_error(headers)
            if error is not None:
                await error(scope, receive, send)
                return
            client = scope.get("client")
            token = _client_info.set(request_meta(headers, client[0] if client else "unknown", self._trusted_proxies))
            try:
                await self._app(scope, receive, send)
            finally:
                _client_info.reset(token)
        finally:
            self._inflight -= 1


class McpEndpoint:
    """Stable ASGI endpoint for /mcp: delegates to the guard of the running lifespan (503 while not running)."""

    def __init__(self) -> None:
        self.guard: McpGuard | None = None
        self.__name__ = "mcp_endpoint"  # slowapi's middleware reads handler.__name__

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.guard is None:
            await JSONResponse({"detail": "MCP not running"}, status_code=503)(scope, receive, send)
            return
        await self.guard(scope, receive, send)


def mount_mcp(
    web: WebApp,
    build_server: Callable[[], MCPServer],
    *,
    max_request_body_size: int = DEFAULT_MAX_REQUEST_BODY_SIZE,
    path: str = MCP_PATH,
    rate_limit: str = DEFAULT_RATE_LIMIT,
    max_concurrent: int = DEFAULT_MAX_CONCURRENT,
) -> McpEndpoint:
    """Serve the project's MCP server at ``path`` (default /mcp) on ``web.app`` (stateless JSON, no long-held streams).

    ``build_server`` is called on every lifespan start: the SDK's session manager can run only once per instance.
    The start is refused when the server registers no tool. Raise ``max_request_body_size`` (default 4 MiB) when a
    tool accepts large payloads such as attachments. ``rate_limit`` and ``max_concurrent`` are the defaults used when
    the config value is missing or invalid.
    """
    app: FastAPI = web.app
    endpoint = McpEndpoint()
    app.router.routes.append(Route(path, endpoint=endpoint, methods=["GET", "POST", "DELETE"]))
    web.body_limit_exempt.add(path)
    host_lifespan = app.router.lifespan_context

    @contextlib.asynccontextmanager
    async def lifespan(a: FastAPI) -> AsyncIterator[None]:
        server = build_server()
        if not await server.list_tools():
            raise RuntimeError("MCP declared but no tool is registered: build_server must register at least one tool")
        inner = server.streamable_http_app(
            streamable_http_path=path,
            stateless_http=True,
            json_response=True,
            max_request_body_size=max_request_body_size,
            # Cloudflare Tunnel forwards to 127.0.0.1 with the public Host header: the SDK's localhost DNS-rebinding
            # check would 403 every tunneled request. McpGuard (fail-closed bearer) covers the risk it exists for.
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        )
        endpoint.guard = McpGuard(
            inner,
            web.config,
            web.metrics,
            web.trusted_proxies,
            default_rate_limit=rate_limit,
            default_max_concurrent=max_concurrent,
        )
        try:
            async with host_lifespan(a), server.session_manager.run():
                yield
        finally:
            endpoint.guard = None

    app.router.lifespan_context = lifespan
    return endpoint
