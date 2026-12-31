"""ASGI middleware that caps the request body of a FastAPI app (needs the `app` extra)."""

from __future__ import annotations

from collections.abc import Callable, Set

from fastapi import HTTPException
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

DEFAULT_MAX_BODY_BYTES = 4 << 20


class BodyLimitMiddleware:
    """Answers 413 when a route reads a body over the limit, declared (Content-Length) or actual (chunked).

    The error is raised where the body is read, so it leaves through the app's own exception handlers and a request
    refused earlier (429, 401) keeps its status. `limit` is read on every request. Paths in `exempt` are not capped;
    the set is read on every request, so a path added after the middleware is built takes effect.
    """

    def __init__(self, app: ASGIApp, limit: Callable[[], int], exempt: Set[str] = frozenset()) -> None:
        self._app = app
        self._limit = limit
        self._exempt = exempt

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in self._exempt:
            await self._app(scope, receive, send)
            return
        limit = self._limit()
        declared = Headers(scope=scope).get("content-length", "")
        too_large = declared.isdecimal() and int(declared) > limit
        received = 0

        async def capped_receive() -> Message:
            nonlocal received
            if not too_large:
                message = await receive()
                received += len(message.get("body", b""))
                if received <= limit:
                    return message
            raise HTTPException(413, "request body too large")

        await self._app(scope, capped_receive, send)
