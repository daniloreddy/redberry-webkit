"""The example app, copied to a temporary folder and tested like a real application."""

from __future__ import annotations

import importlib
import re
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from redberry_webkit.framework import ui_violations

EXAMPLE = Path(__file__).resolve().parent.parent / "_examples" / "basic"
SAME_ORIGIN = {"Sec-Fetch-Site": "same-origin"}
TOKEN = {"Authorization": "Bearer secret-token"}


def _forget_app_modules() -> None:
    for name in [name for name in sys.modules if name == "app" or name.startswith("app.")]:
        del sys.modules[name]


@pytest.fixture
def running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    root = tmp_path / "basic"
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns("data", "__pycache__", ".env"))
    env_file = tmp_path / "test.env"
    env_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env_file))
    for name in ("DEV", "TZ", "API_TOKENS", "RATE_LIMIT", "HOME_NOTICE", "REFRESH_INTERVAL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sys, "path", [str(root), *sys.path])
    _forget_app_modules()
    try:
        yield importlib.import_module("app.main").running
    finally:
        _forget_app_modules()


@pytest.fixture
def client(running: Any) -> Iterator[TestClient]:
    with TestClient(running.asgi) as test_client:
        test_client.cookies.update(running.session_cookie())
        yield test_client


def _names(client: TestClient, query: str = "") -> list[str]:
    response = client.get(f"/ui/items{query}")
    assert response.status_code == 200
    return re.findall(r'<tr><td>([^<]*)</td><td class="wk-right wk-num">', response.text)


def _post(client: TestClient, path: str, data: dict[str, str] | None = None) -> Any:
    return client.post(path, data=data or {}, headers=SAME_ORIGIN, follow_redirects=False)


def test_every_page_is_clean(running: Any, client: TestClient) -> None:
    assert running.page_hrefs() == ["/ui/", "/ui/items", "/ui/catalog", "/ui/config"]
    for href in running.page_hrefs():
        response = client.get(href)
        assert response.status_code == 200, href
        assert ui_violations(response.text, running.custom_components) == [], href


def test_fragments_and_catalog_actions(running: Any, client: TestClient) -> None:
    for path in ("/ui/requests", "/ui/catalog/clock"):
        response = client.get(path)
        assert response.status_code == 200
        assert 'id="wk-live"' in response.text
        assert ui_violations(response.text, running.custom_components) == []
    assert "Controllo completato." in _post(client, "/ui/catalog/check").text
    assert "Ciao Ada" in _post(client, "/ui/catalog/greet", {"who": "Ada"}).text
    assert _post(client, "/ui/catalog/notify").status_code == 303
    assert _post(client, "/ui/catalog", {"name": "Ada"}).status_code == 303
    invalid = _post(client, "/ui/catalog", {"name": ""})
    assert "Il nome è obbligatorio." in invalid.text
    assert ui_violations(invalid.text, running.custom_components) == []


def test_home_notice_shows_only_when_set(client: TestClient) -> None:
    assert "Chiusura alle 18" not in client.get("/ui/").text
    assert _post(client, "/ui/config", {"HOME_NOTICE": "Chiusura alle 18"}).status_code == 303
    assert "Chiusura alle 18" in client.get("/ui/").text
    assert _post(client, "/ui/config", {"HOME_NOTICE": "   "}).status_code == 303
    assert "Chiusura alle 18" in client.get("/ui/").text


def test_add_and_delete_an_item(client: TestClient) -> None:
    added = _post(client, "/ui/items", {"name": "Zenzero", "quantity": "7"})
    assert (added.status_code, added.headers["location"]) == (303, "/ui/items")
    assert _names(client, "?q=Zenzero") == ["Zenzero"]
    row = client.get("/ui/items?q=Zenzero").text
    match = re.search(r'action="(/ui/items/\d+/delete)"', row)
    assert match is not None
    assert "data-wk-confirm=" in row
    assert _post(client, match.group(1)).status_code == 303
    assert _names(client, "?q=Zenzero") == []


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"name": "mele", "quantity": "1"}, "Esiste già un articolo con questo nome."),
        ({"name": " ", "quantity": "1"}, "Il nome è obbligatorio"),
        ({"name": "Limoni", "quantity": "-1"}, "La quantità è un numero intero"),
    ],
)
def test_form_error(running: Any, client: TestClient, data: dict[str, str], message: str) -> None:
    response = _post(client, "/ui/items", data)
    assert response.status_code == 200
    assert message in response.text
    assert ui_violations(response.text, running.custom_components) == []
    assert _names(client, "?q=Limoni") == []
    assert _names(client, "?q=Mele") == ["Mele"]


