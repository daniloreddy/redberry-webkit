"""One-call bootstrap for a FastAPI + Jinja2/HTMX dashboard app: the wiring every project used to copy.

Requires the optional extra: ``pip install "redberry-webkit[app]"``.

A project describes itself with an `AppSpec` and calls `create_app`; it gets back a `WebApp` holding the
FastAPI app plus the shared objects (config, auth, metrics, layout, limiter). What `create_app` wires:
.env loading, logging with credential redaction, runtime config (hot reload), dashboard auth (login/logout
routes, `/ui/*` gate), metrics retention purge every 6 hours (`METRICS_RETENTION_DAYS`), `/health`, `/` redirect,
the `/ui/config` page, branding assets, the shared static assets, rate limiting, security headers (nosniff,
X-Frame-Options DENY), the same-origin check for state-changing `/ui` and `/auth/` requests and the
bearer-token dependency for API routes. `run` is the matching CLI entry point.
"""

from __future__ import annotations

import argparse
import asyncio
import http
import inspect
import logging
import os
import re
import sys
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

import uvicorn
from dotenv import load_dotenv
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from limits.storage import MemoryStorage
from limits.strategies import FixedWindowRateLimiter
from markupsafe import Markup
from pydantic import ValidationError
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from starlette.datastructures import FormData
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import RequestResponseEndpoint
from starlette.staticfiles import PathLike
from starlette.types import Scope

from .api_errors import ApiError, ApiErrorFormat, ApiErrorPolicy, default_error_type, error_response
from .auth import AuthFileError, AuthManager, client_ip, is_secure_context, purge_loop
from .auth import verify_api_token as verify_bearer_token
from .body_limit import DEFAULT_MAX_BODY_BYTES, BodyLimitMiddleware
from .config import ConfigManager, EnvFileError
from .env_resolver import resolve_env_path
from .logging_utils import CredentialFilter
from .metrics import MetricsStore
from .origin_check import is_same_origin
from .rate_limit import parse_rate_limit
from .timezone_utils import resolve_timezone
from .web import (
    ASSET_CACHE_CONTROL,
    STATIC_DIR,
    ConfigAction,
    ConfigBanner,
    ConfigField,
    NavItem,
    WebLayout,
    parse_config_clears,
    parse_config_form,
)

logger = logging.getLogger(__name__)

UI_PREFIX = "/ui"
LOGIN_PATHS = frozenset({"/login", "/auth/login", "/auth/logout"})

UI_BYPASS_PREFIXES = (f"{UI_PREFIX}/_assets", f"{UI_PREFIX}/_static")

SKELETON_DEFAULTS: dict[str, str] = {
    "REFRESH_ENABLED": "true",
    "REFRESH_INTERVAL": "5",
    "RATE_LIMIT": "20/minute",
    "API_TOKENS": "",
    "METRICS_RETENTION_DAYS": "30",
}
SKELETON_SECRET_KEYS: frozenset[str] = frozenset({"API_TOKENS", "MCP_AUTH_TOKENS"})

LOGIN_MAX_CONCURRENT = 4
LOGIN_VERIFY_TIMEOUT_S = 10
LOGIN_SLOT_WAIT_S = 2
CONFIG_RELOAD_INTERVAL_S = 5
CONFIG_RELOAD_ERROR_AFTER = 5
METRICS_PURGE_INTERVAL_S = 6 * 3600
REFRESH_INTERVAL_MIN_S = 2
REFRESH_INTERVAL_MAX_S = 3600
TOKEN_TTL_S = 7 * 24 * 3600

_BEARER = HTTPBearer(auto_error=False)
_RATE_LIMIT_RE = re.compile(r"^\d+/(second|minute|hour|day)$")
_LOG_LEVELS: dict[str, int] = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARN": logging.WARNING,
    "ERROR": logging.ERROR,
}


def _boot_port() -> int:
    """PORT from the environment: empty means 8000; a value outside 1..65535 ends the process with one line."""
    raw = os.getenv("PORT", "").strip()
    if not raw:
        return 8000
    try:
        port = int(raw)
    except ValueError:
        port = 0
    if not 1 <= port <= 65535:
        print("invalid env PORT: must be a number between 1 and 65535", file=sys.stderr)
        raise SystemExit(2)
    return port


def _usable_rate_limit(value: str) -> bool:
    """True for `N/unit` with a non-zero N that `parse_rate_limit` accepts."""
    if not _RATE_LIMIT_RE.fullmatch(value):
        return False
    try:
        parse_rate_limit(value)
    except ValueError:
        return False
    return True


