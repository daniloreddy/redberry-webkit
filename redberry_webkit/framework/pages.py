"""Declared pages: the `Page` route chain and the `PageRequest` a handler answers with."""

from __future__ import annotations

import inspect
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final
from urllib.parse import quote

from starlette.datastructures import FormData, UploadFile
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from ..auth import client_ip
from ..bootstrap import WebApp, read_form
from ..components import ui
from ..components.base import Component, check_local_path, join
from ..components.structure import BannerKind
from ..config import ConfigManager
from ..metrics import MetricsStore

if TYPE_CHECKING:
    from zoneinfo import ZoneInfo

    from .app import AppContext

UI_PREFIX: Final = "/ui"
"""The prefix every declared page is served under: `/ui` + the page path."""

_HX_QUOTE_SAFE: Final = ":/%#?=@[]!$&'()*+,;"
"""The characters `quote` leaves as-is in an `HX-Redirect` value, like Starlette's `RedirectResponse`."""

_SEAL: Final = object()


def _api_closed_text(pattern: str) -> str:
    """The closed-API warning naming every declared prefix (e.g. `/v1/*`), the same text Go and Java print."""
    return (
        f"API_TOKENS non configurato: API chiuse, ogni chiamata riceve 503 ({pattern}). "
        "Imposta almeno un token in Impostazioni."
    )


_RE_HEADER_NAME: Final = re.compile(r"[A-Za-z0-9-]+")


@dataclass(frozen=True)
class Upload:
    """An uploaded file part, read into memory: the body is already capped by the request size limit."""

    filename: str
    content_type: str | None
    content: bytes


class FormValues:
    """The parsed form of a request: text fields by name and uploaded files."""

    def __init__(self, form: FormData) -> None:
        """Wrap the Starlette form data `Request.form()` produced; library-internal."""
        self._form = form

    def get(self, name: str, default: str = "") -> str:
        """The first text value of the field `name`, or `default` when the request carries none."""
        value = self._form.get(name)
        return value if isinstance(value, str) else default

    def getlist(self, name: str) -> list[str]:
        """Every text value of the field `name`, in order: empty when the request carries none."""
        return [value for value in self._form.getlist(name) if isinstance(value, str)]

    async def upload(self, name: str) -> Upload | None:
        """The uploaded file part `name`, or None when the request carries no file with that name."""
        value = self._form.get(name)
        if not isinstance(value, UploadFile):
            return None
        return Upload(value.filename or "", value.content_type, await value.read())


class PageResponse:
    """A handler's answer: sealed like `Component`, wrapping the Starlette response that goes out."""

    __slots__ = ("_response",)

    def __init__(self, seal: object, response: Response) -> None:
        """Refuse anything not built through the framework (which passes the private `_SEAL`)."""
        if seal is not _SEAL:
            raise TypeError("PageResponse is built only by the framework")
        self._response = response

    @property
    def response(self) -> Response:
        """The wrapped Starlette response."""
        return self._response


def _make_response(response: Response) -> PageResponse:
    """Build a PageResponse; library-internal, handlers get one from the methods of `PageRequest`."""
    return PageResponse(_SEAL, response)


@dataclass(frozen=True)
class _Route:
    """A secondary route of a page; `sub_path` is empty for the page's own path."""

    method: str
    sub_path: str
    handler: PageHandler


