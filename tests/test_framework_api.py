"""The declared JSON API: ApiInfo, the guard (metrics, rate limit, token), body cap and the closed-API banner."""

from __future__ import annotations

import logging
import os
import time
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import APIRouter, HTTPException, WebSocket
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel
from starlette.websockets import WebSocketDisconnect

from redberry_webkit.framework import (
    ApiError,
    ApiErrorFormat,
    ApiInfo,
    AppContext,
    AppInfo,
    McpInfo,
    PageRequest,
    PageResponse,
    RunningApp,
    WebkitApp,
    build,
    ui,
)
from redberry_webkit.metrics import MetricsRecord

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

AUTH = {"Authorization": "Bearer secret-token"}
BANNER = "API_TOKENS non configurato: API chiuse"


class _Item(BaseModel):
    name: str


def _router() -> APIRouter:
    router = APIRouter()

    @router.get("/ping")
    async def ping() -> dict[str, str]:
        return {"pong": "ok"}

    @router.post("/items")
    async def create(item: _Item) -> dict[str, str]:
        return {"name": item.name}

    @router.get("/stream")
    async def stream() -> StreamingResponse:
        async def chunks() -> Any:
            for part in ("a", "b", "c"):
                yield part

        return StreamingResponse(chunks(), media_type="text/plain")

    @router.get("/boom")
    async def boom() -> None:
        raise RuntimeError("boom")

    @router.get("/conflict")
    async def conflict() -> None:
        raise ApiError(409, "conflict_error", "x")

    @router.get("/forbidden")
    async def forbidden() -> None:
        raise HTTPException(403, "forbidden")

    @router.get("/unprocessable")
    async def unprocessable() -> None:
        raise HTTPException(422, "nope")

    @router.websocket("/ws")
    async def ws(socket: WebSocket) -> None:
        await socket.accept()

    return router


async def _home(req: PageRequest) -> PageResponse:
    return req.render(ui.text("Home body"), error="Broken" if req.query("err") else None)


class _ApiApp(WebkitApp):
    def __init__(
        self,
        root: Path,
        info: ApiInfo | None,
        *,
        register_router: bool = True,
        router: APIRouter | None = None,
        mcp_path: str | None = None,
    ) -> None:
        self._root = root
        self._info = info
        self._register_router = register_router
        self._router = router
        self._mcp_path = mcp_path

    def info(self) -> AppInfo:
        return AppInfo("Probe App", "probe_app", self._root)

    def api(self) -> ApiInfo | None:
        return self._info

    def mcp(self) -> McpInfo | None:
        if self._mcp_path is None:
            return None
        return McpInfo(_no_server, path=self._mcp_path)

    def register(self, ctx: AppContext) -> None:
        ctx.page("/", "Home", "home", _home)
        ctx.page("/other", "Other", "list", _home)
        if self._register_router:
            ctx.api(self._router or _router())


def _no_server() -> MCPServer:
    """The MCP server factory of the tests that only need the path checks: never called."""
    raise AssertionError("no MCP server in this test")


def _build(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    info: ApiInfo | None,
    *,
    register_router: bool = True,
    router: APIRouter | None = None,
    mcp_path: str | None = None,
    dev: bool = False,
) -> RunningApp:
    env_file = tmp_path / "test.env"
    env_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env_file))
    for name in ("DEV", "API_TOKENS", "RATE_LIMIT"):
        monkeypatch.delenv(name, raising=False)
    if dev:
        monkeypatch.setenv("DEV", "true")
    root = tmp_path / "project"
    root.mkdir(exist_ok=True)
    return build(_ApiApp(root, info, register_router=register_router, router=router, mcp_path=mcp_path))


@contextmanager
def _serving(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    info: ApiInfo | None = None,
    token: str = "secret-token",
    root_path: str = "",
    router: APIRouter | None = None,
) -> Iterator[tuple[TestClient, RunningApp]]:
    running = _build(tmp_path, monkeypatch, info or ApiInfo("/api/v1"), router=router)
    if token:
        running._web.config.update_many({"API_TOKENS": token})
    with TestClient(running.asgi, raise_server_exceptions=False, root_path=root_path) as client:
        yield client, running


