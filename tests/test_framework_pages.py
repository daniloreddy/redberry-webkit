"""The declared-pages framework: build/run, page routes, PageRequest answers and the startup refusals."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient
from markupsafe import Markup

from redberry_webkit.body_limit import DEFAULT_MAX_BODY_BYTES
from redberry_webkit.framework import (
    ApiInfo,
    AppContext,
    AppInfo,
    Component,
    ConfigKey,
    Page,
    PageRequest,
    PageResponse,
    RunningApp,
    WebkitApp,
    build,
    ui,
)

SAME_ORIGIN = {"Sec-Fetch-Site": "same-origin"}


async def _home(req: PageRequest) -> PageResponse:
    return req.render(ui.text("Home body"))


def _register_home(ctx: AppContext) -> None:
    ctx.page("/", "Home", "home", _home)


class _TestApp(WebkitApp):
    """A minimal app for the tests: one declaration, built per test."""

    def __init__(self, root: Path, register: Callable[[AppContext], object], keys: Sequence[ConfigKey]) -> None:
        self._root = root
        self._register = register
        self._keys = list(keys)

    def info(self) -> AppInfo:
        return AppInfo("Probe App", "probe_app", self._root)

    def register(self, ctx: AppContext) -> None:
        self._register(ctx)

    def config(self) -> Sequence[ConfigKey]:
        return self._keys


def _build(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    register: Callable[[AppContext], object],
    *,
    app_css: str | None = None,
    keys: Sequence[ConfigKey] = (),
) -> RunningApp:
    """Build the app rooted at `root`, with `ENV_FILE` pointed at an empty file and DEV off."""
    root.mkdir(parents=True, exist_ok=True)
    env_file = root.parent / "test.env"
    env_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env_file))
    monkeypatch.delenv("DEV", raising=False)
    if app_css is not None:
        static = root / "static"
        static.mkdir(exist_ok=True)
        (static / "app.css").write_text(app_css, encoding="utf-8")
    return build(_TestApp(root, register, keys))


def _client(running: RunningApp, *, raise_server_exceptions: bool = True) -> TestClient:
    return TestClient(running.asgi, headers=SAME_ORIGIN, raise_server_exceptions=raise_server_exceptions)


@contextmanager
def _running_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, handler: Any) -> Iterator[TestClient]:
    """Build an app whose only page runs `handler`, and a client already past the login."""
    running = _build(tmp_path / "project", monkeypatch, lambda ctx: ctx.page("/", "Home", "home", handler))
    with _client(running) as client:
        client.cookies.update(running.session_cookie())
        yield client


def _assert_error_page(response: Any, status: int, message: str) -> None:
    """The generic error page of the owning page: fixed text in the title and in the error banner."""
    assert response.status_code == status
    assert response.headers["content-type"].startswith("text/html")
    assert f"<title>{message} — Probe App</title>" in response.text
    assert f'<div class="banner err">{message}</div>' in response.text
    assert '<span class="nav-link active" title="Home" aria-label="Home">' in response.text


def _assert_refusal(response: Any, caplog: pytest.LogCaptureFixture, match: str) -> None:
    """A refused answer of `PageRequest`: the generic 500 page, the reason only in the log."""
    _assert_error_page(response, 500, "Errore interno")
    assert re.search(match, caplog.text)


def test_page_is_behind_the_login(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    running = _build(tmp_path / "project", monkeypatch, _register_home)
    with _client(running) as client:
        response = client.get("/ui/", follow_redirects=False)
        assert response.status_code == 302
        assert response.headers["location"] == "/login"
        client.cookies.update(running.session_cookie())
        response = client.get("/ui/")
        assert response.status_code == 200
        assert "<!DOCTYPE html>" in response.text
        assert "Home body" in response.text


def test_declared_token_ttl_sets_the_login_cookie_max_age(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class _HourApp(_TestApp):
        def info(self) -> AppInfo:
            return AppInfo("Probe App", "probe_app", self._root, token_ttl=timedelta(hours=1))

    root = tmp_path / "project"
    root.mkdir(parents=True, exist_ok=True)
    env_file = root.parent / "test.env"
    env_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env_file))
    monkeypatch.delenv("DEV", raising=False)
    running = build(_HourApp(root, _register_home, ()))
    running._web.auth.set_password("test-password-123")
    with _client(running) as client:
        response = client.post("/auth/login", data={"password": "test-password-123"}, follow_redirects=False)
    assert response.status_code == 303
    assert "Max-Age=3600" in response.headers["set-cookie"]


def test_page_hrefs_and_session_cookie(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def register(ctx: AppContext) -> None:
        ctx.page("/", "Home", "home", _home)
        ctx.page("/items", "Items", "list", _home)

    running = _build(tmp_path / "project", monkeypatch, register)
    assert running.page_hrefs() == ["/ui/", "/ui/items", "/ui/config"]
    cookie = running.session_cookie()
    assert list(cookie) == ["probe_app_session"]
    assert cookie["probe_app_session"]
    with _client(running) as client:
        client.cookies.update(cookie)
        assert client.get("/ui/items").status_code == 200


def test_nav_order_and_active_entry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def register(ctx: AppContext) -> None:
        ctx.page("/alpha", "Alpha", "home", _home)
        ctx.page("/beta", "Beta", "search", _home)

    running = _build(tmp_path / "project", monkeypatch, register)
    with _client(running) as client:
        client.cookies.update(running.session_cookie())
        html = client.get("/ui/alpha").text
    assert '<span class="nav-link active" title="Alpha" aria-label="Alpha">' in html
    assert '<a class="nav-link" href="/ui/beta" title="Beta" aria-label="Beta">' in html
    assert '<a class="nav-link" href="/ui/config" title="Impostazioni" aria-label="Impostazioni">' in html
    assert html.index('title="Alpha"') < html.index('title="Beta"') < html.index('title="Impostazioni"')


def test_literal_sub_route_does_not_shadow_a_parametrised_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def by_id(req: PageRequest) -> PageResponse:
        return req.text(f"id={req.path_param('item_id')}")

    async def new(req: PageRequest) -> PageResponse:
        return req.text("new")

    def register(ctx: AppContext) -> None:
        page = ctx.page("/items", "Items", "list", _home)
        page.get("/{item_id}", by_id).get("/new", new)

    running = _build(tmp_path / "project", monkeypatch, register)
    with _client(running) as client:
        client.cookies.update(running.session_cookie())
        assert client.get("/ui/items/new").text == "new"
        assert client.get("/ui/items/42").text == "id=42"


def test_post_redirects_and_htmx_redirect(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def save(req: PageRequest) -> PageResponse:
        return req.redirect("/ui/done")

    async def hx(req: PageRequest) -> PageResponse:
        return req.htmx_redirect("/ui/")

    def register(ctx: AppContext) -> None:
        ctx.page("/", "Home", "home", _home).post(save).post("/hx", hx)

    running = _build(tmp_path / "project", monkeypatch, register)
    with _client(running) as client:
        client.cookies.update(running.session_cookie())
        response = client.post("/ui/", follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/ui/done"
        hx_response = client.post("/ui/hx", follow_redirects=False)
        assert hx_response.status_code == 204
        assert hx_response.headers["HX-Redirect"] == "/ui/"


def test_upload_reads_the_file_part(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def save(req: PageRequest) -> PageResponse:
        form = await req.form()
        upload = await form.upload("file")
        assert upload is not None
        return req.text(f"{upload.filename}|{upload.content_type}|{upload.content.decode()}")

    running = _build(tmp_path / "project", monkeypatch, lambda ctx: ctx.page("/", "Home", "home", _home).post(save))
    with _client(running) as client:
        client.cookies.update(running.session_cookie())
        response = client.post("/ui/", files={"file": ("a.txt", b"hello", "text/plain")})
    assert response.text == "a.txt|text/plain|hello"


def test_live_fragment_has_no_chrome(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def area(req: PageRequest) -> Component:
        return req.live(5, "/live", ui.text("Body"))

    async def main(req: PageRequest) -> PageResponse:
        return req.render(area(req))

    async def live(req: PageRequest) -> PageResponse:
        return req.fragment(area(req))

    running = _build(
        tmp_path / "project", monkeypatch, lambda ctx: ctx.page("/", "Home", "home", main).get("/live", live)
    )
    with _client(running) as client:
        client.cookies.update(running.session_cookie())
        page = client.get("/ui/").text
        fragment = client.get("/ui/live").text
    assert 'hx-get="/ui/live"' in page
    assert 'id="wk-live"' in fragment
    assert "<html" not in fragment
    assert "topbar" not in fragment


def test_closed_api_banner_names_the_declared_prefix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class _ApiApp(_TestApp):
        def api(self) -> ApiInfo | None:
            return ApiInfo("/api/v1")

        def register(self, ctx: AppContext) -> None:
            router = APIRouter()

            @router.get("/ping")
            async def ping() -> dict[str, str]:
                return {"pong": "ok"}

            ctx.page("/", "Home", "home", _home)
            ctx.api(router)

    root = tmp_path / "project"
    root.mkdir(parents=True, exist_ok=True)
    env_file = root.parent / "test.env"
    env_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env_file))
    monkeypatch.delenv("DEV", raising=False)
    monkeypatch.delenv("API_TOKENS", raising=False)
    running = build(_ApiApp(root, lambda ctx: None, ()))
    with _client(running) as client:
        client.cookies.update(running.session_cookie())
        html = client.get("/ui/").text
    expected = (
        "API_TOKENS non configurato: API chiuse, ogni chiamata riceve 503 (/api/v1/*). "
        "Imposta almeno un token in Impostazioni."
    )
    assert expected in html


def test_error_banner_comes_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def handler(req: PageRequest) -> PageResponse:
        return req.render(ui.text("Body"), error="Boom")

    running = _build(tmp_path / "project", monkeypatch, lambda ctx: ctx.page("/", "Home", "home", handler))
    with _client(running) as client:
        client.cookies.update(running.session_cookie())
        html = client.get("/ui/").text
    assert 'class="banner err"' in html
    assert html.index("Boom") < html.index("wk-text")


def test_handler_returning_html_response_is_a_500(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def bad(req: PageRequest) -> Any:
        return HTMLResponse("<p>raw</p>")

    running = _build(tmp_path / "project", monkeypatch, lambda ctx: ctx.page("/", "Home", "home", bad))
    with _client(running, raise_server_exceptions=False) as client:
        client.cookies.update(running.session_cookie())
        response = client.get("/ui/")
    _assert_error_page(response, 500, "Errore interno")
    assert "<p>raw</p>" not in response.text


def test_handler_returning_a_string_is_a_500(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def bad(req: PageRequest) -> Any:
        return "raw"

    running = _build(tmp_path / "project", monkeypatch, lambda ctx: ctx.page("/", "Home", "home", bad))
    with _client(running, raise_server_exceptions=False) as client:
        client.cookies.update(running.session_cookie())
        response = client.get("/ui/")
    _assert_error_page(response, 500, "Errore interno")


def test_failing_handler_answers_the_error_page_and_logs_the_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def boom(req: PageRequest) -> PageResponse:
        raise RuntimeError("secret detail")

    running = _build(tmp_path / "project", monkeypatch, lambda ctx: ctx.page("/", "Home", "home", boom))
    with _client(running) as client:
        client.cookies.update(running.session_cookie())
        response = client.get("/ui/")
    _assert_error_page(response, 500, "Errore interno")
    assert "secret detail" not in response.text
    assert "secret detail" in caplog.text


def test_custom_http_exception_still_answers_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def missing(req: PageRequest) -> PageResponse:
        raise HTTPException(status_code=404, detail="nope")

    running = _build(tmp_path / "project", monkeypatch, lambda ctx: ctx.page("/", "Home", "home", missing))
    with _client(running) as client:
        client.cookies.update(running.session_cookie())
        response = client.get("/ui/")
    assert response.status_code == 404
    assert response.json() == {"detail": "nope"}


def test_body_over_the_cap_answers_the_error_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def save(req: PageRequest) -> PageResponse:
        await req.form()
        return req.text("ok")

    running = _build(tmp_path / "project", monkeypatch, lambda ctx: ctx.page("/", "Home", "home", _home).post(save))
    with _client(running) as client:
        client.cookies.update(running.session_cookie())
        response = client.post(
            "/ui/",
            content=b"x=" + b"a" * DEFAULT_MAX_BODY_BYTES,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
    _assert_error_page(response, 413, "Richiesta troppo grande")


def test_malformed_multipart_answers_the_invalid_request_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def save(req: PageRequest) -> PageResponse:
        await req.form()
        return req.text("ok")

    running = _build(tmp_path / "project", monkeypatch, lambda ctx: ctx.page("/", "Home", "home", _home).post(save))
    with _client(running) as client:
        client.cookies.update(running.session_cookie())
        response = client.post(
            "/ui/",
            content=b"nonsense",
            headers={"Content-Type": "multipart/form-data; boundary=zzz"},
        )
    _assert_error_page(response, 422, "Richiesta non valida")


def test_query_and_its_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def handler(req: PageRequest) -> PageResponse:
        return req.text(str(req.query("q", default="none")))

    with _running_client(tmp_path, monkeypatch, handler) as client:
        assert client.get("/ui/").text == "none"
        assert client.get("/ui/?q=abc").text == "abc"


def test_registration_is_closed_after_register(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    contexts: list[AppContext] = []
    pages: list[Page] = []

    def register(ctx: AppContext) -> None:
        contexts.append(ctx)
        pages.append(ctx.page("/", "Home", "home", _home))

    _build(tmp_path / "project", monkeypatch, register)
    ctx = contexts[0]

    async def loop() -> None:
        return

    def hook() -> None:
        return

    with pytest.raises(RuntimeError, match="registration is closed"):
        ctx.page("/x", "X", "home", _home)
    with pytest.raises(RuntimeError, match="registration is closed"):
        ctx.background(loop)
    with pytest.raises(RuntimeError, match="registration is closed"):
        ctx.on_startup(hook)
    with pytest.raises(RuntimeError, match="registration is closed"):
        ctx.on_shutdown(hook)
    with pytest.raises(RuntimeError, match="registration is closed"):
        pages[0].get("/x", _home)
    with pytest.raises(RuntimeError, match="registration is closed"):
        pages[0].post(_home)


def test_unknown_icon_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="unknown icon"):
        _build(tmp_path / "project", monkeypatch, lambda ctx: ctx.page("/", "Home", "nope", _home))


def test_handler_must_be_an_async_def_function(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def sync_handler(req: PageRequest) -> PageResponse:
        raise AssertionError("must not run")

    with pytest.raises(TypeError, match="async def"):
        _build(tmp_path / "p1", monkeypatch, lambda ctx: ctx.page("/", "Home", "home", sync_handler))  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="async def"):
        _build(tmp_path / "p2", monkeypatch, lambda ctx: ctx.page("/", "Home", "home", "nope"))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("path", "match"),
    [
        ("items", r"must start with /"),
        ("/items/{id}", r"path parameters"),
        ("/config", "reserved"),
        ("/_probe", "reserved"),
        ("/a/../b", r"\.\. or //"),
        ("/a//b", r"\.\. or //"),
        ("/items/", r"must not end with /"),
    ],
)
def test_page_path_refusals(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        _build(tmp_path / "project", monkeypatch, lambda ctx: ctx.page(path, "Home", "home", _home))


@pytest.mark.parametrize("sub_path", ["live", "/a/../b", "/a//b"])
def test_sub_path_refusals(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sub_path: str) -> None:
    def register(ctx: AppContext) -> None:
        ctx.page("/", "Home", "home", _home).get(sub_path, _home)

    with pytest.raises(ValueError, match="sub path"):
        _build(tmp_path / "project", monkeypatch, register)


def test_duplicate_page_path_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def register(ctx: AppContext) -> None:
        ctx.page("/", "A", "home", _home)
        ctx.page("/", "B", "home", _home)

    with pytest.raises(ValueError, match="duplicate page path"):
        _build(tmp_path / "project", monkeypatch, register)


def test_route_collision_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def register(ctx: AppContext) -> None:
        ctx.page("/", "A", "home", _home).get("/live", _home).get("/live", _home)

    with pytest.raises(ValueError, match=r"route collision: GET /ui/live"):
        _build(tmp_path / "project", monkeypatch, register)


def test_app_without_pages_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="no page declared"):
        _build(tmp_path / "project", monkeypatch, lambda ctx: None)


def test_app_css_with_a_class_refuses_the_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match=r"app\.css line 1"):
        _build(tmp_path / "project", monkeypatch, _register_home, app_css=".card { color: red }")


def test_app_css_link_only_when_the_file_exists(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with_css = _build(tmp_path / "with", monkeypatch, _register_home, app_css=":root { --wk-probe: 1px }")
    without = _build(tmp_path / "without", monkeypatch, _register_home)
    with _client(with_css) as client:
        client.cookies.update(with_css.session_cookie())
        assert "/ui/_static/app.css" in client.get("/ui/").text
    with _client(without) as client:
        client.cookies.update(without.session_cookie())
        assert "/ui/_static/app.css" not in client.get("/ui/").text


@pytest.mark.parametrize(
    ("target", "match"),
    [
        ("https://evil.example/x", r"single '/'"),
        ("//evil.example/x", r"single '/'"),
        ("no-slash", r"single '/'"),
        ("/a\\b", "backslash or a control character"),
        ("/a\nb", "backslash or a control character"),
    ],
)
def test_redirect_must_be_a_local_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    target: str,
    match: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def handler(req: PageRequest) -> PageResponse:
        return req.redirect(target)

    with _running_client(tmp_path, monkeypatch, handler) as client:
        response = client.get("/ui/")
    _assert_refusal(response, caplog, match)


def test_htmx_redirect_must_be_a_local_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def handler(req: PageRequest) -> PageResponse:
        return req.htmx_redirect("https://evil.example")

    with _running_client(tmp_path, monkeypatch, handler) as client:
        response = client.get("/ui/")
    _assert_refusal(response, caplog, r"single '/'")


def test_text_content_type_must_be_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def handler(req: PageRequest) -> PageResponse:
        return req.text("x", content_type="application/json")

    with _running_client(tmp_path, monkeypatch, handler) as client:
        response = client.get("/ui/")
    _assert_refusal(response, caplog, "must start with text/")


def test_text_header_name_must_be_a_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def handler(req: PageRequest) -> PageResponse:
        return req.text("x", headers={"X Bad": "v"})

    with _running_client(tmp_path, monkeypatch, handler) as client:
        response = client.get("/ui/")
    _assert_refusal(response, caplog, "header name must be")


def test_text_header_value_must_have_no_control_chars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def handler(req: PageRequest) -> PageResponse:
        return req.text("x", headers={"X-Ok": "a\nb"})

    with _running_client(tmp_path, monkeypatch, handler) as client:
        response = client.get("/ui/")
    _assert_refusal(response, caplog, "control characters")


def test_text_answers_plain_text_with_charset_and_headers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def handler(req: PageRequest) -> PageResponse:
        return req.text("x", status=201, headers={"X-Trace": "1"})

    with _running_client(tmp_path, monkeypatch, handler) as client:
        response = client.get("/ui/")
    assert response.status_code == 201
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.headers["X-Trace"] == "1"
    assert response.text == "x"


def test_live_needs_a_declared_get_sub_route(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def handler(req: PageRequest) -> PageResponse:
        return req.render(req.live(5, "/undeclared", ui.text("x")))

    with _running_client(tmp_path, monkeypatch, handler) as client:
        response = client.get("/ui/")
    _assert_refusal(response, caplog, "not a GET route")


def test_render_refuses_raw_strings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def handler(req: PageRequest) -> PageResponse:
        return req.render("raw")

    with _running_client(tmp_path, monkeypatch, handler) as client:
        response = client.get("/ui/")
    _assert_refusal(response, caplog, "accepts only components")


def test_fragment_refuses_markup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def handler(req: PageRequest) -> PageResponse:
        return req.fragment(Markup("<p>raw</p>"))

    with _running_client(tmp_path, monkeypatch, handler) as client:
        response = client.get("/ui/")
    _assert_refusal(response, caplog, "accepts only components")


def test_path_param_must_exist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def handler(req: PageRequest) -> PageResponse:
        return req.text(req.path_param("nope"))

    with _running_client(tmp_path, monkeypatch, handler) as client:
        response = client.get("/ui/")
    _assert_refusal(response, caplog, "route has no path parameter nope")


def test_page_title_must_be_plain_non_blank_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="page title must not be blank"):
        _build(tmp_path / "blank", monkeypatch, lambda ctx: ctx.page("/", "   ", "home", _home))
    with pytest.raises(TypeError, match="plain string"):
        _build(tmp_path / "markup", monkeypatch, lambda ctx: ctx.page("/", Markup("<b>Home</b>"), "home", _home))


@pytest.mark.parametrize("bad", ["?x", "#x", "%x", "\\x", " x", "\nx"])
def test_declared_paths_refuse_unreachable_characters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    with pytest.raises(ValueError, match="page path must not contain"):
        _build(tmp_path / "p", monkeypatch, lambda ctx: ctx.page(f"/a{bad}", "Home", "home", _home))

    def register(ctx: AppContext) -> None:
        ctx.page("/", "Home", "home", _home).get(f"/a{bad}", _home)

    with pytest.raises(ValueError, match="sub path must not contain"):
        _build(tmp_path / "q", monkeypatch, register)


def test_htmx_redirect_encodes_a_non_ascii_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def handler(req: PageRequest) -> PageResponse:
        return req.htmx_redirect("/ui/?m=€")

    with _running_client(tmp_path, monkeypatch, handler) as client:
        response = client.get("/ui/")
    assert response.status_code == 204
    assert response.headers["HX-Redirect"] == "/ui/?m=%E2%82%AC"


@pytest.mark.parametrize("content_type", ["text/html", "TEXT/HTML", "text/html; charset=utf-8"])
def test_text_refuses_html(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content_type: str, caplog: pytest.LogCaptureFixture
) -> None:
    async def handler(req: PageRequest) -> PageResponse:
        return req.text("<p>x</p>", content_type=content_type)

    with _running_client(tmp_path, monkeypatch, handler) as client:
        response = client.get("/ui/")
    _assert_refusal(response, caplog, "does not send HTML")


@pytest.mark.parametrize("name", ["Content-Type", "content-type", "CONTENT-TYPE"])
def test_text_refuses_a_content_type_header(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, caplog: pytest.LogCaptureFixture
) -> None:
    async def handler(req: PageRequest) -> PageResponse:
        return req.text("x", headers={name: "text/html"})

    with _running_client(tmp_path, monkeypatch, handler) as client:
        response = client.get("/ui/")
    _assert_refusal(response, caplog, "set the content type with content_type")
