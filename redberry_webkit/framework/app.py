"""The framework layer that turns a `WebkitApp` declaration into a running FastAPI app."""

from __future__ import annotations

import logging
import sys
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from fastapi import APIRouter, Request, Response
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware import Middleware
from starlette.responses import HTMLResponse
from starlette.routing import Route
from starlette.types import ASGIApp

from ..api_errors import ApiErrorPolicy
from ..body_limit import DEFAULT_MAX_BODY_BYTES
from ..bootstrap import AppSpec, WebApp
from ..bootstrap import run as _bootstrap_run
from ..components import ui
from ..components.base import check_text, join
from ..components.structure import BannerKind
from ..config import ConfigManager
from ..metrics import MetricsStore
from ..web import ConfigAction, ConfigBanner, NavItem
from ..web import icon as _icon
from .api import ApiGuard, ApiInfo
from .api_token import COMMAND as _TOKEN_COMMAND
from .api_token import generate_token_command
from .app_css import validate_app_css
from .custom import CustomComponent, load_custom
from .declarations import AppInfo, ConfigKey, config_fields, defaults, resolve_keys, secret_keys
from .mcp_info import McpInfo, check_declared_path
from .notify_info import NotifyInfo
from .pages import UI_PREFIX, Page, PageHandler, PageRequest, PageResponse
from .password import COMMAND as _PASSWORD_COMMAND
from .password import set_password_command
from .source_check import source_violations

if TYPE_CHECKING:
    from zoneinfo import ZoneInfo

    from ..notify import Dispatcher

_CONFIG_ROUTE: Final = f"{UI_PREFIX}/config"
_RESERVED_PREFIX: Final = f"{UI_PREFIX}/_"
_CSS_HREF: Final = f"{UI_PREFIX}/_static/app.css"
_SETTINGS_LABEL: Final = "Impostazioni"
_NOTIFY_TEST_PATH: Final = f"{_CONFIG_ROUTE}/notify-test"
_NOTIFY_TEST_LABEL: Final = "Invia notifica di prova"
_NOTIFY_TEST_SUBJECT: Final = "Notifica di prova"
_NO_CHANNELS: Final = "Nessun canale configurato"
_TOO_LARGE_TEXT: Final = "Richiesta troppo grande"
_INVALID_FORM_TEXT: Final = "Richiesta non valida"
_INTERNAL_ERROR_TEXT: Final = "Errore interno"

logger = logging.getLogger(__name__)


class WebkitApp(ABC):
    """What an app declares: `info`, `config` keys, JSON `api`, `mcp` endpoint and pages (`register`)."""

    @abstractmethod
    def info(self) -> AppInfo:
        """The app's identity: name, slug, project root, footer text and language."""

    @abstractmethod
    def register(self, ctx: AppContext) -> None:
        """Declare pages, background loops and lifecycle hooks; called once, at build time."""

    def config(self) -> Sequence[ConfigKey]:
        """The config keys the app declares; empty by default."""
        return ()

    def api(self) -> ApiInfo | None:
        """The JSON API the app declares; None (no API) by default."""
        return None

    def mcp(self) -> McpInfo | None:
        """The MCP endpoint the app declares, served at `/mcp`; None (no MCP) by default."""
        return None

    def notifications(self) -> NotifyInfo | None:
        """The notification channels the app declares (Telegram, email); None (no notifications) by default."""
        return None

    def custom(self) -> Sequence[CustomComponent]:
        """The custom components the app declares; empty by default.

        Each needs the owner's approval and a written `reason`; `build` checks the names, the flags
        and the `static/custom/` files at startup, before the engine exists.
        """
        return ()