def _records(client: TestClient, running: RunningApp) -> list[MetricsRecord]:
    # The app lives on the client's own loop in another thread: asyncio.run here would
    # wait on a lock released from that thread and could sleep forever.
    assert client.portal is not None
    return client.portal.call(running._web.metrics.get_history)


@pytest.mark.parametrize(
    "prefix",
    ["api", "/api/", "/", "/a/../b", "//api", "/api/{id}", "/ui", "/ui/api", "/auth", "/login", "/health", "/mcp/x"]
    + ["/api}", "/api?x", "/api#x", "/api%20", "/api\\v1", "/my api", "/api\t", "/api\n", "/api\x00", "/api\x7f"],
)
def test_bad_prefix_is_refused(prefix: str) -> None:
    with pytest.raises(ValueError, match="ApiInfo.prefix"):
        ApiInfo(prefix)


def test_docs_prefix_is_refused_but_lookalikes_are_allowed() -> None:
    with pytest.raises(ValueError, match="reserved"):
        ApiInfo("/docs")
    assert ApiInfo("/uix").prefix == "/uix"


@pytest.mark.parametrize("rate_limit", ["often", "5 per minute", "10/2minutes", "", "60/minute\n"])
def test_bad_rate_limit_is_refused(rate_limit: str) -> None:
    with pytest.raises(ValueError, match=r"rate_limit must be N/second\|minute\|hour\|day"):
        ApiInfo("/api", rate_limit=rate_limit)


@pytest.mark.parametrize("cap", [0, -1])
def test_non_positive_body_cap_is_refused(cap: int) -> None:
    with pytest.raises(ValueError, match="max_body_bytes"):
        ApiInfo("/api", max_body_bytes=cap)


def test_declared_rate_limit_can_be_saved_again_from_the_config_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _serving(tmp_path, monkeypatch, info=ApiInfo("/api/v1", rate_limit="7/hour")) as (client, running):
        client.cookies.update(running.session_cookie())
        response = client.post(
            "/ui/config",
            data={"RATE_LIMIT": running._web.config.get("RATE_LIMIT", "")},
            headers={"Sec-Fetch-Site": "same-origin"},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert running._web.config.get("RATE_LIMIT", "") == "7/hour"


def test_registering_without_a_declared_api_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(RuntimeError, match="no API declared"):
        _build(tmp_path, monkeypatch, None)


def test_declared_api_without_router_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="no router"):
        _build(tmp_path, monkeypatch, ApiInfo("/api/v1"), register_router=False)


def test_declaration_adds_the_config_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    running = _build(tmp_path, monkeypatch, ApiInfo("/api/v1", rate_limit="7/minute"))
    assert running._web.config.get("RATE_LIMIT", "") == "7/minute"
    fields = {field.key: field for field in running._web.spec.config_fields}
    assert "/api/v1/*" in fields["API_TOKENS"].help


def test_closed_api_answers_503(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch, token="") as (client, running):
        response = client.get("/api/v1/ping", headers=AUTH)
        assert response.status_code == 503
        assert response.json() == {"detail": "API disabled: API_TOKENS not configured"}
        assert response.headers["x-content-type-options"] == "nosniff"
        assert [r.error_message for r in _records(client, running)] == ["HTTP 503"]


def test_wrong_or_missing_token_answers_401(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch) as (client, running):
        for headers in ({}, {"Authorization": "Bearer nope"}):
            response = client.get("/api/v1/ping", headers=headers)
            assert response.status_code == 401
            assert response.json() == {"detail": "Invalid or missing API token"}
            assert response.headers["www-authenticate"] == "Bearer"
        assert [r.status for r in _records(client, running)] == ["error", "error"]


def test_valid_token_answers_200_and_is_recorded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch) as (client, running):
        response = client.get("/api/v1/ping?key=hidden", headers={**AUTH, "User-Agent": "probe"})
        assert response.status_code == 200
        assert response.json() == {"pong": "ok"}
        [record] = _records(client, running)
        assert (record.status, record.error_message) == ("ok", None)
        assert record.extra == {"kind": "api", "client_ip": "testclient", "user_agent": "probe", "path": "/api/v1/ping"}