class Page:
    """A declared page: its path, its menu entry and the routes chained onto it.

    Its secondary routes (form POST, detail, HTMX fragment) hang off the page: they live under its
    path, behind the login, and render with its title and menu entry.
    """

    def __init__(self, owner: AppContext, path: str, title: str, icon: str, handler: PageHandler) -> None:
        """Build a page; library-internal, apps get one from `AppContext.page()`."""
        self._owner = owner
        self.path = path
        self.title = title
        self.icon = icon
        _check_handler("page handler", handler)
        self._handler = handler
        self._routes: list[_Route] = []

    @property
    def handler(self) -> PageHandler:
        """The handler of the page's own GET route."""
        return self._handler

    @property
    def routes(self) -> tuple[_Route, ...]:
        """The secondary routes, in declaration order."""
        return tuple(self._routes)

    @property
    def href(self) -> str:
        """The public URL of the page: `/ui` + path (`/` gives `/ui/`)."""
        return UI_PREFIX + self.path

    @property
    def base(self) -> str:
        """The href without a trailing slash: the prefix of every sub route."""
        return self.href[:-1] if self.href.endswith("/") else self.href

    def get(self, sub_path: str, handler: PageHandler) -> Page:
        """Add a GET route at `sub_path` below the page, for example `/{id}`; returns this page."""
        return self._add("GET", sub_path, handler)

    def post(self, handler_or_sub_path: PageHandler | str, handler: PageHandler | None = None) -> Page:
        """Add a POST route: `post(handler)` on the page's own path, `post(sub_path, handler)` below it."""
        if handler is None:
            if isinstance(handler_or_sub_path, str):
                raise TypeError("post(handler) needs the handler, not a sub path")
            return self._add("POST", "", handler_or_sub_path)
        if not isinstance(handler_or_sub_path, str):
            raise TypeError("post(sub_path, handler) needs the sub path as a string")
        return self._add("POST", handler_or_sub_path, handler)

    def fragment_path(self, sub_path: str) -> str:
        """The public URL of the GET sub route `sub_path`, for an htmx fragment.

        Raises ValueError when the page declares no GET route at `sub_path`.
        """
        if not sub_path.startswith("/"):
            raise ValueError(f"live sub path must start with /: {sub_path}")
        declared = any(route.method == "GET" and route.sub_path == sub_path for route in self._routes)
        if not declared:
            raise ValueError(
                f"live sub path {sub_path} is not a GET route of page {self.path}: "
                f'declare it with .get("{sub_path}", ...)'
            )
        return self.base + sub_path

    def _add(self, method: str, sub_path: str, handler: PageHandler) -> Page:
        """Append a route; registration must still be open (Java `Page.add`)."""
        self._owner._require_open()
        _check_handler(f"{method.lower()} route handler", handler)
        self._routes.append(_Route(method, sub_path, handler))
        return self