class AppContext:
    """What the app can do while it registers: read config, metrics, timezone and data directory,
    declare pages, start background loops and hook the lifecycle.

    After `register` returns, every method that registers something raises `RuntimeError`. It
    never exposes the `WebApp` or the FastAPI app.
    """

    def __init__(
        self, web: WebApp, app_name: str, api: ApiInfo | None = None, notifier: Dispatcher | None = None
    ) -> None:
        """Build a context; library-internal, `build()` creates it and closes it after `register`."""
        self._web = web
        self._app_name = app_name
        self._pages: list[Page] = []
        self._api = api
        self._api_registered = False
        self._notifier = notifier
        self._open = True

    @property
    def config(self) -> ConfigManager:
        """The config manager: hot-reloaded values and the declared defaults."""
        return self._web.config

    @property
    def metrics(self) -> MetricsStore:
        """The request metrics store."""
        return self._web.metrics

    @property
    def timezone(self) -> ZoneInfo:
        """The zone for displaying timestamps (boot-time `TZ`)."""
        return self._web.display_tz

    @property
    def data_dir(self) -> Path:
        """The state directory."""
        return self._web.data_dir

    @property
    def app_name(self) -> str:
        """The application name, as declared in `AppInfo.name`."""
        return self._app_name

    @property
    def notifier(self) -> Dispatcher:
        """The notifier: sends to every complete channel, reading the config on every call.

        Usable after `register` too (background loops, handlers). Raises RuntimeError when the app
        declares no notifications (`WebkitApp.notifications()` returns None).
        """
        if self._notifier is None:
            raise RuntimeError(
                "no notifications declared: WebkitApp.notifications() returns None, declare a NotifyInfo"
            )
        return self._notifier

    def page(self, path: str, title: str, icon: str, handler: PageHandler) -> Page:
        """Declare a page behind the login, with its menu entry.

        `path` starts with `/` (`/` is the home); served at `/ui` + path. `icon` is a name
        accepted by `redberry_webkit.web.icon` (an unknown name is a `ValueError`). Returns the
        page, to chain its secondary routes.
        """
        self._require_open()
        title = check_text("page title", title)
        if not str(_icon(icon)):
            raise ValueError(f"unknown icon: {icon!r}")
        page = Page(self, path, title, icon, handler)
        self._pages.append(page)
        return page

    def api(self, router: APIRouter) -> None:
        """Serve the routes of `router` under every declared API prefix, behind metrics, rate limit and token.

        Raises RuntimeError when the app declares no API (`WebkitApp.api()` returns None).
        """
        self._require_open()
        if self._api is None:
            raise RuntimeError("no API declared: WebkitApp.api() returns None, declare an ApiInfo first")
        for prefix in self._api.prefixes:
            self._web.app.include_router(router, prefix=prefix)
        self._api_registered = True

    def background(self, factory: Callable[[], Coroutine[Any, Any, None]]) -> None:
        """Run `factory()` as a task for the app's lifetime (started at startup, cancelled at shutdown)."""
        self._require_open()
        self._web.add_background(factory)

    def on_startup(self, hook: Callable[[], Awaitable[None] | None]) -> None:
        """Run `hook()` once at startup, before the background tasks (fail-fast initialization)."""
        self._require_open()
        self._web.add_startup(hook)

    def on_shutdown(self, hook: Callable[[], Awaitable[None] | None]) -> None:
        """Run `hook()` once at shutdown, after the background tasks are cancelled (orderly close)."""
        self._require_open()
        self._web.add_shutdown(hook)

    def _require_open(self) -> None:
        """Raise once `register` has returned: nothing may register after that point."""
        if not self._open:
            raise RuntimeError("registration is closed")

    def _close(self) -> None:
        """Close the registration window; library-internal, `build()` calls it."""
        self._open = False


@dataclass(frozen=True)
class _ResolvedRoute:
    """A route ready to register: effective path, owning page, handler."""

    method: str
    path: str
    page: Page
    handler: PageHandler