class _NoCacheStaticFiles(StaticFiles):
    """StaticFiles that answers with `Cache-Control: no-cache`, so the browser revalidates every request (304 too)."""

    def file_response(
        self,
        full_path: PathLike,
        stat_result: os.stat_result,
        scope: Scope,
        status_code: int = 200,
    ) -> Response:
        response = super().file_response(full_path, stat_result, scope, status_code=status_code)
        response.headers["Cache-Control"] = "no-cache"
        return response


_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
UI_RATE_LIMITED_TEXT = "Troppe richieste, riprova tra poco"


@dataclass
class AppSpec:
    """Everything that differs between projects: the rest of the wiring is identical."""

    name: str
    slug: str
    project_root: Path
    nav_items: Sequence[NavItem]
    config_fields: Sequence[ConfigField]
    config_defaults: dict[str, str] = field(default_factory=dict)
    secret_keys: set[str] = field(default_factory=set)
    extra_head: str = ""
    routers: Sequence[APIRouter] = ()
    validate_config: Callable[[dict[str, str]], str | None] | None = None
    max_body_bytes: int | Callable[[], int] = DEFAULT_MAX_BODY_BYTES
    """Cap on every request body, 413 above it; a callable is read on every request (a config value)."""
    config_action: ConfigAction | None = None
    """Extra button on the config page (its POST route is added by the framework); None = no button."""
    token_ttl_s: int = TOKEN_TTL_S
    """Duration of the login session (JWT and cookie), in seconds; `AppInfo.token_ttl` in the framework."""


def _log_formatter() -> logging.Formatter:
    class UTCFormatter(logging.Formatter):
        """Formatter that outputs UTC timestamps ending with 'Z'."""

        converter = time.gmtime  # type: ignore[assignment]
        default_msec_format = "%s,%03dZ"

    return UTCFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s")