def test_over_the_limit_answers_429_also_with_a_wrong_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch, info=ApiInfo("/api/v1", rate_limit="2/minute")) as (client, running):
        assert client.get("/api/v1/ping", headers=AUTH).status_code == 200
        assert client.get("/api/v1/ping").status_code == 401
        for headers in (AUTH, {"Authorization": "Bearer nope"}):
            response = client.get("/api/v1/ping", headers=headers)
            assert response.status_code == 429
            assert response.json() == {"detail": "rate limit exceeded"}
            assert int(response.headers["retry-after"]) >= 1
        assert len(_records(client, running)) == 4


def test_unparseable_rate_limit_lets_requests_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with _serving(tmp_path, monkeypatch, info=ApiInfo("/api/v1", rate_limit="1/minute")) as (client, running):
        running._web.config.update_many({"RATE_LIMIT": "often"})
        with caplog.at_level(logging.WARNING, logger="redberry_webkit.framework.api"):
            assert [client.get("/api/v1/ping", headers=AUTH).status_code for _ in range(3)] == [200, 200, 200]
        assert len([r for r in caplog.records if "not parseable" in r.getMessage()]) == 1
        # A blank value in the file means the declared default (1/minute here), not "no limit".
        path = running._web.config._env_path
        kept = [line for line in path.read_text(encoding="utf-8").splitlines() if not line.startswith("RATE_LIMIT=")]
        path.write_text("\n".join([*kept, "RATE_LIMIT="]) + "\n", encoding="utf-8")
        os.utime(path, (time.time() + 10, time.time() + 10))
        running._web.config.reload_if_stale()
        assert [client.get("/api/v1/ping", headers=AUTH).status_code for _ in range(3)] == [200, 429, 429]


def test_zero_rate_limit_means_no_limit_like_an_unparseable_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with _serving(tmp_path, monkeypatch, info=ApiInfo("/api/v1", rate_limit="1/minute")) as (client, running):
        running._web.config.update_many({"RATE_LIMIT": "0/minute"})
        with caplog.at_level(logging.WARNING, logger="redberry_webkit.framework.api"):
            assert [client.get("/api/v1/ping", headers=AUTH).status_code for _ in range(3)] == [200, 200, 200]
        assert len([r for r in caplog.records if "not parseable" in r.getMessage()]) == 1


def test_invalid_json_without_token_is_401_not_422(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch) as (client, _):
        headers = {"Content-Type": "application/json"}
        assert client.post("/api/v1/items", content=b"{oops", headers=headers).status_code == 401
        assert client.post("/api/v1/items", content=b"{oops", headers={**headers, **AUTH}).status_code == 422


def test_body_over_the_cap_answers_413(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch, info=ApiInfo("/api/v1", max_body_bytes=64)) as (client, running):
        response = client.post("/api/v1/items", json={"name": "x" * 100}, headers=AUTH)
        assert response.status_code == 413
        assert [r.error_message for r in _records(client, running)] == ["HTTP 413"]


def test_prefix_does_not_cover_a_longer_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch) as (client, running):
        assert client.get("/api/v10/ping").status_code == 404
        assert _records(client, running) == []
        assert client.get("/api/v1").status_code == 401


def test_guard_holds_behind_a_root_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch, root_path="/proxy") as (client, _):
        assert client.get("/proxy/api/v1/ping").status_code == 401
        assert client.get("/proxy/api/v1/ping", headers=AUTH).status_code == 200


def test_websocket_under_the_prefix_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with (
        _serving(tmp_path, monkeypatch) as (client, _),
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/api/v1/ws"),
    ):
        pass


def test_streaming_response_arrives_whole_and_is_recorded_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch) as (client, running):
        response = client.get("/api/v1/stream", headers=AUTH)
        assert response.text == "abc"
        assert [r.status for r in _records(client, running)] == ["ok"]