class RunningApp:
    """The built app: its ASGI entry point, the page hrefs and a session cookie for tests."""

    def __init__(self, web: WebApp, pages: Sequence[Page], custom_components: Sequence[CustomComponent] = ()) -> None:
        """Build from the wired engine and the declared pages; library-internal, `build()` returns it."""
        self._web = web
        self._pages = list(pages)
        self._custom = list(custom_components)

    @property
    def asgi(self) -> ASGIApp:
        """The ASGI application: `run(running, "pkg.main:asgi")` serves it with uvicorn."""
        return self._web.app

    def page_hrefs(self) -> list[str]:
        """The public URL of every declared page, in order, then the settings page."""
        return [page.href for page in self._pages] + [_CONFIG_ROUTE]

    @property
    def custom_components(self) -> tuple[CustomComponent, ...]:
        """The declared custom components, in declaration order: what the UI audit accepts classes/scripts of."""
        return tuple(self._custom)

    def session_cookie(self) -> dict[str, str]:
        """A valid session cookie as `{name: token}`: for tests, to skip the login form."""
        return {self._web.auth.cookie_name: self._web.auth.create_token()}


def build(app: WebkitApp) -> RunningApp:
    """Validate the declaration, wire the engine, register the pages' routes and set the nav.

    The app's Python source is checked first: an import that goes around the framework (`source_check`)
    refuses the start with every violation, one per line. Every other validation that does not need
    the `WebApp` (identity, config keys, `static/`, `app.css`, custom components) runs before the
    engine is created, so a refusal opens no port. The nav is the pages in declaration order, then
    `Impostazioni` at `/ui/config`.
    """
    info = app.info()
    violations = source_violations(info.project_root)
    if violations:
        raise ValueError("\n".join(violations))
    api = app.api()
    mcp = app.mcp()
    notify_info = app.notifications()
    if mcp is not None and api is not None:
        for prefix in api.prefixes:
            check_declared_path(mcp.path, prefix)
    keys = resolve_keys(
        app.config(),
        api_rate_limit=api.rate_limit if api else None,
        api_scope=api.prefix_pattern if api else "",
        mcp=mcp is not None,
        mcp_path=mcp.path if mcp else "/mcp",
        mcp_rate_limit=mcp.rate_limit if mcp else "60/minute",
        mcp_max_concurrent=mcp.max_concurrent if mcp else 8,
        notifications=notify_info is not None,
    )
    custom = list(app.custom())
    static_dir = info.project_root / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    app_css = static_dir / "app.css"
    has_css = app_css.is_file()
    if has_css:
        validate_app_css(app_css.read_text(encoding="utf-8"))
    head = f'<link rel="stylesheet" href="{_CSS_HREF}">' if has_css else ""
    head += str(load_custom(custom, static_dir))
    spec = AppSpec(
        name=info.name,
        slug=info.slug,
        project_root=info.project_root,
        nav_items=(),
        config_fields=config_fields(keys),
        config_defaults=defaults(keys),
        secret_keys=secret_keys(keys),
        extra_head=head,
        max_body_bytes=api.max_body_bytes if api else DEFAULT_MAX_BODY_BYTES,
        config_action=ConfigAction(_NOTIFY_TEST_LABEL, _NOTIFY_TEST_PATH) if notify_info is not None else None,
        token_ttl_s=int(info.token_ttl.total_seconds()),
    )
    web = WebApp(spec)
    policy = ApiErrorPolicy(prefixes=api.prefixes, error_format=api.error_format) if api is not None else None
    if policy is not None:
        web.set_api_errors(policy)
    notifier = _build_notifier(web, notify_info) if notify_info is not None else None
    ctx = AppContext(web, info.name, api, notifier)
    app.register(ctx)
    ctx._close()
    if policy is not None:
        if not ctx._api_registered:
            raise ValueError("an API is declared but no router is registered: call ctx.api(router) in register")
        # Appended = innermost: the security headers and the body cap still apply around it.
        web.app.user_middleware.append(Middleware(ApiGuard, web=web, policy=policy))
    routes = _resolve_routes(ctx._pages)
    for route in routes:
        web.app.router.routes.append(
            Route(
                route.path,
                endpoint=_make_endpoint(route, web, api.prefix_pattern if api is not None else None),
                methods=[route.method],
            )
        )
    if notifier is not None:
        # Behind the same gates as every /ui POST: login, origin check, UI rate limit.
        web.app.router.routes.append(
            Route(_NOTIFY_TEST_PATH, endpoint=_make_notify_test(web, notifier, info.name), methods=["POST"])
        )
    if mcp is not None:
        # Imported here: the extra is optional, and `resolve_keys` has already checked it is installed.
        from ..mcp import mount_mcp

        # After `register`: the MCP lifespan wraps the app's final one.
        mount_mcp(
            web,
            mcp.build_server,
            max_request_body_size=mcp.max_request_body_size,
            path=mcp.path,
            rate_limit=mcp.rate_limit,
            max_concurrent=mcp.max_concurrent,
        )
    web.layout.nav_items = [NavItem(page.title, page.href, _icon(page.icon)) for page in ctx._pages]
    web.layout.nav_items.append(NavItem(_SETTINGS_LABEL, _CONFIG_ROUTE, _icon("sliders")))
    web.layout.footer_right = info.footer_right
    web.layout.lang = info.lang
    return RunningApp(web, ctx._pages, custom)


