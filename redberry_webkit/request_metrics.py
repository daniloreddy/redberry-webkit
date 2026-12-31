"""One metrics row per guarded request, refusals included: shared by the API guard and the MCP guard."""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable

import anyio
from starlette.datastructures import Headers
from starlette.types import Message, Receive, Scope, Send

from .auth import client_ip
from .metrics import MetricsRecord, MetricsStore

logger = logging.getLogger(__name__)

GuardedCall = Callable[[str, Receive, Send], Awaitable[None]]
"""A guarded handler: called with the client IP, the receive and the (tracking) send of the request."""


async def record_request(
    metrics: MetricsStore,
    trusted_proxies: set[str],
    kind: str,
    scope: Scope,
    receive: Receive,
    send: Send,
    guarded: GuardedCall,
) -> None:
    """Run `guarded` and record one row for the request when its response ends, or when the call fails.

    `kind` goes to `extra["kind"]` (`api` or `mcp`). The row keeps the client IP, the User-Agent and the path,
    never the Authorization header nor the body. The write is shielded: a cancelled request is still recorded.
    """
    headers = Headers(scope=scope)
    client = scope.get("client")
    ip = client_ip(headers, client[0] if client else "unknown", trusted_proxies)
    extra = {"kind": kind, "client_ip": ip, "user_agent": headers.get("user-agent", ""), "path": scope["path"]}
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
                await metrics.record(entry)
            except Exception:
                logger.warning("%s metrics record failed", kind.upper(), exc_info=True)

    async def tracked_send(message: Message) -> None:
        nonlocal code
        if message["type"] == "http.response.start":
            code = message["status"]
        await send(message)
        if message["type"] == "http.response.body" and not message.get("more_body", False):
            await record()

    try:
        await guarded(ip, receive, tracked_send)
    except Exception:
        code = 500
        raise
    finally:
        await record()
