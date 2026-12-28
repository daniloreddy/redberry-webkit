from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from pydantic import BaseModel

from redberry_webkit.body_limit import DEFAULT_MAX_BODY_BYTES
from redberry_webkit.bootstrap import AppSpec, WebApp, create_app

TOO_LARGE = {"detail": "request body too large"}


class Item(BaseModel):
    name: str


def _app(root: Path, monkeypatch: pytest.MonkeyPatch, cap: int | Callable[[], int] | None = None) -> WebApp:
    (root / "static").mkdir(exist_ok=True)
    (root / ".env").write_text("", encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(root / ".env"))
    spec = AppSpec(name="Probe", slug="probe", project_root=root, nav_items=[], config_fields=[])
    if cap is not None:
        spec.max_body_bytes = cap
    web = create_app(spec)

    @web.app.post("/raw")
    @web.app.post("/mcp")
    async def raw(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    @web.app.post("/item")
    async def item(body: Item) -> dict[str, str]:
        return {"name": body.name}

    @web.app.post("/unread")
    async def unread() -> dict[str, str]:
        return {"message": "ok"}

    return web


def _chunks(size: int) -> Iterator[bytes]:
    for _ in range(size):
        yield b"x"


def test_body_at_the_limit_is_accepted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(_app(tmp_path, monkeypatch, 10).app)
    assert client.post("/raw", content=b"x" * 10).json() == {"size": 10}
    assert client.post("/raw", content=_chunks(10)).json() == {"size": 10}


def test_declared_and_chunked_bodies_over_the_limit_are_413(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(_app(tmp_path, monkeypatch, 10).app)
    for response in (client.post("/raw", content=b"x" * 11), client.post("/raw", content=_chunks(11))):
        assert response.status_code == 413
        assert response.json() == TOO_LARGE


def test_body_parsed_by_fastapi_is_413_not_400(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(_app(tmp_path, monkeypatch, 10).app)
    response = client.post("/item", json={"name": "x" * 20})
    assert response.status_code == 413
    assert response.json() == TOO_LARGE


def test_login_form_is_capped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(_app(tmp_path, monkeypatch, 10).app, headers={"Sec-Fetch-Site": "same-origin"})
    assert client.post("/auth/login", data={"password": "x" * 20}).status_code == 413


def test_callable_limit_is_read_on_every_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    caps = [10]
    client = TestClient(_app(tmp_path, monkeypatch, lambda: caps[0]).app)
    assert client.post("/raw", content=b"x" * 11).status_code == 413
    caps[0] = 11
    assert client.post("/raw", content=b"x" * 11).status_code == 200


def test_mcp_path_and_unread_bodies_are_not_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(_app(tmp_path, monkeypatch, 10).app)
    assert client.post("/mcp", content=b"x" * 11).json() == {"size": 11}
    assert client.post("/unread", content=b"x" * 11).status_code == 200


def test_default_limit_is_4_mib(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(_app(tmp_path, monkeypatch).app)
    assert DEFAULT_MAX_BODY_BYTES == 4 * 1024 * 1024
    assert client.post("/raw", content=b"x" * (DEFAULT_MAX_BODY_BYTES + 1)).status_code == 413