def run(running: RunningApp, import_string: str) -> None:
    """Serve `running` with uvicorn (`--host`, `--port`, `--dev`, `--env-file`).

    `import_string` names the ASGI app to serve, e.g. `"app.main:asgi"` where `asgi = running.asgi`.

    When the first argument is `set-password` (`python -m app set-password [--env-file PATH]`) the dashboard
    password is set instead, and when it is `generate-token` a random API token is printed instead: no server
    is started in either case.
    """
    if sys.argv[1:2] == [_PASSWORD_COMMAND]:
        set_password_command(running._web.auth, sys.argv[2:])
        return
    if sys.argv[1:2] == [_TOKEN_COMMAND]:
        generate_token_command(sys.argv[2:])
        return
    _bootstrap_run(import_string, running._web)


def _make_endpoint(
    route: _ResolvedRoute, web: WebApp, api_scope: str | None
) -> Callable[[Request], Coroutine[Any, Any, Response]]:
    """Build the Starlette endpoint of a route: call the handler, answer a failed one with the error page.

    A refused body (413) and a malformed form (422 `invalid form body`) get their own page; any other
    exception is logged and answered with the generic 500 page, so the detail never reaches the browser.
    """
    page = route.page
    handler = route.handler

    async def endpoint(request: Request) -> Response:
        try:
            result = await handler(PageRequest(request, page, web, api_scope=api_scope))
            if not isinstance(result, PageResponse):
                raise TypeError(f"page handler must return a PageResponse, got {type(result).__name__}")
        except StarletteHTTPException as exc:
            if exc.status_code == 413:
                return _error_page(web, page, 413, _TOO_LARGE_TEXT, exc.headers)
            if exc.status_code == 422 and exc.detail == "invalid form body":
                return _error_page(web, page, 422, _INVALID_FORM_TEXT, exc.headers)
            raise
        except Exception:
            logger.exception("request failed: %s %s", request.method, request.url.path)
            return _error_page(web, page, 500, _INTERNAL_ERROR_TEXT)
        return result.response

    return endpoint


def _error_page(
    web: WebApp, page: Page, status: int, message: str, headers: Mapping[str, str] | None = None
) -> Response:
    """Answer with the generic error page of the owning page: a fixed text, never the exception's detail."""
    body = join("error page", [ui.banner(BannerKind.ERR, message)])
    return HTMLResponse(web.layout.render_page(message, page.title, body), status_code=status, headers=headers)


def _build_notifier(web: WebApp, info: NotifyInfo) -> Dispatcher:
    """The notifier over the live config; imported here because the `notify` extra is checked by `resolve_keys`."""
    from ..notify import DEFAULT_TELEGRAM_BASE_URL, Dispatcher

    return Dispatcher(web.config.get, telegram_base_url=info.telegram_base_url or DEFAULT_TELEGRAM_BASE_URL)


def _make_notify_test(
    web: WebApp, notifier: Dispatcher, app_name: str
) -> Callable[[Request], Coroutine[Any, Any, Response]]:
    """Build the endpoint of the config page's test button: send the test message, render the page with its banners."""

    async def endpoint(request: Request) -> Response:
        return web._render_config(banners=await _send_test(notifier, app_name))

    return endpoint


