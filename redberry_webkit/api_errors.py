"""The shape of a JSON API's error body, and the policy that decides which paths it applies to."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any, Final

from fastapi import HTTPException
from starlette.responses import JSONResponse
from starlette.types import Scope

_ERROR_TYPES: Final[dict[int, str]] = {
    401: "authentication_error",
    403: "permission_error",
    429: "rate_limit_error",
    503: "service_unavailable",
}


class ApiErrorFormat(Enum):
    """Shape of the JSON error body of an API, and the status that goes with a malformed request."""

    DETAIL = "detail"
    OPENAI = "openai"

    @property
    def malformed_status(self) -> int:
        """Status of a request that cannot be read: 422 for `DETAIL`, 400 for `OPENAI`."""
        return 422 if self is ApiErrorFormat.DETAIL else 400


class ApiError(HTTPException):
    """An HTTP error carrying its own `type`, for a handler that answers with a specific API error."""

    def __init__(self, status: int, type: str, message: str, headers: dict[str, str] | None = None) -> None:
        """Answer `status` with `message` as `detail` and `type`, which only the OPENAI format sends."""
        super().__init__(status_code=status, detail=message, headers=headers)
        self.type = type


def default_error_type(status: int) -> str:
    """The OpenAI error type that goes with `status` when the error carries none of its own."""
    if status in _ERROR_TYPES:
        return _ERROR_TYPES[status]
    return "internal_error" if status >= 500 else "invalid_request_error"


def error_response(
    error_format: ApiErrorFormat,
    status: int,
    message: str,
    *,
    type: str | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """The error body of `error_format` with `status`, `message`, `headers` and the OpenAI `type`."""
    body: dict[str, Any]
    if error_format is ApiErrorFormat.OPENAI:
        body = {"error": {"message": message, "type": type or default_error_type(status)}}
    else:
        body = {"detail": message}
    return JSONResponse(body, status_code=status, headers=headers)


@dataclass(frozen=True)
class ApiErrorPolicy:
    """Where the API error format applies: the declared prefixes and the shape of the body."""

    prefixes: tuple[str, ...]
    error_format: ApiErrorFormat

    def covers(self, scope: Scope) -> bool:
        """Whether the path the router will match is one of the prefixes or lies below it."""
        path: str = scope["path"]
        root: str = scope.get("root_path", "")
        # Same stripping as Starlette's router: behind a root_path the policy must not be skipped.
        if root and (path == root or path.startswith(f"{root}/")):
            path = path[len(root) :]
        return any(path == prefix or path.startswith(f"{prefix}/") for prefix in self.prefixes)