def test_exception_is_recorded_as_500(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch) as (client, running):
        response = client.get("/api/v1/boom", headers=AUTH)
        assert response.status_code == 500
        assert [r.error_message for r in _records(client, running)] == ["HTTP 500"]


def test_metrics_failure_does_not_break_the_response(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(record: MetricsRecord) -> None:
        raise OSError("disk full")

    with _serving(tmp_path, monkeypatch) as (client, running):
        monkeypatch.setattr(running._web.metrics, "record", broken)
        assert client.get("/api/v1/ping", headers=AUTH).status_code == 200


def test_banner_appears_on_home_and_disappears_with_a_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch, token="") as (client, running):
        client.cookies.update(running.session_cookie())
        html = client.get("/ui/?err=1").text
        assert '<div class="banner warn">' in html
        assert html.index(BANNER) < html.index("Broken") < html.index("Home body")
        assert BANNER not in client.get("/ui/other").text
        running._web.config.update_many({"API_TOKENS": " , "})
        assert BANNER in client.get("/ui/").text
        running._web.config.update_many({"API_TOKENS": "secret-token"})
        assert BANNER not in client.get("/ui/").text


# --- the API error format ------------------------------------------------------------------------

FORMATS = [ApiErrorFormat.DETAIL, ApiErrorFormat.OPENAI]


def _body(error_format: ApiErrorFormat, message: str, type: str) -> dict[str, Any]:
    """The error body of `error_format`; the type is sent only with OPENAI."""
    if error_format is ApiErrorFormat.OPENAI:
        return {"error": {"message": message, "type": type}}
    return {"detail": message}


def _malformed_status(error_format: ApiErrorFormat) -> int:
    return 400 if error_format is ApiErrorFormat.OPENAI else 422


def _api(error_format: ApiErrorFormat, **kwargs: Any) -> ApiInfo:
    return ApiInfo("/api/v1", error_format=error_format, **kwargs)


def test_error_format_defaults_to_detail_and_refuses_another_type() -> None:
    assert ApiInfo("/api/v1").error_format is ApiErrorFormat.DETAIL
    assert ApiInfo("/api/v1", error_format=ApiErrorFormat.OPENAI).error_format is ApiErrorFormat.OPENAI
    with pytest.raises(ValueError, match="error_format"):
        ApiInfo("/api/v1", error_format="openai")  # type: ignore[arg-type]


def test_malformed_status_of_each_format() -> None:
    assert (ApiErrorFormat.DETAIL.malformed_status, ApiErrorFormat.OPENAI.malformed_status) == (422, 400)


@pytest.mark.parametrize("error_format", FORMATS)
def test_wrong_token_answers_401_in_the_declared_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error_format: ApiErrorFormat
) -> None:
    with _serving(tmp_path, monkeypatch, info=_api(error_format)) as (client, _):
        response = client.get("/api/v1/ping")
        assert response.status_code == 401
        assert response.json() == _body(error_format, "Invalid or missing API token", "authentication_error")
        assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("error_format", FORMATS)
def test_closed_api_answers_503_in_the_declared_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error_format: ApiErrorFormat
) -> None:
    with _serving(tmp_path, monkeypatch, info=_api(error_format), token="") as (client, _):
        response = client.get("/api/v1/ping", headers=AUTH)
        assert response.status_code == 503
        assert response.json() == _body(error_format, "API disabled: API_TOKENS not configured", "service_unavailable")


@pytest.mark.parametrize("error_format", FORMATS)
def test_rate_limit_answers_429_in_the_declared_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error_format: ApiErrorFormat
) -> None:
    with _serving(tmp_path, monkeypatch, info=_api(error_format, rate_limit="1/minute")) as (client, _):
        assert client.get("/api/v1/ping", headers=AUTH).status_code == 200
        response = client.get("/api/v1/ping", headers=AUTH)
        assert response.status_code == 429
        assert response.json() == _body(error_format, "rate limit exceeded", "rate_limit_error")
        assert int(response.headers["retry-after"]) >= 1