async def _send_test(notifier: Dispatcher, app_name: str) -> list[ConfigBanner]:
    """Send the test message to every complete channel; the banners name the channels, never a failure text."""
    from ..notify import NoChannelsError

    body = f"Messaggio di prova inviato da {app_name}."
    try:
        results = await notifier.send_each(_NOTIFY_TEST_SUBJECT, body)
    except NoChannelsError:
        return [ConfigBanner(_NO_CHANNELS, ok=False)]
    sent = [name for name, error in results if error is None]
    failed = [name for name, error in results if error is not None]
    banners: list[ConfigBanner] = []
    if sent:
        banners.append(ConfigBanner(f"Notifica di prova inviata: {', '.join(sent)}", ok=True))
    if failed:
        banners.append(ConfigBanner(f"Invio non riuscito su: {', '.join(failed)} (vedi log)", ok=False))
    return banners


def _resolve_routes(pages: Sequence[Page]) -> list[_ResolvedRoute]:
    """Validate the pages and return every route to register, the literal paths first."""
    if not pages:
        raise ValueError("no page declared: register at least one page")
    paths: set[str] = set()
    taken: set[str] = set()
    routes: list[_ResolvedRoute] = []
    for page in pages:
        _check_page_path(page.path)
        if page.path in paths:
            raise ValueError(f"duplicate page path: {page.path}")
        paths.add(page.path)
        _add(routes, taken, "GET", page.href, page, page.handler)
        for route in page.routes:
            sub_path = _check_sub_path(route.sub_path) if route.sub_path else ""
            effective = page.href if not sub_path else page.base + sub_path
            _add(routes, taken, route.method, effective, page, route.handler)
    # The first matching route in registration order wins: a literal route such as /rows must come
    # before a parametrised one such as /{id}, whatever order they were declared.
    routes.sort(key=lambda route: 1 if "{" in route.path else 0)
    return routes


def _add(
    routes: list[_ResolvedRoute],
    taken: set[str],
    method: str,
    path: str,
    page: Page,
    handler: PageHandler,
) -> None:
    """Append a route, refusing the framework's reserved paths and a collision with a taken one."""
    if path == _CONFIG_ROUTE or path.startswith(f"{_CONFIG_ROUTE}/") or path.startswith(_RESERVED_PREFIX):
        raise ValueError(f"route {method} {path} is reserved by the framework")
    key = f"{method} {path}"
    if key in taken:
        raise ValueError(f"route collision: {method} {path}")
    taken.add(key)
    routes.append(_ResolvedRoute(method, path, page, handler))


def _check_page_path(path: str) -> None:
    """Validate a declared page path: literal, single `/`, nothing the framework reserves."""
    if not path.startswith("/"):
        raise ValueError(f"page path must start with /: {path}")
    if "{" in path or "}" in path:
        raise ValueError(f"page path must not contain path parameters, use a sub route: {path}")
    _check_path_chars("page path", path)
    if path == "/config" or path.startswith("/_"):
        raise ValueError(f"page path is reserved by the framework: {path}")
    if ".." in path or "//" in path:
        raise ValueError(f"page path must not contain .. or //: {path}")
    if len(path) > 1 and path.endswith("/"):
        raise ValueError(f"page path must not end with /: {path}")


def _check_sub_path(sub_path: str) -> str:
    """Validate a sub path of a page: single `/`, no traversal."""
    if not sub_path.startswith("/"):
        raise ValueError(f"sub path must start with /: {sub_path}")
    _check_path_chars("sub path", sub_path)
    if ".." in sub_path or "//" in sub_path:
        raise ValueError(f"sub path must not contain .. or //: {sub_path}")
    return sub_path


def _check_path_chars(what: str, path: str) -> None:
    """Refuse the characters a declared path must never carry: they make the route unreachable or ambiguous."""
    if any(ch in "?#%\\ " or ch < " " or ch == "\x7f" for ch in path):
        raise ValueError(f"{what} must not contain ?, #, %, a backslash, white space or a control character: {path}")
