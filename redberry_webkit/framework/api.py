"""The declared JSON API: `ApiInfo` and the `ApiGuard` middleware that owns metrics, rate limit and token."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from limits.storage import MemoryStorage
from limits.strategies import FixedWindowRateLimiter
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from ..api_errors import ApiErrorFormat, ApiErrorPolicy, error_response
from ..auth import verify_api_token
from ..body_limit import DEFAULT_MAX_BODY_BYTES
from ..bootstrap import _RATE_LIMIT_RE, WebApp
from ..rate_limit import parse_rate_limit
from ..request_metrics import record_request

logger = logging.getLogger(__name__)

_RESERVED_PREFIXES: Final = ("/ui", "/auth", "/login", "/health", "/mcp", "/docs")
_BAD_PREFIX_CHARS: Final = re.compile(r"[{}?#%\\\s\x00-\x1f\x7f-\x9f]")


def _check_prefix(prefix: str) -> None:
    """Refuse a prefix that cannot be served: malformed, or one the framework already owns."""
    malformed = not prefix.startswith("/") or prefix.endswith("/") or ".." in prefix or "//" in prefix
    if malformed or _BAD_PREFIX_CHARS.search(prefix):
        raise ValueError(
            "ApiInfo.prefix must start with /, not end with / and have no .., //, braces, ?, #, %, backslash, "
            f"whitespace or control characters: {prefix!r}"
        )
    if any(prefix == taken or prefix.startswith(f"{taken}/") for taken in _RESERVED_PREFIXES):
        raise ValueError(f"ApiInfo.prefix is reserved by the framework: {prefix!r}")


def _check_extra_prefixes(extra_prefixes: object) -> tuple[str, ...]:
    """Validate `ApiInfo.extra_prefixes`: any sequence of prefixes but a bare string, stored as a tuple."""
    if isinstance(extra_prefixes, str) or not isinstance(extra_prefixes, Sequence):
        raise ValueError(
            f"ApiInfo.extra_prefixes must be a sequence of prefixes, not a single string: {extra_prefixes!r}"
        )
    extras = tuple(extra_prefixes)
    for extra in extras:
        if not isinstance(extra, str):
            raise ValueError(f"ApiInfo.extra_prefixes must hold strings: {extra!r}")
        _check_prefix(extra)
    return extras


@dataclass(frozen=True)
class ApiInfo:
    """The JSON API an app declares: URL prefix and extras, default per-IP rate limit, body cap and error format."""

    prefix: str
    rate_limit: str = "60/minute"
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES
    error_format: ApiErrorFormat = ApiErrorFormat.DETAIL
    extra_prefixes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _check_prefix(self.prefix)
        object.__setattr__(self, "extra_prefixes", _check_extra_prefixes(self.extra_prefixes))
        prefixes = self.prefixes
        for index, first in enumerate(prefixes):
            for other_index, second in enumerate(prefixes):
                if index != other_index and (first == second or second.startswith(f"{first}/")):
                    raise ValueError(f"ApiInfo prefixes overlap: {first!r} and {second!r}")
        if not _RATE_LIMIT_RE.fullmatch(self.rate_limit):
            raise ValueError(f"ApiInfo.rate_limit must be N/second|minute|hour|day: {self.rate_limit!r}")
        if self.max_body_bytes <= 0:
            raise ValueError(f"ApiInfo.max_body_bytes must be positive: {self.max_body_bytes!r}")
        if not isinstance(self.error_format, ApiErrorFormat):
            raise ValueError(f"ApiInfo.error_format must be an ApiErrorFormat: {self.error_format!r}")

    @property
    def prefixes(self) -> tuple[str, ...]:
        """Every declared prefix: the main one first, then the extras in declaration order."""
        return (self.prefix, *self.extra_prefixes)

    @property
    def prefix_pattern(self) -> str:
        """Every prefix as a glob pattern, e.g. `/v1/*, /completion/*`: the config help and the closed-API text."""
        return ", ".join(f"{prefix}/*" for prefix in self.prefixes)


class ApiGuard:
    """ASGI middleware over the API prefixes: metrics, then rate limit, then token, before the body is parsed."""

    def __init__(self, app: ASGIApp, *, web: WebApp, policy: ApiErrorPolicy) -> None:
        """Wrap `app`; library-internal, `build()` adds it as the innermost middleware."""
        self._app = app
        self._web = web
        self._policy = policy
        self._limiter = FixedWindowRateLimiter(MemoryStorage())
        self._bad_rate_limits: set[str] = set()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Guard the calls under the prefixes; every other path passes through."""
        if scope["type"] not in ("http", "websocket") or not self._policy.covers(scope):
            await self._app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            # The API is HTTP only: a websocket route would otherwise answer without a token.
            await send({"type": "websocket.close", "code": 1008})
            return
        await self._measured(scope, receive, send)

    async def _measured(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Run the guarded call and record it once, when the response ends (refusals included)."""
        headers = Headers(scope=scope)

        async def guarded(ip: str, receive: Receive, send: Send) -> None:
            refusal = self._rate_refusal(ip) or self._token_refusal(headers)
            if refusal is not None:
                await refusal(scope, receive, send)
            else:
                await self._app(scope, receive, send)

        await record_request(self._web.metrics, self._web.trusted_proxies, "api", scope, receive, send, guarded)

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
        return error_response(
            self._policy.error_format, 429, "rate limit exceeded", headers={"Retry-After": str(retry_after)}
        )

    def _token_refusal(self, headers: Headers) -> JSONResponse | None:
        """The 503 (no token configured) or 401 (wrong or missing token) answer, else None."""
        tokens = self._web._api_tokens()
        if not tokens:
            return error_response(self._policy.error_format, 503, "API disabled: API_TOKENS not configured")
        if not verify_api_token(headers.get("authorization", ""), tokens):
            return error_response(
                self._policy.error_format,
                401,
                "Invalid or missing API token",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return None