@pytest.mark.parametrize("error_format", FORMATS)
def test_unknown_path_under_the_prefix_answers_404_in_the_declared_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error_format: ApiErrorFormat
) -> None:
    with _serving(tmp_path, monkeypatch, info=_api(error_format)) as (client, _):
        response = client.get("/api/v1/nope", headers=AUTH)
        assert response.status_code == 404
        assert response.json() == _body(error_format, "not found", "invalid_request_error")


@pytest.mark.parametrize("error_format", FORMATS)
def test_wrong_method_under_the_prefix_answers_405_with_allow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error_format: ApiErrorFormat
) -> None:
    with _serving(tmp_path, monkeypatch, info=_api(error_format)) as (client, _):
        response = client.post("/api/v1/ping", headers=AUTH)
        assert response.status_code == 405
        assert response.json() == _body(error_format, "method not allowed", "invalid_request_error")
        assert "GET" in response.headers["allow"]


@pytest.mark.parametrize("error_format", FORMATS)
def test_body_over_the_cap_answers_413_in_the_declared_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error_format: ApiErrorFormat
) -> None:
    with _serving(tmp_path, monkeypatch, info=_api(error_format, max_body_bytes=64)) as (client, _):
        response = client.post("/api/v1/items", json={"name": "x" * 100}, headers=AUTH)
        assert response.status_code == 413
        assert response.json() == _body(error_format, "request body too large", "invalid_request_error")


@pytest.mark.parametrize("error_format", FORMATS)
def test_validation_error_answers_the_malformed_status_of_the_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error_format: ApiErrorFormat
) -> None:
    with _serving(tmp_path, monkeypatch, info=_api(error_format)) as (client, _):
        response = client.post("/api/v1/items", json={"count": 1}, headers=AUTH)
        assert response.status_code == _malformed_status(error_format)
        assert response.json() == _body(error_format, "name: Field required", "invalid_request_error")


@pytest.mark.parametrize("error_format", FORMATS)
def test_invalid_json_body_answers_the_malformed_status_of_the_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error_format: ApiErrorFormat
) -> None:
    with _serving(tmp_path, monkeypatch, info=_api(error_format)) as (client, _):
        response = client.post("/api/v1/items", content=b"{oops", headers={**AUTH, "Content-Type": "application/json"})
        assert response.status_code == _malformed_status(error_format)
        assert response.json() == _body(error_format, "invalid JSON body", "invalid_request_error")


@pytest.mark.parametrize("error_format", FORMATS)
def test_app_raised_422_keeps_its_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error_format: ApiErrorFormat
) -> None:
    with _serving(tmp_path, monkeypatch, info=_api(error_format)) as (client, _):
        response = client.get("/api/v1/unprocessable", headers=AUTH)
        assert response.status_code == 422
        assert response.json() == _body(error_format, "nope", "invalid_request_error")


@pytest.mark.parametrize("error_format", FORMATS)
def test_api_error_keeps_its_status_and_type(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error_format: ApiErrorFormat
) -> None:
    with _serving(tmp_path, monkeypatch, info=_api(error_format)) as (client, _):
        response = client.get("/api/v1/conflict", headers=AUTH)
        assert response.status_code == 409
        assert response.json() == _body(error_format, "x", "conflict_error")


@pytest.mark.parametrize("error_format", FORMATS)
def test_plain_http_exception_gets_the_default_type(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error_format: ApiErrorFormat
) -> None:
    with _serving(tmp_path, monkeypatch, info=_api(error_format)) as (client, _):
        response = client.get("/api/v1/forbidden", headers=AUTH)
        assert response.status_code == 403
        assert response.json() == _body(error_format, "forbidden", "permission_error")


@pytest.mark.parametrize("error_format", FORMATS)
def test_unhandled_exception_answers_500_without_the_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error_format: ApiErrorFormat
) -> None:
    with _serving(tmp_path, monkeypatch, info=_api(error_format)) as (client, _):
        response = client.get("/api/v1/boom", headers=AUTH)
        assert response.status_code == 500
        assert response.json() == _body(error_format, "internal server error", "internal_error")
        assert "boom" not in response.text


