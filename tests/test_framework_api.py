"""The declared JSON API: ApiInfo, the guard (metrics, rate limit, token), body cap and the closed-API banner."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi import APIRouter, WebSocket
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel
from starlette.websockets import WebSocketDisconnect

from redberry_webkit.framework import (
    ApiInfo,
    AppContext,
    AppInfo,
    PageRequest,
    PageResponse,
    RunningApp,
    WebkitApp,
    build,
    ui,
)
from redberry_webkit.metrics import MetricsRecord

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

    @router.websocket("/ws")
    async def ws(socket: WebSocket) -> None:
        await socket.accept()

    return router


async def _home(req: PageRequest) -> PageResponse:
    return req.render(ui.text("Home body"), error="Broken" if req.query("err") else None)


class _ApiApp(WebkitApp):
    def __init__(self, root: Path, info: ApiInfo | None, *, register_router: bool = True) -> None:
        self._root = root
        self._info = info
        self._register_router = register_router

    def info(self) -> AppInfo:
        return AppInfo("Probe App", "probe_app", self._root)

    def api(self) -> ApiInfo | None:
        return self._info

    def register(self, ctx: AppContext) -> None:
        ctx.page("/", "Home", "home", _home)
        ctx.page("/other", "Other", "list", _home)
        if self._register_router:
            ctx.api(_router())


def _build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, info: ApiInfo | None, *, register_router: bool = True
) -> RunningApp:
    env_file = tmp_path / "test.env"
    env_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env_file))
    for name in ("DEV", "API_TOKENS", "RATE_LIMIT"):
        monkeypatch.delenv(name, raising=False)
    root = tmp_path / "project"
    root.mkdir(exist_ok=True)
    return build(_ApiApp(root, info, register_router=register_router))


@contextmanager
def _serving(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    info: ApiInfo | None = None,
    token: str = "secret-token",
    root_path: str = "",
) -> Iterator[tuple[TestClient, RunningApp]]:
    running = _build(tmp_path, monkeypatch, info or ApiInfo("/api/v1"))
    if token:
        running._web.config.update_many({"API_TOKENS": token})
    with TestClient(running.asgi, raise_server_exceptions=False, root_path=root_path) as client:
        yield client, running


def _records(running: RunningApp) -> list[MetricsRecord]:
    return asyncio.run(running._web.metrics.get_history())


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
        assert [r.error_message for r in _records(running)] == ["HTTP 503"]


def test_wrong_or_missing_token_answers_401(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch) as (client, running):
        for headers in ({}, {"Authorization": "Bearer nope"}):
            response = client.get("/api/v1/ping", headers=headers)
            assert response.status_code == 401
            assert response.json() == {"detail": "Invalid or missing API token"}
            assert response.headers["www-authenticate"] == "Bearer"
        assert [r.status for r in _records(running)] == ["error", "error"]


def test_valid_token_answers_200_and_is_recorded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch) as (client, running):
        response = client.get("/api/v1/ping?key=hidden", headers={**AUTH, "User-Agent": "probe"})
        assert response.status_code == 200
        assert response.json() == {"pong": "ok"}
        [record] = _records(running)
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
        assert len(_records(running)) == 4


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
        assert [r.error_message for r in _records(running)] == ["HTTP 413"]


def test_prefix_does_not_cover_a_longer_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch) as (client, running):
        assert client.get("/api/v10/ping").status_code == 404
        assert _records(running) == []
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
        assert [r.status for r in _records(running)] == ["ok"]


def test_exception_is_recorded_as_500(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(tmp_path, monkeypatch) as (client, running):
        response = client.get("/api/v1/boom", headers=AUTH)
        assert response.status_code == 500
        assert [r.error_message for r in _records(running)] == ["HTTP 500"]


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
