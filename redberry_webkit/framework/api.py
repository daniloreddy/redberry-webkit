"""The declared JSON API: `ApiInfo` and the `ApiGuard` middleware that owns metrics, rate limit and token."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import Final

import anyio
from limits.storage import MemoryStorage
from limits.strategies import FixedWindowRateLimiter
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..auth import client_ip, verify_api_token
from ..body_limit import DEFAULT_MAX_BODY_BYTES
from ..bootstrap import _RATE_LIMIT_RE, WebApp
from ..metrics import MetricsRecord
from ..rate_limit import parse_rate_limit

logger = logging.getLogger(__name__)

_RESERVED_PREFIXES: Final = ("/ui", "/auth", "/login", "/health", "/mcp", "/docs")
_BAD_PREFIX_CHARS: Final = re.compile(r"[{}?#%\\\s\x00-\x1f\x7f-\x9f]")


@dataclass(frozen=True)
class ApiInfo:
    """The JSON API an app declares: URL prefix, default per-IP rate limit and request body cap."""

    prefix: str
    rate_limit: str = "60/minute"
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES

    def __post_init__(self) -> None:
        prefix = self.prefix
        malformed = not prefix.startswith("/") or prefix.endswith("/") or ".." in prefix or "//" in prefix
        if malformed or _BAD_PREFIX_CHARS.search(prefix):
            raise ValueError(
                "ApiInfo.prefix must start with /, not end with / and have no .., //, braces, ?, #, %, backslash, "
                f"whitespace or control characters: {prefix!r}"
            )
        if any(prefix == taken or prefix.startswith(f"{taken}/") for taken in _RESERVED_PREFIXES):
            raise ValueError(f"ApiInfo.prefix is reserved by the framework: {prefix!r}")
        if not _RATE_LIMIT_RE.fullmatch(self.rate_limit):
            raise ValueError(f"ApiInfo.rate_limit must be N/second|minute|hour|day: {self.rate_limit!r}")
        if self.max_body_bytes <= 0:
            raise ValueError(f"ApiInfo.max_body_bytes must be positive: {self.max_body_bytes!r}")


class ApiGuard:
    """ASGI middleware over the API prefix: metrics, then rate limit, then token, before the body is parsed."""

    def __init__(self, app: ASGIApp, *, web: WebApp, prefix: str) -> None:
        """Wrap `app`; library-internal, `build()` adds it as the innermost middleware."""
        self._app = app
        self._web = web
        self._prefix = prefix
        self._limiter = FixedWindowRateLimiter(MemoryStorage())
        self._bad_rate_limits: set[str] = set()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Guard the calls under the prefix; every other path passes through."""
        if scope["type"] not in ("http", "websocket") or not self._covers(scope):
            await self._app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            # The API is HTTP only: a websocket route would otherwise answer without a token.
            await send({"type": "websocket.close", "code": 1008})
            return
        await self._measured(scope, receive, send)

    def _covers(self, scope: Scope) -> bool:
        """Whether the path the router will match is the prefix or lies below it."""
        path: str = scope["path"]
        root: str = scope.get("root_path", "")
        # Same stripping as Starlette's router: behind a root_path the guard must not be skipped.
        if root and (path == root or path.startswith(f"{root}/")):
            path = path[len(root) :]
        return path == self._prefix or path.startswith(f"{self._prefix}/")

    async def _measured(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Run the guarded call and record it once, when the response ends."""
        headers = Headers(scope=scope)
        client = scope.get("client")
        ip = client_ip(headers, client[0] if client else "unknown", self._web.trusted_proxies)
        extra = {"client_ip": ip, "user_agent": headers.get("user-agent", ""), "path": scope["path"]}
        started_at = time.time()
        started = time.monotonic()
        code = 500
        recorded = False

        async def record() -> None:
            nonlocal recorded
            if recorded:
                return
            recorded = True
            failed = code >= 400
            entry = MetricsRecord(
                timestamp=started_at,
                status="error" if failed else "ok",
                duration_s=time.monotonic() - started,
                error_message=f"HTTP {code}" if failed else None,
                extra=extra,
            )
            # Shielded: a cancelled request (client gone) is still recorded.
            with anyio.CancelScope(shield=True):
                try:
                    await self._web.metrics.record(entry)
                except Exception:
                    logger.warning("API metrics record failed", exc_info=True)

        async def tracked_send(message: Message) -> None:
            nonlocal code
            if message["type"] == "http.response.start":
                code = message["status"]
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                await record()

        try:
            refusal = self._rate_refusal(ip) or self._token_refusal(headers)
            if refusal is not None:
                await refusal(scope, receive, tracked_send)
            else:
                await self._app(scope, receive, tracked_send)
        except Exception:
            code = 500
            raise
        finally:
            await record()

    def _rate_refusal(self, ip: str) -> JSONResponse | None:
        """The 429 answer when `ip` is over `RATE_LIMIT`; blank means the declared default, unparseable = no limit."""
        raw = self._web.setting("RATE_LIMIT")
        if not raw:
            return None
        try:
            item = parse_rate_limit(raw)
        except ValueError:
            if raw not in self._bad_rate_limits:
                self._bad_rate_limits.add(raw)
                logger.warning("RATE_LIMIT %r is not parseable; the API is not rate limited", raw)
            return None
        if self._limiter.hit(item, ip):
            return None
        reset = self._limiter.get_window_stats(item, ip).reset_time
        retry_after = max(1, int(reset - time.time()) + 1)
        return JSONResponse(
            {"detail": "rate limit exceeded"}, status_code=429, headers={"Retry-After": str(retry_after)}
        )

    def _token_refusal(self, headers: Headers) -> JSONResponse | None:
        """The 503 (no token configured) or 401 (wrong or missing token) answer, else None."""
        tokens = self._web._api_tokens()
        if not tokens:
            return JSONResponse({"detail": "API disabled: API_TOKENS not configured"}, status_code=503)
        if not verify_api_token(headers.get("authorization", ""), tokens):
            return JSONResponse(
                {"detail": "Invalid or missing API token"}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
            )
        return None