def test_404_outside_the_prefix_stays_a_plain_detail_with_openai(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _serving(tmp_path, monkeypatch, info=_api(ApiErrorFormat.OPENAI)) as (client, _):
        response = client.get("/no/such/path")
        assert response.status_code == 404
        assert response.json() == {"detail": "not found"}


# --- several prefixes ----------------------------------------------------------------------------

TWO_PREFIXES = ApiInfo("/api/v1", extra_prefixes=("/completion",))
PATTERN = "/api/v1/*, /completion/*"


def _root_router() -> APIRouter:
    router = APIRouter()

    @router.post("")
    async def root() -> dict[str, str]:
        return {"route": "root"}

    return router


def _catch_all_router() -> APIRouter:
    router = APIRouter()

    @router.get("/{rest:path}")
    async def catch_all(rest: str) -> dict[str, str]:
        return {"rest": rest}

    return router


def test_prefixes_are_the_main_one_then_the_extras_in_order() -> None:
    info = ApiInfo("/v1", extra_prefixes=("/completion", "/props"))
    assert info.prefixes == ("/v1", "/completion", "/props")
    assert info.prefix_pattern == "/v1/*, /completion/*, /props/*"


def test_one_prefix_keeps_the_pattern_of_today() -> None:
    info = ApiInfo("/v1")
    assert (info.prefixes, info.prefix_pattern) == (("/v1",), "/v1/*")


def test_any_sequence_of_extra_prefixes_is_stored_as_a_tuple() -> None:
    info = ApiInfo("/v1", extra_prefixes=["/completion", "/props"])  # type: ignore[arg-type]
    assert info.extra_prefixes == ("/completion", "/props")
    assert info.prefixes == ("/v1", "/completion", "/props")


def test_a_bare_string_is_not_a_sequence_of_extra_prefixes() -> None:
    with pytest.raises(ValueError, match="ApiInfo.extra_prefixes"):
        ApiInfo("/v1", extra_prefixes="/completion")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "extra",
    [
        "completion",
        "/completion/",
        "/",
        "/a/../b",
        "//a",
        "/ui",
        "/ui/api",
        "/auth",
        "/login",
        "/health",
        "/mcp/x",
        "/docs",
        "/a{id}",
        "/a?x",
        "/a#x",
        "/a%20",
        "/a\\b",
        "/a b",
        "/a\x00",
        "/a\x7f",
    ],
)
def test_bad_extra_prefix_is_refused(extra: str) -> None:
    with pytest.raises(ValueError, match="ApiInfo.prefix"):
        ApiInfo("/v1", extra_prefixes=(extra,))


@pytest.mark.parametrize(
    ("prefix", "extras", "message"),
    [
        ("/v1", ("/v1",), "ApiInfo prefixes overlap: '/v1' and '/v1'"),
        ("/v1", ("/v1/x",), "ApiInfo prefixes overlap: '/v1' and '/v1/x'"),
        ("/v1/x", ("/v1",), "ApiInfo prefixes overlap: '/v1' and '/v1/x'"),
        ("/v1", ("/completion", "/completion"), "ApiInfo prefixes overlap: '/completion' and '/completion'"),
        ("/v1", ("/completion", "/completion/x"), "ApiInfo prefixes overlap: '/completion' and '/completion/x'"),
    ],
)
def test_overlapping_prefixes_are_refused(prefix: str, extras: tuple[str, ...], message: str) -> None:
    with pytest.raises(ValueError) as excinfo:
        ApiInfo(prefix, extra_prefixes=extras)
    assert str(excinfo.value) == message


def test_a_longer_name_is_not_an_overlap() -> None:
    assert ApiInfo("/v1", extra_prefixes=("/v10", "/completion")).prefixes == ("/v1", "/v10", "/completion")


def test_the_same_route_answers_under_every_prefix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch, info=TWO_PREFIXES) as (client, _):
        for prefix in ("/api/v1", "/completion"):
            response = client.get(f"{prefix}/ping", headers=AUTH)
            assert response.status_code == 200
            assert response.json() == {"pong": "ok"}