class PageRequest:
    """A request on a declared page or one of its routes.

    Config, application name, timezone and metrics are read from here, so a handler never has to
    keep the `AppContext`. `render` and `fragment` accept only catalogue components (a `str` or
    `Markup` is a `TypeError`); `live` is the shortcut that wires an htmx-refreshed area to a GET
    sub route of the owning page.
    """

    def __init__(self, request: Request, page: Page, web: WebApp, *, api_scope: str | None = None) -> None:
        """Build a request; library-internal, the framework calls a handler with it."""
        self._request = request
        self._page = page
        self._web = web
        self._api_scope = api_scope

    @property
    def config(self) -> ConfigManager:
        """The config manager: hot-reloaded values and the declared defaults."""
        return self._web.config

    @property
    def app_name(self) -> str:
        """The application name, as declared in `AppInfo.name`."""
        return self._web.spec.name

    @property
    def timezone(self) -> ZoneInfo:
        """The zone for displaying timestamps (boot-time `TZ`)."""
        return self._web.display_tz

    @property
    def metrics(self) -> MetricsStore:
        """The request metrics store."""
        return self._web.metrics

    def query(self, name: str, default: str | None = None) -> str | None:
        """The value of the query parameter `name`, or `default` when the request has none."""
        return self._request.query_params.get(name, default)

    def path_param(self, name: str) -> str:
        """The value of the path parameter `{name}` of the route this handler runs on.

        Raises ValueError when the route declares no such parameter.
        """
        try:
            value: str = self._request.path_params[name]
            return value
        except KeyError:
            raise ValueError(f"route has no path parameter {name}") from None

    @property
    def client_ip(self) -> str:
        """The client IP, honouring the forwarded headers only from a trusted proxy."""
        host = self._request.client.host if self._request.client else "unknown"
        return client_ip(self._request.headers, host, self._web.trusted_proxies)

    async def form(self) -> FormValues:
        """The parsed form of the request: text fields and uploaded files."""
        return FormValues(await read_form(self._request))

    def render(self, *components: object, error: str | None = None) -> PageResponse:
        """Render the components inside the standard chrome of the owning page.

        When `error` is set, an error banner comes first; it must be a fixed string, never text
        taken from the request. On the home page of an app with an API and no token, a warning
        that the API is closed comes before everything.
        """
        parts: list[object] = []
        if self._api_scope is not None and self._page.path == "/" and not self._web._api_tokens():
            parts.append(ui.banner(BannerKind.WARN, _api_closed_text(self._api_scope)))
        if error is not None:
            parts.append(ui.banner(BannerKind.ERR, error))
        parts.extend(components)
        body = join("render components", parts)
        html = self._web.layout.render_page(self._page.title, self._page.title, body)
        return _make_response(HTMLResponse(html))

    def fragment(self, *components: object) -> PageResponse:
        """Answer with the components alone, no chrome: the answer of a route htmx calls (see `live`).

        The route is under `/ui`, so the login gate covers it.
        """
        return _make_response(HTMLResponse(join("fragment components", components)))

    def redirect(self, path: str) -> PageResponse:
        """Redirect to `path` with 303 See Other: the standard answer after a POST, so a refresh never repeats it.

        Raises ValueError when the target is not a local path: never built from unvalidated request data.
        """
        check_local_path("redirect target", path)
        return _make_response(RedirectResponse(url=path, status_code=303))

    def htmx_redirect(self, path: str) -> PageResponse:
        """Answer 204 with the `HX-Redirect` header: htmx navigates the whole page to `path`.

        Use it from a fragment route, where a plain redirect would swap only the area. Raises
        ValueError when the target is not a local path.
        """
        check_local_path("htmx redirect target", path)
        # Headers are latin-1: a non-ASCII target must be percent-encoded like Starlette's RedirectResponse.
        return _make_response(Response(status_code=204, headers={"HX-Redirect": quote(path, safe=_HX_QUOTE_SAFE)}))

    def text(
        self,
        body: str,
        *,
        status: int = 200,
        content_type: str = "text/plain",
        headers: Mapping[str, str] | None = None,
    ) -> PageResponse:
        """Answer with `body` as text: the content type must start with `text/` and gets
        `; charset=utf-8` when it declares none.

        Header names must be HTTP tokens and values must not carry control characters (ValueError
        otherwise).
        """
        if content_type.split(";", 1)[0].strip().lower() == "text/html":
            raise ValueError("text() does not send HTML: use render() or fragment()")
        if not content_type.startswith("text/"):
            raise ValueError(f"content type must start with text/: {content_type}")
        extra: dict[str, str] = {}
        for name, value in (headers or {}).items():
            if name.lower() == "content-type":
                raise ValueError("set the content type with content_type")
            _check_header_name(name)
            _check_header_value(name, value)
            extra[name] = value
        return _make_response(Response(body, status_code=status, media_type=content_type, headers=extra))

    def live(self, seconds: int, sub_path: str, *children: object) -> Component:
        """An area of this page that reloads itself every `seconds` from the GET sub route `sub_path`.

        A shortcut of `ui.live` with the application timezone and the address of a sub route of
        this page, so the application writes no absolute path. Raises ValueError when the page
        declares no GET route at `sub_path`.
        """
        return ui.live(seconds, self._page.fragment_path(sub_path), self.timezone, *children)


def _check_handler(what: str, handler: object) -> None:
    """Refuse a handler that is not an async def function or method."""
    if not callable(handler) or not inspect.iscoroutinefunction(handler):
        raise TypeError(f"{what} must be an async def function or method")


def _check_header_name(name: str) -> None:
    """Refuse a header name that is not an HTTP token."""
    if not _RE_HEADER_NAME.fullmatch(name):
        raise ValueError(f"header name must be [A-Za-z0-9-]+: {name}")


def _check_header_value(name: str, value: str | None) -> None:
    """Refuse a header value that is None or carries control characters."""
    if value is None or any(char < "\x20" or char == "\x7f" for char in value):
        raise ValueError(f"header value of {name} must not be null or carry control characters")


PageHandler = Callable[[PageRequest], Awaitable[PageResponse]]
"""A page handler: an async def function or method that answers with a `PageResponse`."""