def test_search_sorting_and_pager_change_the_rows(client: TestClient) -> None:
    first = _names(client)
    assert first == ["Albicocche", "Arance", "Banane", "Ciliegie", "Fichi"]
    assert _names(client, "?q=an") == ["Arance", "Banane"]
    assert _names(client, "?sort=name&dir=desc")[0] == "Uva"
    assert _names(client, "?sort=quantity&dir=asc")[:2] == ["Fichi", "Ciliegie"]
    assert _names(client, "?page=2") == ["Fragole", "Kiwi", "Mele", "Pere", "Pesche"]
    assert len(_names(client, "?per_page=25")) == 12
    assert _names(client, "?page=abc&per_page=7&sort=nope") == first


def test_api_with_and_without_a_token(running: Any, client: TestClient) -> None:
    assert client.get("/api/v1/items", headers=TOKEN).status_code == 503
    # No public way to set a config value from a test: write it as the settings page does.
    saved = _post(client, "/ui/config", {"API_TOKENS": "secret-token"})
    assert saved.status_code == 303
    assert client.get("/api/v1/items").status_code == 401
    assert client.post("/api/v1/items", json={"name": "Cachi", "quantity": 2}).status_code == 401

    created = client.post("/api/v1/items", json={"name": "Cachi", "quantity": 2}, headers=TOKEN)
    assert created.status_code == 201
    assert created.json()["name"] == "Cachi"
    assert client.post("/api/v1/items", json={"name": "cachi", "quantity": 2}, headers=TOKEN).status_code == 409
    assert client.post("/api/v1/items", json={"name": " ", "quantity": 2}, headers=TOKEN).status_code == 422
    listed = client.get("/api/v1/items", headers=TOKEN)
    assert listed.status_code == 200
    assert "Cachi" in [item["name"] for item in listed.json()]
    assert _names(client, "?q=Cachi") == ["Cachi"]
    assert "/api/v1/items" in client.get("/ui/requests").text


MCP_SEED = [
    "Albicocche",
    "Arance",
    "Banane",
    "Ciliegie",
    "Fichi",
    "Fragole",
    "Kiwi",
    "Mele",
    "Pere",
    "Pesche",
    "Prugne",
    "Uva",
]


def test_notify_test_button_without_channels(client: TestClient) -> None:
    assert "Invia notifica di prova" in client.get("/ui/config").text
    response = _post(client, "/ui/config/notify-test")
    assert response.status_code == 200
    assert "Nessun canale configurato" in response.text


def test_mcp_items_list_tool(client: TestClient) -> None:
    assert _post(client, "/ui/config", {"MCP_AUTH_TOKENS": "mcp-token"}).status_code == 303
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "example_items_list", "arguments": {}},
    }
    accept = {"Accept": "application/json, text/event-stream"}
    assert client.post("/mcp", json=body, headers=accept).status_code == 401

    response = client.post("/mcp", json=body, headers={**accept, "Authorization": "Bearer mcp-token"})
    assert response.status_code == 200
    result = response.json()["result"]
    assert result["isError"] is False
    assert [item["name"] for item in result["structuredContent"]["items"]] == MCP_SEED