def test_missing_token_under_an_extra_prefix_answers_401(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch, info=TWO_PREFIXES) as (client, _):
        response = client.get("/completion/ping")
        assert response.status_code == 401
        assert response.json() == {"detail": "Invalid or missing API token"}
        assert response.headers["www-authenticate"] == "Bearer"


def test_rate_limit_is_shared_between_the_prefixes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    info = ApiInfo("/api/v1", rate_limit="2/minute", extra_prefixes=("/completion", "/props"))
    with _serving(tmp_path, monkeypatch, info=info) as (client, _):
        assert client.get("/api/v1/ping", headers=AUTH).status_code == 200
        assert client.get("/props/ping", headers=AUTH).status_code == 200
        for path in ("/api/v1/ping", "/props/ping", "/completion/ping"):
            response = client.get(path, headers=AUTH)
            assert response.status_code == 429
            assert response.json() == {"detail": "rate limit exceeded"}


def test_metrics_rows_hold_the_real_path_of_each_prefix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch, info=TWO_PREFIXES) as (client, running):
        assert client.get("/completion/ping", headers=AUTH).status_code == 200
        assert client.get("/api/v1/ping", headers=AUTH).status_code == 200
        paths = sorted(str(record.extra["path"]) for record in _records(client, running) if record.extra)
        assert paths == ["/api/v1/ping", "/completion/ping"]


def test_a_route_with_an_empty_path_answers_under_every_prefix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch, info=TWO_PREFIXES, router=_root_router()) as (client, _):
        for prefix in ("/api/v1", "/completion"):
            response = client.post(prefix, headers=AUTH)
            assert response.status_code == 200
            assert response.json() == {"route": "root"}


def test_a_catch_all_route_works_under_an_extra_prefix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch, info=TWO_PREFIXES, router=_catch_all_router()) as (client, _):
        for prefix in ("/api/v1", "/completion"):
            response = client.get(f"{prefix}/chat/completions", headers=AUTH)
            assert response.status_code == 200
            assert response.json() == {"rest": "chat/completions"}


def test_an_unknown_path_under_an_extra_prefix_answers_404_in_the_declared_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    info = ApiInfo("/api/v1", error_format=ApiErrorFormat.OPENAI, extra_prefixes=("/completion",))
    with _serving(tmp_path, monkeypatch, info=info) as (client, _):
        response = client.get("/completion/nope", headers=AUTH)
        assert response.status_code == 404
        assert response.json() == _body(ApiErrorFormat.OPENAI, "not found", "invalid_request_error")


def test_the_banner_names_every_prefix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch, info=TWO_PREFIXES, token="") as (client, running):
        client.cookies.update(running.session_cookie())
        html = client.get("/ui/").text
        assert f"{BANNER}, ogni chiamata riceve 503 ({PATTERN}). Imposta almeno un token in Impostazioni." in html


def test_the_config_help_names_every_prefix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    running = _build(tmp_path, monkeypatch, TWO_PREFIXES)
    fields = {field.key: field for field in running._web.spec.config_fields}
    assert PATTERN in fields["API_TOKENS"].help
    assert PATTERN in fields["RATE_LIMIT"].help


def test_the_openapi_schema_has_no_duplicate_operation_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        running = _build(tmp_path, monkeypatch, TWO_PREFIXES, dev=True)
        running._web.config.update_many({"API_TOKENS": "secret-token"})
        with TestClient(running.asgi) as client:
            response = client.get("/openapi.json")
    assert response.status_code == 200
    assert [str(w.message) for w in caught if "Operation ID" in str(w.message)] == []
    paths = response.json()["paths"]
    assert "/api/v1/ping" in paths
    assert "/completion/ping" in paths


@pytest.mark.parametrize("prefix", ["/completion", "/completion/mcp"])
def test_an_mcp_path_under_an_extra_prefix_refuses_the_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prefix: str
) -> None:
    with pytest.raises(ValueError, match="collides with the API prefix"):
        _build(tmp_path, monkeypatch, TWO_PREFIXES, mcp_path=prefix)