def _setup_logging(log_dir: Path) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    stream_handler = logging.StreamHandler()
    file_handler = RotatingFileHandler(log_dir / "app.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    credential_filter = CredentialFilter()
    formatter = _log_formatter()
    stream_handler.setFormatter(formatter)
    file_handler.setFormatter(formatter)
    stream_handler.addFilter(credential_filter)
    file_handler.addFilter(credential_filter)
    logging.basicConfig(
        level=logging.INFO,
        handlers=[stream_handler, file_handler],
    )


def _read_optional(static_dir: Path, *names: str) -> bytes | None:
    for name in names:
        path = static_dir / name
        if path.is_file():
            return path.read_bytes()
    return None


_REQUEST_PARTS = frozenset({"body", "query", "path", "header", "cookie"})


def validation_detail(errors: Sequence[Any], *, strip_request_part: bool = True) -> str:
    """One `field: reason` string from the first error; pass `strip_request_part=False` for `model_validate` errors."""
    if not errors:
        return "invalid request"
    err = errors[0]
    if err.get("type") == "json_invalid":
        return "invalid JSON body"
    loc = [str(p) for p in err.get("loc", ())]
    if strip_request_part and loc and loc[0] in _REQUEST_PARTS:
        loc = loc[1:]
    field_name = ".".join(loc)
    msg = str(err.get("msg", "invalid value")).removeprefix("Value error, ")
    return f"{field_name}: {msg}" if field_name and err.get("type") != "value_error" else msg


def body_error_detail(exc: Exception) -> str:
    """Error message for a hand-parsed JSON body: the first validation error, else `invalid JSON body`."""
    if isinstance(exc, ValidationError):
        return validation_detail(exc.errors(), strip_request_part=False)
    return "invalid JSON body"


async def read_form(request: Request) -> FormData:
    """The request form; a body Starlette refuses as a 400 is answered 422 `invalid form body` instead."""
    try:
        return await request.form()
    except StarletteHTTPException as exc:
        if exc.status_code != status.HTTP_400_BAD_REQUEST:
            raise
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid form body") from None


def _openai_policy(request: Request) -> ApiErrorPolicy | None:
    """The running app's API error policy when it asks for the OpenAI format and covers the request, else None."""
    policy: ApiErrorPolicy | None = getattr(request.app.state, "webkit_api_errors", None)
    if policy is None or policy.error_format is not ApiErrorFormat.OPENAI or not policy.covers(request.scope):
        return None
    return policy


async def _validation_error_handler(request: Request, exc: Exception) -> Response:
    errors = exc.errors() if isinstance(exc, RequestValidationError) else []
    policy = _openai_policy(request)
    if policy is not None:
        return error_response(policy.error_format, policy.error_format.malformed_status, validation_detail(errors))
    return JSONResponse({"detail": validation_detail(errors)}, status_code=422)


async def _http_error_handler(request: Request, exc: Exception) -> Response:
    # 404/405 with the default Starlette phrase leave as lower-case texts, like the Go and Java ports;
    # any other exception (and any custom detail) is untouched, and the default handler keeps headers (Allow).
    http_exc: StarletteHTTPException
    if (
        isinstance(exc, StarletteHTTPException)
        and exc.status_code in (404, 405)
        and exc.detail == http.HTTPStatus(exc.status_code).phrase
    ):
        http_exc = HTTPException(status_code=exc.status_code, detail=exc.detail.lower(), headers=exc.headers)
    elif isinstance(exc, StarletteHTTPException):
        http_exc = exc
    else:
        return await _unhandled_error_handler(request, exc)
    policy = _openai_policy(request)
    if policy is not None:
        error_type = exc.type if isinstance(exc, ApiError) else default_error_type(http_exc.status_code)
        return error_response(
            policy.error_format, http_exc.status_code, str(http_exc.detail), type=error_type, headers=http_exc.headers
        )
    return await http_exception_handler(request, http_exc)


async def _rate_limit_handler(request: Request, exc: Exception) -> Response:
    detail = exc.detail if isinstance(exc, RateLimitExceeded) else ""
    response = JSONResponse({"detail": f"rate limit exceeded: {detail}"}, status_code=status.HTTP_429_TOO_MANY_REQUESTS)
    view_limit = getattr(request.state, "view_rate_limit", None)
    if view_limit is not None:
        response = request.app.state.limiter._inject_headers(response, view_limit)
    return response


async def _unhandled_error_handler(request: Request, exc: Exception) -> Response:
    # Starlette re-raises the exception after this response is sent, so the server still logs the traceback.
    policy = _openai_policy(request)
    if policy is not None:
        return error_response(policy.error_format, status.HTTP_500_INTERNAL_SERVER_ERROR, "internal server error")
    return JSONResponse({"detail": "internal server error"}, status_code=status.HTTP_500_INTERNAL_SERVER_ERROR)


def _crash_on_task_error(task: asyncio.Task[None]) -> None:
    # A background loop (purge, config reload) must only ever end via .cancel() at shutdown. If it dies
    # from an unhandled exception, asyncio would just log "never retrieved" and keep the process alive
    # with silently broken purging/hot-reload — worse than crashing and letting the supervisor restart.
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.critical("Background task %s died unexpectedly, exiting", task.get_name(), exc_info=exc)
        os._exit(1)


class WebApp:
    """The wired application: `app` plus the shared objects projects use in their own routes."""

    def __init__(self, spec: AppSpec) -> None:
        self.spec = spec
        env_path = resolve_env_path()
        load_dotenv(env_path)
        data_dir = os.getenv("DATA_DIR", "").strip()
        self.data_dir = Path(data_dir) if data_dir else spec.project_root / "data"
        _setup_logging(self.data_dir / "logs")
        logger.info("Using .env=%s", env_path)

        self.host = os.getenv("HOST", "").strip() or "127.0.0.1"
        self.port = _boot_port()
        self.dev = os.getenv("DEV", "false").lower() in ("true", "1", "yes")
        self.trusted_proxies = {ip.strip() for ip in os.getenv("TRUSTED_PROXIES", "127.0.0.1").split(",") if ip.strip()}
        self.force_secure_cookie = os.getenv("AUTH_SECURE_COOKIE", "0").strip().lower() in ("1", "true", "yes")
        self.display_tz = resolve_timezone(os.getenv("TZ", "UTC"))
        self.env_path = env_path
        self._bad_log_level: str | None = None
        self._bad_ui_rate_limit: str | None = None
        self._ui_limiter = FixedWindowRateLimiter(MemoryStorage())
        self.login_max_concurrent = LOGIN_MAX_CONCURRENT
        self.login_verify_timeout_s: float = LOGIN_VERIFY_TIMEOUT_S
        self.login_slot_wait_s: float = LOGIN_SLOT_WAIT_S
        self._login_checks: set[asyncio.Task[bool]] = set()

        # Paths the body cap skips: /mcp by name, and the MCP endpoint's declared path (it has its own cap).
        self.body_limit_exempt: set[str] = {"/mcp"}
        try:
            self.config = ConfigManager(
                defaults={**SKELETON_DEFAULTS, **spec.config_defaults},
                secret_keys=set(SKELETON_SECRET_KEYS) | spec.secret_keys,
                env_path=env_path,
            )
        except EnvFileError as exc:
            print(f"cannot start: {exc}", file=sys.stderr)
            raise SystemExit(1) from None
        self._apply_log_level()
        try:
            self.auth = AuthManager(
                auth_file=self.data_dir / "auth.json",
                cookie_name=f"{spec.slug}_session",
                token_ttl=spec.token_ttl_s,
            )
        except AuthFileError as exc:
            print(f"cannot start: {exc}", file=sys.stderr)
            raise SystemExit(1) from None
        self.metrics = MetricsStore(db_path=self.data_dir / "metrics.db")
        static_dir = spec.project_root / "static"
        self.layout = WebLayout(
            spec.name,
            list(spec.nav_items),
            extra_head=spec.extra_head,
            favicon=_read_optional(static_dir, "favicon.png", "favicon.ico", "favicon.svg"),
            logo=_read_optional(static_dir, "logo.svg", "logo.png"),
        )
        self.limiter = Limiter(key_func=self._rate_limit_key)
        self._background: list[Callable[[], Coroutine[Any, Any, None]]] = []
        self._startup: list[Callable[[], Awaitable[None] | None]] = []
        self._shutdown: list[Callable[[], Awaitable[None] | None]] = []
        self._login_semaphore = asyncio.Semaphore(self.login_max_concurrent)

        self.app = FastAPI(
            title=spec.name,
            lifespan=self._lifespan,
            docs_url="/docs" if self.dev else None,
            redoc_url="/redoc" if self.dev else None,
            openapi_url="/openapi.json" if self.dev else None,
        )
        self.app.state.limiter = self.limiter
        self.set_api_errors(None)
        # Every error leaves as {"detail": "<message>"}: FastAPI's own shape, extended to 404, 405, 422, 429 and 500.
        self.app.add_exception_handler(RequestValidationError, _validation_error_handler)
        self.app.add_exception_handler(StarletteHTTPException, _http_error_handler)
        self.app.add_exception_handler(RateLimitExceeded, _rate_limit_handler)
        self.app.add_exception_handler(Exception, _unhandled_error_handler)
        # Registered first = innermost: the 413 it raises reaches the exception handlers above.
        self.app.add_middleware(BodyLimitMiddleware, limit=self._max_body_bytes, exempt=self.body_limit_exempt)
        self.app.add_middleware(SlowAPIMiddleware)
        self.app.middleware("http")(self._auth_gate)
        self.app.middleware("http")(self._origin_gate)
        # Registered last = outermost: also covers the gate's redirects and the static mounts.
        self.app.middleware("http")(self._security_headers)
        self.app.include_router(self._build_router())
        for router in spec.routers:
            self.app.include_router(router)
        self.app.mount(f"{UI_PREFIX}/_assets", _NoCacheStaticFiles(directory=STATIC_DIR), name="webkit-assets")
        self.app.mount(f"{UI_PREFIX}/_static", _NoCacheStaticFiles(directory=static_dir), name="static")

    # --- shared helpers -------------------------------------------------------------------------

    def _client_ip(self, request: Request) -> str:
        host = request.client.host if request.client else "unknown"
        return client_ip(request.headers, host, self.trusted_proxies)

    def _cookie_secure(self, request: Request) -> bool:
        """Secure flag of the session cookie: forced, or HTTPS per X-Forwarded-Proto from a trusted proxy."""
        peer = request.client.host if request.client else "unknown"
        return self.force_secure_cookie or is_secure_context(
            request.headers, peer, self.trusted_proxies, request.url.scheme == "https"
        )

    def _rate_limit_key(self, request: Request) -> str:
        return self._client_ip(request)

    def set_api_errors(self, policy: ApiErrorPolicy | None) -> None:
        """Set the API error policy: the exception handlers read it as `request.app.state.webkit_api_errors`."""
        self.api_errors: ApiErrorPolicy | None = policy
        self.app.state.webkit_api_errors = policy

    def _max_body_bytes(self) -> int:
        cap = self.spec.max_body_bytes
        return cap() if callable(cap) else cap

    def _check_rate_limit(self, request: Request) -> None:
        """Apply the route's own `limiter.limit` now; the decorator then sees it as done and does not count twice."""
        if getattr(request.state, "_rate_limiting_complete", False):
            return
        self.limiter._check_request_limit(request, request.scope["endpoint"], False)
        request.state._rate_limiting_complete = True

    def setting(self, key: str) -> str:
        """The stored value of `key`, or its declared default when the .env holds it blank ("" if none)."""
        return self.config.get(key, "").strip() or self.spec.config_defaults.get(key, "")

    def _apply_log_level(self) -> None:
        """Set the root logger to `LOG_LEVEL`; an invalid value is warned once and keeps the current level."""
        raw = self.setting("LOG_LEVEL").upper()
        if not raw:
            return
        level = _LOG_LEVELS.get(raw)
        if level is None:
            if raw != self._bad_log_level:
                self._bad_log_level = raw
                logger.warning("invalid LOG_LEVEL %r, keeping the current level", raw)
            return
        root = logging.getLogger()
        if root.level != level:
            root.setLevel(level)
            logger.info("log level set to %s", raw)

    def _ui_rate_refusal(self, request: Request) -> Response | None:
        """The 429 answer when the client is over `UI_RATE_LIMIT` on a POST-like action; blank = default, bad = none."""
        if request.method in _SAFE_METHODS:
            return None
        raw = self.setting("UI_RATE_LIMIT")
        if not raw:
            return None
        try:
            item = parse_rate_limit(raw)
        except ValueError:
            if raw != self._bad_ui_rate_limit:
                self._bad_ui_rate_limit = raw
                logger.warning("UI_RATE_LIMIT %r is not parseable; the UI is not rate limited", raw)
            return None
        ip = self._client_ip(request)
        if self._ui_limiter.hit(item, ip):
            return None
        reset = self._ui_limiter.get_window_stats(item, ip).reset_time
        retry_after = max(1, int(reset - time.time()) + 1)
        return PlainTextResponse(UI_RATE_LIMITED_TEXT, status_code=429, headers={"Retry-After": str(retry_after)})

    def _api_tokens(self) -> set[str]:
        """The configured API tokens (comma-split, stripped); empty when API_TOKENS holds no valid token."""
        raw = self.config.get("API_TOKENS", "")
        return {t.strip() for t in raw.split(",") if t.strip()}

    async def verify_api_token(
        self,
        request: Request,
        credentials: HTTPAuthorizationCredentials | None = Depends(_BEARER),  # noqa: B008 - FastAPI dependency marker
    ) -> str | None:
        """Depends() for routes outside /ui that need a bearer token; 503 while API_TOKENS has no valid token.

        The route's rate limit is checked first: a flood with a wrong token gets 429, not an endless 401.
        """
        self._check_rate_limit(request)
        tokens = self._api_tokens()
        if not tokens:
            logger.error("API_TOKENS has no valid token; refusing API request")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="API disabled: API_TOKENS not configured",
            )
        header = f"Bearer {credentials.credentials}" if credentials else ""
        if not verify_bearer_token(header, tokens):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing API token",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return credentials.credentials if credentials else None

    def open_api_banner(self, scope: str) -> Markup:
        """Warning shown while the API is closed because no token is configured."""
        if self._api_tokens():
            return Markup("")
        return Markup(
            '<div class="wk-banner warn"><code>API_TOKENS</code> non configurato: API chiuse, ogni chiamata '
            'riceve 503 (<code>{}</code>). Imposta almeno un token in <a href="/ui/config">Impostazioni</a>.</div>'
        ).format(scope)

    # --- lifecycle ------------------------------------------------------------------------------

    def add_background(self, factory: Callable[[], Coroutine[Any, Any, None]]) -> None:
        """Run ``factory()`` as a task for the app's lifetime (started in the lifespan, cancelled at shutdown).

        The coroutine should loop forever; one that raises ends the process like the built-in loops (a silent dead
        collector is worse than a restart under the supervisor).
        """
        self._background.append(factory)

    def add_startup(self, hook: Callable[[], Awaitable[None] | None]) -> None:
        """Run ``hook()`` once in the lifespan, before the background tasks (sync or async, in registration order).

        For initialization that must fail fast at boot (DB schema, migrations, required directories): an exception
        aborts the startup instead of surfacing on the first request.
        """
        self._startup.append(hook)

    def add_shutdown(self, hook: Callable[[], Awaitable[None] | None]) -> None:
        """Run ``hook()`` once at shutdown, after the background tasks are cancelled (sync or async, reverse order).

        The counterpart of `add_startup` for resources that need an orderly close (pollers, client sessions). An
        exception is logged and does not stop the remaining hooks. Runs only if the startup completed.
        """
        self._shutdown.append(hook)

    async def _config_reload_loop(self, interval_s: float) -> None:
        failures = 0
        while True:
            await asyncio.sleep(interval_s)
            try:
                self.config.reload_if_stale()
            except Exception:
                # A transient .env read error must not end this loop (it would crash the server via
                # _crash_on_task_error, and a restart cannot fix an unreadable .env): keep the last-known
                # values and retry on the next poll, escalating once so a persistent failure is visible.
                failures += 1
                if failures == CONFIG_RELOAD_ERROR_AFTER:
                    logger.error(
                        "config reload failed %d times in a row, still serving last-known values",
                        failures,
                        exc_info=True,
                    )
                else:
                    logger.warning("config reload failed, retrying on next poll", exc_info=True)
                continue
            if failures >= CONFIG_RELOAD_ERROR_AFTER:
                logger.info("config reload recovered after %d failures", failures)
            failures = 0
            self._apply_log_level()

    async def _metrics_purge_loop(self, interval_s: float) -> None:
        # Purge first, then sleep: an app restarted more often than interval_s still bounds its metrics.db.
        while True:
            days = max(1, self.config.get_int("METRICS_RETENTION_DAYS", 30))
            try:
                await self.metrics.purge_old(days)
            except Exception:
                # A locked/busy metrics.db must not end this loop (_crash_on_task_error would exit the server).
                logger.warning("metrics purge failed, retrying next cycle", exc_info=True)
            await asyncio.sleep(interval_s)

    @asynccontextmanager
    async def _lifespan(self, app: FastAPI) -> AsyncIterator[None]:
        await self.metrics.init_db()
        for hook in self._startup:
            result = hook()
            if inspect.isawaitable(result):
                await result
        purge_task = asyncio.create_task(purge_loop(self.auth))
        purge_task.add_done_callback(_crash_on_task_error)
        config_task = asyncio.create_task(self._config_reload_loop(CONFIG_RELOAD_INTERVAL_S))
        config_task.add_done_callback(_crash_on_task_error)
        metrics_task = asyncio.create_task(self._metrics_purge_loop(METRICS_PURGE_INTERVAL_S))
        metrics_task.add_done_callback(_crash_on_task_error)
        extra = [asyncio.create_task(factory()) for factory in self._background]
        for task in extra:
            task.add_done_callback(_crash_on_task_error)
        try:
            yield
        finally:
            for task in (purge_task, config_task, metrics_task, *extra):
                task.cancel()
            for hook in reversed(self._shutdown):
                try:
                    result = hook()
                    if inspect.isawaitable(result):
                        await result
                except Exception:
                    # Best effort: one failing close must not skip the others.
                    logger.exception("shutdown hook %s failed", getattr(hook, "__qualname__", hook))

    async def _auth_gate(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path
        if path in LOGIN_PATHS or any(path.startswith(p) for p in UI_BYPASS_PREFIXES):
            return await call_next(request)
        if path == UI_PREFIX or path.startswith(UI_PREFIX + "/"):
            if self.auth.verify_token(request.cookies.get(self.auth.cookie_name, "")):
                refusal = self._ui_rate_refusal(request)
                if refusal is not None:
                    return refusal
                return await call_next(request)
            if request.headers.get("HX-Request") == "true":
                # htmx swap: a 302 would fetch /login and inject it inside the fragment;
                # HX-Redirect makes htmx leave the page instead.
                return Response(status_code=200, headers={"HX-Redirect": "/login"})
            return RedirectResponse(url="/login", status_code=302)
        return await call_next(request)

    async def _origin_gate(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path
        guarded = path == UI_PREFIX or path.startswith((UI_PREFIX + "/", "/auth/"))
        peer = request.client.host if request.client else "unknown"
        if guarded and not is_same_origin(request.method, request.headers, peer, self.trusted_proxies):
            logger.warning(
                "Cross-origin request refused: %s %s from %s", request.method, path, self._client_ip(request)
            )
            return JSONResponse(
                {"detail": "Richiesta rifiutata: origine non valida"}, status_code=status.HTTP_403_FORBIDDEN
            )
        return await call_next(request)

    async def _security_headers(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        # setdefault: a project route that needs a different policy sets its own header and keeps it.
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        return response

    # --- routes ---------------------------------------------------------------------------------

    def _asset_response(self, name: str) -> Response:
        asset = self.layout.asset(name)
        if asset is None:
            return Response(status_code=404)
        data, content_type = asset
        return Response(data, media_type=content_type, headers={"Cache-Control": ASSET_CACHE_CONTROL})

    def _render_config(
        self,
        banner: str = "",
        *,
        ok: bool = True,
        status_code: int = 200,
        banners: Sequence[ConfigBanner] = (),
    ) -> HTMLResponse:
        html = self.layout.render_config(
            list(self.spec.config_fields),
            self.config.get_public(),
            banner=banner,
            banner_ok=ok,
            banners=banners,
            action=self.spec.config_action,
        )
        return HTMLResponse(html, status_code=status_code)

    def _validate_config(self, updates: dict[str, str]) -> str | None:
        if "REFRESH_INTERVAL" in updates and not (
            REFRESH_INTERVAL_MIN_S <= int(updates["REFRESH_INTERVAL"]) <= REFRESH_INTERVAL_MAX_S
        ):
            # An HTML min=/max= attributes only constrain normal UI use, not a crafted POST.
            return (
                f"Intervallo auto-refresh non valido (da {REFRESH_INTERVAL_MIN_S} a {REFRESH_INTERVAL_MAX_S} secondi)"
            )
        if "METRICS_RETENTION_DAYS" in updates and int(updates["METRICS_RETENTION_DAYS"]) < 1:
            return "Retention metriche non valida (minimo 1 giorno)"
        for key in ("RATE_LIMIT", "UI_RATE_LIMIT", "MCP_RATE_LIMIT"):
            value = updates.get(key, "").strip()
            if key in updates and value and not _usable_rate_limit(value):
                return "Rate limit non valido (formato atteso: 20/minute)"
        if self.spec.validate_config is not None:
            return self.spec.validate_config(updates)
        return None

    def _build_router(self) -> APIRouter:
        router = APIRouter()

        @router.get("/health")
        async def health() -> dict[str, str]:
            return {"status": "ok"}

        @router.get("/")
        async def root() -> RedirectResponse:
            return RedirectResponse(url=f"{UI_PREFIX}/")

        @router.get("/login", response_class=HTMLResponse)
        async def login_page(error: str = "") -> str:
            return self.layout.render_login(error)

        @router.post("/auth/login")
        async def auth_login(request: Request) -> RedirectResponse:
            form = await read_form(request)
            value = form.get("password")
            return await self._login(request, value if isinstance(value, str) else "")

        @router.post("/auth/logout")
        async def auth_logout(request: Request) -> RedirectResponse:
            response = RedirectResponse(url="/login", status_code=303)
            response.delete_cookie(
                self.auth.cookie_name,
                httponly=True,
                samesite="strict",
                secure=self._cookie_secure(request),
            )
            return response

        # Explicit routes, not a wildcard: they win over the /ui/_assets StaticFiles mount and must not
        # shadow app.css. Both are gate-exempt through the /ui/_assets prefix.
        @router.get(f"{UI_PREFIX}/_assets/favicon")
        async def favicon() -> Response:
            return self._asset_response("favicon")

        @router.get(f"{UI_PREFIX}/_assets/logo")
        async def logo() -> Response:
            return self._asset_response("logo")

        @router.get(f"{UI_PREFIX}/config", response_class=HTMLResponse)
        async def config_page(result: str = "") -> HTMLResponse:
            return self._render_config("Configurazione salvata" if result == "ok" else "")

        @router.post(f"{UI_PREFIX}/config", response_model=None)
        async def config_save(request: Request) -> HTMLResponse | RedirectResponse:
            form = {k: v for k, v in (await read_form(request)).items() if isinstance(v, str)}
            fields = list(self.spec.config_fields)
            updates, error = parse_config_form(fields, form)
            clears = parse_config_clears(fields, form)
            problem = error or _clear_conflict(fields, updates, clears) or self._validate_config(updates)
            if problem:
                return self._render_config(problem, ok=False, status_code=422)
            try:
                self.config.save(updates, clears)
            except OSError:
                logger.error("could not write %s, settings not saved", self.env_path, exc_info=True)
                message = f"Impostazioni non salvate: {self.env_path.name} non è scrivibile (vedi log)"
                return self._render_config(message, ok=False, status_code=409)
            self._apply_log_level()
            return RedirectResponse(url=f"{UI_PREFIX}/config?result=ok", status_code=303)

        return router

    async def _login(self, request: Request, password: str) -> RedirectResponse:
        ip = self._client_ip(request)
        auth = self.auth
        if not auth.has_password():
            return RedirectResponse(url="/login?error=nopassword", status_code=303)
        if auth.is_ip_blocked(ip):
            return RedirectResponse(url="/login?error=blocked", status_code=303)
        if auth.is_global_limited():
            # Cross-IP volume is logged, never used to block: a hard global lockout lets one attacker lock
            # out every legitimate admin login. Per-IP blocking above is the real defense.
            logger.warning("elevated login attempt volume across IPs; latest attempt from ip=%s", ip)

        # scrypt (N=131072) takes ~150-250ms and ~128MB. The semaphore slot follows the thread (not the
        # request) because a timeout must not free the slot while the thread keeps running — that would
        # allow more than `login_max_concurrent` hashes to run at once. The slot is only released when
        # the verification task actually ends.
        try:
            await asyncio.wait_for(self._login_semaphore.acquire(), timeout=self.login_slot_wait_s)
        except TimeoutError:
            logger.warning("login slot wait timed out for ip=%s; request refused", ip)
            return RedirectResponse(url="/login?error=limited", status_code=303)

        # Queued attempts may have blocked this IP while they waited.
        if auth.is_ip_blocked(ip):
            self._login_semaphore.release()
            return RedirectResponse(url="/login?error=blocked", status_code=303)

        check = asyncio.create_task(asyncio.to_thread(auth.verify_password, password))
        self._login_checks.add(check)
        check.add_done_callback(self._login_check_done)
        try:
            success = await asyncio.wait_for(asyncio.shield(check), timeout=self.login_verify_timeout_s)
        except TimeoutError:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Login temporarily unavailable"
            ) from None
        auth.record_attempt(ip, success=success)
        if not success:
            return RedirectResponse(url="/login?error=invalid", status_code=303)

        response = RedirectResponse(url=f"{UI_PREFIX}/", status_code=303)
        response.set_cookie(
            auth.cookie_name,
            auth.create_token(),
            httponly=True,
            samesite="strict",
            secure=self._cookie_secure(request),
            max_age=auth.token_ttl,
        )
        return response

    def _login_check_done(self, check: asyncio.Task[bool]) -> None:
        self._login_checks.discard(check)
        self._login_semaphore.release()
        if not check.cancelled():
            check.exception()  # mark it as retrieved: an abandoned check must not log a warning


def create_app(spec: AppSpec) -> WebApp:
    """Build the shared wiring for `spec`; see the module docstring for what it covers."""
    return WebApp(spec)


def run(import_string: str, web: WebApp) -> None:
    """CLI entry point: `--host`, `--port`, `--dev` (uvicorn reload), `--env-file` (read by resolve_env_path)."""
    parser = argparse.ArgumentParser(description=f"{web.spec.name} — FastAPI + Jinja2/HTMX web app")
    parser.add_argument("--port", type=int, default=web.port)
    parser.add_argument("--host", type=str, default=web.host)
    parser.add_argument("--dev", action=argparse.BooleanOptionalAction, default=web.dev)
    parser.add_argument("--env-file", type=str, default=None)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be a number between 1 and 65535")
    if not args.host.strip():
        parser.error("--host must not be blank")
    root = web.spec.project_root
    uvicorn.run(
        import_string,
        host=args.host,
        port=args.port,
        reload=args.dev,
        # Reload must not watch data/ (logs, sqlite, auth.json): the app writes there continuously, and
        # watching it makes every log line trigger a reload that logs again, forever.
        reload_dirs=[str(root / "app"), str(root / "static")] if args.dev else None,
        loop="asyncio",
        # webkit reads the forwarded headers itself, from TRUSTED_PROXIES only. uvicorn's proxy_headers
        # (on by default) would replace the peer address with X-Forwarded-For's before webkit sees it,
        # breaking the "is the peer a trusted proxy" test behind nginx.
        proxy_headers=False,
    )


def _clear_conflict(fields: Sequence[ConfigField], updates: dict[str, str], clears: list[str]) -> str:
    """Return an error when a password field has both a new value and a ticked remove checkbox, else ""."""
    labels = [f.label for f in fields if f.key in clears and f.key in updates]
    if not labels:
        return ""
    return f'{", ".join(labels)}: scrivi un valore nuovo oppure spunta "Rimuovi il valore attuale", non entrambi'
