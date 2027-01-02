from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi import Depends, HTTPException, Request, Response
from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError

from redberry_webkit.bootstrap import (
    AppSpec,
    WebApp,
    _boot_port,
    body_error_detail,
    create_app,
    run,
    validation_detail,
)
from redberry_webkit.web import ConfigField, FieldType, NavItem, icon, metrics_retention_field

SAME_ORIGIN = {"Sec-Fetch-Site": "same-origin"}


def _spec(root: Path, **kwargs: object) -> AppSpec:
    (root / "static").mkdir(exist_ok=True)
    return AppSpec(
        name="Probe App",
        slug="probe_app",
        project_root=root,
        nav_items=[NavItem("Dashboard", "/ui/", icon("home"))],
        config_fields=[
            ConfigField("REFRESH_ENABLED", "Auto-refresh", type=FieldType.BOOL),
            ConfigField("REFRESH_INTERVAL", "Intervallo", type=FieldType.NUMBER),
            ConfigField("RATE_LIMIT", "Rate limit"),
            ConfigField("SMTP_TOKEN", "Token SMTP", password=True),
            metrics_retention_field(),
        ],
        **kwargs,  # type: ignore[arg-type]
    )


@pytest.fixture
def web(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> WebApp:
    env_file = tmp_path / ".env"
    env_file.write_text("RATE_LIMIT=20/minute\n", encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env_file))
    monkeypatch.delenv("DEV", raising=False)
    monkeypatch.delenv("DATA_DIR", raising=False)
    w = create_app(_spec(tmp_path))

    @w.app.get("/api/v1/example")
    @w.limiter.limit(lambda: w.config.get("RATE_LIMIT", "20/minute"))
    async def example(request: Request, token: str | None = Depends(w.verify_api_token)) -> dict[str, str]:
        return {"message": "ok"}

    return w


@pytest.fixture
def client(web: WebApp) -> Iterator[TestClient]:
    # Context manager so the lifespan (metrics.init_db, background loops) runs.
    with TestClient(web.app, headers=SAME_ORIGIN) as c:
        yield c


def _login(client: TestClient, web: WebApp) -> None:
    web.auth.set_password("test-password-123")
    client.post("/auth/login", data={"password": "test-password-123"}, follow_redirects=False)


def test_health(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}


def test_root_redirects_to_ui(client: TestClient) -> None:
    response = client.get("/", follow_redirects=False)
    assert response.status_code in (302, 307)
    assert response.headers["location"].endswith("/ui/")


def test_ui_requires_auth_redirects_to_login(client: TestClient) -> None:
    response = client.get("/ui/config", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "/login"


def test_ui_htmx_request_with_expired_session_gets_hx_redirect(client: TestClient) -> None:
    response = client.get("/ui/config", headers={"HX-Request": "true"}, follow_redirects=False)
    assert response.status_code == 200
    assert response.headers["HX-Redirect"] == "/login"
    assert response.text == ""


def test_ui_request_without_htmx_header_still_redirects(client: TestClient) -> None:
    response = client.get("/ui/config", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "/login"


def test_docs_disabled_when_not_dev(client: TestClient) -> None:
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_security_headers_on_every_response(client: TestClient) -> None:
    for path in ("/health", "/login", "/ui/", "/ui/_assets/app.css"):
        response = client.get(path, follow_redirects=False)
        assert response.headers["X-Content-Type-Options"] == "nosniff", path
        assert response.headers["X-Frame-Options"] == "DENY", path


def test_security_headers_keep_a_route_own_value(web: WebApp) -> None:
    @web.app.get("/embeddable")
    async def embeddable() -> Response:
        return Response("ok", headers={"X-Frame-Options": "SAMEORIGIN"})

    with TestClient(web.app) as c:
        assert c.get("/embeddable").headers["X-Frame-Options"] == "SAMEORIGIN"


@pytest.mark.parametrize("path", ["/auth/login", "/auth/logout", "/ui/config"])
def test_cross_origin_post_is_refused(client: TestClient, path: str) -> None:
    response = client.post(path, headers={"Sec-Fetch-Site": "cross-site"})
    assert response.status_code == 403
    assert response.json() == {"detail": "Richiesta rifiutata: origine non valida"}
    assert response.headers["X-Frame-Options"] == "DENY"


def test_post_without_origin_headers_is_refused(web: WebApp) -> None:
    with TestClient(web.app) as c:
        assert c.post("/auth/login").status_code == 403


def test_matching_origin_is_accepted_without_sec_fetch_site(web: WebApp) -> None:
    with TestClient(web.app) as c:
        response = c.post("/auth/logout", headers={"Origin": "http://testserver"}, follow_redirects=False)
    assert response.status_code == 303


def test_api_routes_skip_the_origin_check(web: WebApp) -> None:
    @web.app.post("/api/v1/hook")
    async def hook() -> dict[str, str]:
        return {"ok": "yes"}

    with TestClient(web.app) as c:
        assert c.post("/api/v1/hook", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 200


def test_cookie_name_derives_from_slug(web: WebApp) -> None:
    assert web.auth.cookie_name == "probe_app_session"


def test_login_flow(client: TestClient, web: WebApp) -> None:
    web.auth.set_password("test-password-123")
    response = client.post("/auth/login", data={"password": "test-password-123"}, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/ui/"
    assert web.auth.cookie_name in response.cookies


def test_login_wrong_password(client: TestClient, web: WebApp) -> None:
    web.auth.set_password("test-password-123")
    response = client.post("/auth/login", data={"password": "wrong"}, follow_redirects=False)
    assert response.status_code == 303
    assert "error=invalid" in response.headers["location"]


@pytest.mark.parametrize("data", [{"password": ""}, {}])
def test_login_empty_or_missing_password_redirects_to_login(
    client: TestClient, web: WebApp, data: dict[str, str]
) -> None:
    web.auth.set_password("test-password-123")
    response = client.post("/auth/login", data=data, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login?error=invalid"


def test_login_without_password_configured(client: TestClient) -> None:
    response = client.post("/auth/login", data={"password": "x"}, follow_redirects=False)
    assert "error=nopassword" in response.headers["location"]


def test_logout_clears_cookie(client: TestClient, web: WebApp) -> None:
    _login(client, web)
    response = client.post("/auth/logout", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_login_page_and_assets_render_without_auth(client: TestClient) -> None:
    page = client.get("/login", params={"error": "invalid"})
    assert page.status_code == 200
    assert "Password errata." in page.text
    assert 'action="/auth/login"' in page.text
    assert client.get("/ui/_assets/app.css").status_code == 200
    assert client.get("/ui/_assets/app.js").status_code == 200
    assert client.get("/ui/_assets/htmx.min.js").status_code == 200
    assert client.get("/ui/_assets/echarts.min.js").status_code == 200


def test_example_endpoint_ok_and_rate_limited(client: TestClient, web: WebApp) -> None:
    web.config.update_many({"RATE_LIMIT": "2/minute", "API_TOKENS": "abc123"})
    headers = {"Authorization": "Bearer abc123"}
    for _ in range(2):
        assert client.get("/api/v1/example", headers=headers).status_code == 200
    response = client.get("/api/v1/example", headers=headers)
    assert response.status_code == 429
    assert response.json() == {"detail": "rate limit exceeded: 2 per 1 minute"}


def test_rate_limit_runs_before_the_token_check(client: TestClient, web: WebApp) -> None:
    web.config.update_many({"RATE_LIMIT": "2/minute", "API_TOKENS": "abc123"})
    wrong = {"Authorization": "Bearer nope"}
    codes = [client.get("/api/v1/example", headers=wrong).status_code for _ in range(3)]
    assert codes == [401, 401, 429]


def test_rate_limit_counts_a_valid_request_once(client: TestClient, web: WebApp) -> None:
    web.config.update_many({"RATE_LIMIT": "3/minute", "API_TOKENS": "abc123"})
    good = {"Authorization": "Bearer abc123"}
    codes = [client.get("/api/v1/example", headers=good).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


def test_api_closed_while_api_tokens_unset(client: TestClient, web: WebApp) -> None:
    detail = {"detail": "API disabled: API_TOKENS not configured"}
    for headers in ({}, {"Authorization": "Bearer abc123"}):
        response = client.get("/api/v1/example", headers=headers)
        assert response.status_code == 503
        assert response.json() == detail


class Item(BaseModel):
    name: str
    count: int


def test_validation_error_is_a_detail_string(web: WebApp) -> None:
    @web.app.post("/api/v1/items")
    async def items(item: Item) -> dict[str, str]:
        return {"name": item.name}

    with TestClient(web.app) as c:
        missing = c.post("/api/v1/items", json={"count": 1})
        wrong_type = c.post("/api/v1/items", json={"name": "a", "count": "x"})
        bad_json = c.post("/api/v1/items", content=b"{", headers={"Content-Type": "application/json"})
    assert missing.status_code == 422
    assert missing.json() == {"detail": "name: Field required"}
    assert wrong_type.json()["detail"].startswith("count: ")
    assert bad_json.status_code == 422
    assert bad_json.json() == {"detail": "invalid JSON body"}


class _Mail(BaseModel):
    body: str


def test_validation_detail_keeps_field_named_like_request_part() -> None:
    with pytest.raises(ValidationError) as exc_info:
        _Mail.model_validate({})
    errors = exc_info.value.errors()
    assert validation_detail(errors, strip_request_part=False) == "body: Field required"
    assert validation_detail([{**errors[0], "loc": ("body", "body")}]) == "body: Field required"


def test_body_error_detail() -> None:
    with pytest.raises(ValidationError) as exc_info:
        _Mail.model_validate({})
    assert body_error_detail(exc_info.value) == "body: Field required"
    with pytest.raises(ValidationError) as json_info:
        _Mail.model_validate_json("{nope")
    assert body_error_detail(json_info.value) == "invalid JSON body"
    assert body_error_detail(ValueError("Expecting value")) == "invalid JSON body"


def test_unhandled_error_is_a_json_500(web: WebApp) -> None:
    @web.app.get("/api/v1/boom")
    async def boom() -> None:
        raise RuntimeError("secret internals")

    with TestClient(web.app, raise_server_exceptions=False) as c:
        response = c.get("/api/v1/boom")
    assert response.status_code == 500
    assert response.json() == {"detail": "internal server error"}


def test_http_exception_keeps_fastapi_detail(client: TestClient) -> None:
    response = client.get("/api/v1/missing")
    assert response.status_code == 404
    assert response.json() == {"detail": "not found"}


def test_unknown_path_outside_ui_is_lower_case_404(client: TestClient) -> None:
    response = client.get("/no/such/path")
    assert response.status_code == 404
    assert response.json() == {"detail": "not found"}


def test_unknown_ui_path_with_session_is_lower_case_404(client: TestClient, web: WebApp) -> None:
    _login(client, web)
    response = client.get("/ui/nope")
    assert response.status_code == 404
    assert response.json() == {"detail": "not found"}


def test_missing_file_under_static_is_lower_case_404(client: TestClient) -> None:
    response = client.get("/ui/_static/nope.css")
    assert response.status_code == 404
    assert response.json() == {"detail": "not found"}


def test_wrong_method_on_health_is_lower_case_405_with_allow(client: TestClient) -> None:
    response = client.post("/health")
    assert response.status_code == 405
    assert response.json() == {"detail": "method not allowed"}
    assert response.headers["allow"]


def test_project_route_keeps_its_own_404_detail(client: TestClient, web: WebApp) -> None:
    @web.app.get("/api/v1/gone")
    async def gone() -> None:
        raise HTTPException(404, "item missing")

    with TestClient(web.app, headers=SAME_ORIGIN, raise_server_exceptions=False) as c:
        response = c.get("/api/v1/gone")
    assert response.status_code == 404
    assert response.json() == {"detail": "item missing"}


def test_bearer_token_enforced_when_configured(client: TestClient, web: WebApp) -> None:
    web.config.update_many({"API_TOKENS": "abc123"})
    unauthorized = client.get("/api/v1/example")
    assert unauthorized.status_code == 401
    assert unauthorized.json() == {"detail": "Invalid or missing API token"}
    assert client.get("/api/v1/example", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/v1/example", headers={"Authorization": "Bearer abc123"}).status_code == 200


def test_non_ascii_bearer_token_is_401_not_500(client: TestClient, web: WebApp) -> None:
    # Raw bytes bypass httpx's client-side ASCII check, like a real non-conforming client would.
    web.config.update_many({"API_TOKENS": "abc123"})
    response = client.get("/api/v1/example", headers=[(b"Authorization", "Bearer café".encode())])
    assert response.status_code == 401


def test_blank_api_tokens_fail_closed(client: TestClient, web: WebApp) -> None:
    web.config.update_many({"API_TOKENS": " , "})
    # update_many skips blank values, so write the raw env and reload.
    web.config._env_path.write_text("API_TOKENS= , \n", encoding="utf-8")
    web.config.reload_if_stale()
    assert client.get("/api/v1/example").status_code == 503


def test_closed_api_banner_only_while_api_tokens_unset(web: WebApp) -> None:
    banner = str(web.open_api_banner("/v1/<x>"))
    assert 'class="wk-banner warn"' in banner
    assert "<code>/v1/&lt;x&gt;</code>" in banner
    assert "API chiuse" in banner
    assert 'href="/ui/config"' in banner
    web.config.update_many({"API_TOKENS": "abc123"})
    assert str(web.open_api_banner("/v1/*")) == ""


def test_login_semaphore_caps_concurrent_verify(client: TestClient, web: WebApp) -> None:
    web.auth.set_password("test-password-123")
    lock = threading.Lock()
    state = {"now": 0, "max": 0}

    def _slow_verify(password: str) -> bool:
        with lock:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
        time.sleep(0.3)
        with lock:
            state["now"] -= 1
        return True

    web.auth.verify_password = _slow_verify  # type: ignore[method-assign]
    workers = web.login_max_concurrent + 4
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(client.post, "/auth/login", data={"password": "x"}, follow_redirects=False)
            for _ in range(workers)
        ]
        assert all(f.result().status_code == 303 for f in futures)
    assert state["max"] <= web.login_max_concurrent


def test_login_verify_timeout_returns_503(client: TestClient, web: WebApp) -> None:
    web.auth.set_password("test-password-123")
    web.login_verify_timeout_s = 0.05

    def slow_verify(password: str) -> bool:
        time.sleep(0.3)
        return True

    web.auth.verify_password = slow_verify  # type: ignore[method-assign]
    assert client.post("/auth/login", data={"password": "test-password-123"}).status_code == 503


def test_login_refused_when_no_slot_frees_up(client: TestClient, web: WebApp) -> None:
    web.auth.set_password("test-password-123")
    web.login_slot_wait_s = 0.1
    release = threading.Event()
    lock = threading.Lock()
    state = {"running": 0}

    def _blocked_verify(password: str) -> bool:
        with lock:
            state["running"] += 1
        release.wait(10)
        return True

    web.auth.verify_password = _blocked_verify  # type: ignore[method-assign]
    slots = web.login_max_concurrent
    with ThreadPoolExecutor(max_workers=slots) as pool:
        try:
            futures = [
                pool.submit(client.post, "/auth/login", data={"password": "x"}, follow_redirects=False)
                for _ in range(slots)
            ]
            deadline = time.monotonic() + 5
            while state["running"] < slots and time.monotonic() < deadline:
                time.sleep(0.01)
            assert state["running"] == slots
            refused = client.post("/auth/login", data={"password": "x"}, follow_redirects=False)
            assert refused.status_code == 303
            assert refused.headers["location"] == "/login?error=limited"
        finally:
            release.set()
        assert all(f.result().headers["location"] == "/ui/" for f in futures)


def test_login_timeout_keeps_the_slot_until_the_thread_ends(client: TestClient, web: WebApp) -> None:
    web.auth.set_password("test-password-123")
    web.login_verify_timeout_s = 0.05
    web.login_slot_wait_s = 0.05
    lock = threading.Lock()
    state = {"now": 0, "max": 0}

    def _slow_verify(password: str) -> bool:
        with lock:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
        time.sleep(0.5)
        with lock:
            state["now"] -= 1
        return True

    web.auth.verify_password = _slow_verify  # type: ignore[method-assign]
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = [
            pool.submit(client.post, "/auth/login", data={"password": "x"}, follow_redirects=False) for _ in range(12)
        ]
        assert all(f.result().status_code in (303, 503) for f in futures)
    assert state["max"] <= web.login_max_concurrent

    # Every slot comes back once the threads end, and exactly once: a double release would raise the cap.
    web.login_verify_timeout_s = 10
    web.login_slot_wait_s = 5
    response = client.post("/auth/login", data={"password": "x"}, follow_redirects=False)
    assert response.headers["location"] == "/ui/"
    assert web._login_semaphore._value == web.login_max_concurrent


def test_config_page_save_roundtrip(client: TestClient, web: WebApp) -> None:
    _login(client, web)
    response = client.post(
        "/ui/config",
        data={"REFRESH_ENABLED": "on", "REFRESH_INTERVAL": "9", "RATE_LIMIT": "30/minute"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert web.config.get("REFRESH_INTERVAL") == "9"
    assert web.config.get("RATE_LIMIT") == "30/minute"
    assert 'value="9"' in client.get("/ui/config").text


def test_config_page_clear_checkbox_removes_stored_value(client: TestClient, web: WebApp) -> None:
    _login(client, web)
    web.config.update_many({"SMTP_TOKEN": "s3cret"})
    base = {"REFRESH_INTERVAL": "5", "RATE_LIMIT": "20/minute"}

    kept = client.post("/ui/config", data={**base, "SMTP_TOKEN": ""}, follow_redirects=False)
    assert kept.status_code == 303
    assert web.config.get("SMTP_TOKEN") == "s3cret"

    cleared = client.post("/ui/config", data={**base, "SMTP_TOKEN__clear": "on"}, follow_redirects=False)
    assert cleared.status_code == 303
    assert web.config.get("SMTP_TOKEN") == ""
    assert "SMTP_TOKEN" not in web.config._env_path.read_text(encoding="utf-8")


def test_config_page_rejects_new_value_with_clear_checkbox(client: TestClient, web: WebApp) -> None:
    _login(client, web)
    web.config.update_many({"SMTP_TOKEN": "s3cret"})
    response = client.post(
        "/ui/config",
        data={"REFRESH_INTERVAL": "7", "RATE_LIMIT": "20/minute", "SMTP_TOKEN": "new", "SMTP_TOKEN__clear": "on"},
    )
    assert response.status_code == 422
    assert "Token SMTP: scrivi un valore nuovo oppure spunta" in response.text
    assert web.config.get("SMTP_TOKEN") == "s3cret"
    assert web.config.get("REFRESH_INTERVAL") != "7"


def test_config_page_rejects_invalid_values(client: TestClient, web: WebApp) -> None:
    _login(client, web)
    bad_rate = client.post("/ui/config", data={"REFRESH_INTERVAL": "5", "RATE_LIMIT": "lots"})
    bad_interval = client.post("/ui/config", data={"REFRESH_INTERVAL": "1", "RATE_LIMIT": "5/minute"})
    assert bad_rate.status_code == 422
    assert "Rate limit non valido" in bad_rate.text
    assert bad_interval.status_code == 422
    assert "Intervallo auto-refresh non valido (da 2 a 3600 secondi)" in bad_interval.text
    too_high = client.post("/ui/config", data={"REFRESH_INTERVAL": "3601", "RATE_LIMIT": "5/minute"})
    assert too_high.status_code == 422
    assert "Intervallo auto-refresh non valido (da 2 a 3600 secondi)" in too_high.text
    bad_retention = client.post(
        "/ui/config", data={"REFRESH_INTERVAL": "5", "RATE_LIMIT": "5/minute", "METRICS_RETENTION_DAYS": "0"}
    )
    assert bad_retention.status_code == 422
    assert "minimo 1 giorno" in bad_retention.text


def test_config_page_accepts_minimum_refresh_interval(client: TestClient, web: WebApp) -> None:
    _login(client, web)
    response = client.post(
        "/ui/config", data={"REFRESH_INTERVAL": "2", "RATE_LIMIT": "5/minute"}, follow_redirects=False
    )
    assert response.status_code == 303
    assert web.config.get("REFRESH_INTERVAL") == "2"


def test_config_page_accepts_maximum_refresh_interval(client: TestClient, web: WebApp) -> None:
    _login(client, web)
    response = client.post(
        "/ui/config", data={"REFRESH_INTERVAL": "3600", "RATE_LIMIT": "5/minute"}, follow_redirects=False
    )
    assert response.status_code == 303
    assert web.config.get("REFRESH_INTERVAL") == "3600"


def test_project_validate_config_hook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV_FILE", str(tmp_path / ".env"))
    w = create_app(_spec(tmp_path, validate_config=lambda u: "no way" if u.get("RATE_LIMIT") == "1/second" else None))
    with TestClient(w.app, headers=SAME_ORIGIN) as c:
        _login(c, w)
        response = c.post("/ui/config", data={"REFRESH_INTERVAL": "5", "RATE_LIMIT": "1/second"})
    assert response.status_code == 422
    assert "no way" in response.text


def test_project_config_defaults_are_merged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV_FILE", str(tmp_path / ".env"))
    w = create_app(_spec(tmp_path, config_defaults={"MY_KEY": "v"}, secret_keys={"MY_SECRET"}))
    assert w.config.get("MY_KEY") == "v"
    assert w.config.get("REFRESH_INTERVAL") == "5"


def test_data_dir_from_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV_FILE", str(tmp_path / ".env"))
    state_dir = tmp_path / "state"
    monkeypatch.setenv("DATA_DIR", str(state_dir))
    w = create_app(_spec(tmp_path))
    assert w.data_dir == state_dir
    assert (state_dir / "auth.json").exists()
    assert not (tmp_path / "data").exists()


def test_data_dir_blank_uses_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV_FILE", str(tmp_path / ".env"))
    monkeypatch.setenv("DATA_DIR", "   ")
    w = create_app(_spec(tmp_path))
    assert w.data_dir == tmp_path / "data"


def test_branding_assets_404_when_unset_and_served_when_set(client: TestClient, web: WebApp) -> None:
    assert client.get("/ui/_assets/logo").status_code == 404
    assert client.get("/ui/_assets/favicon").status_code == 404
    assert client.get("/ui/_assets/app.css").status_code == 200  # explicit routes don't shadow the mount

    web.layout.logo = b"<svg xmlns='http://www.w3.org/2000/svg'/>"
    response = client.get("/ui/_assets/logo")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    assert response.headers["cache-control"] == "public, max-age=86400"


def test_project_static_dir_is_mounted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV_FILE", str(tmp_path / ".env"))
    (tmp_path / "static").mkdir()
    (tmp_path / "static" / "app.css").write_text("body{}", encoding="utf-8")
    w = create_app(_spec(tmp_path))
    with TestClient(w.app) as c:
        assert c.get("/ui/_static/app.css").status_code == 200


def test_static_assets_are_revalidated_by_the_browser(client: TestClient) -> None:
    response = client.get("/ui/_assets/app.css")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["etag"]
    etag = response.headers["etag"]
    again = client.get("/ui/_assets/app.css", headers={"If-None-Match": etag})
    assert again.status_code == 304
    assert again.headers["cache-control"] == "no-cache"


def test_project_static_dir_is_revalidated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV_FILE", str(tmp_path / ".env"))
    (tmp_path / "static").mkdir()
    (tmp_path / "static" / "app.css").write_text("body{}", encoding="utf-8")
    w = create_app(_spec(tmp_path))
    with TestClient(w.app) as c:
        response = c.get("/ui/_static/app.css")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-cache"
        assert response.headers["etag"]
        again = c.get("/ui/_static/app.css", headers={"If-None-Match": response.headers["etag"]})
        assert again.status_code == 304
        assert again.headers["cache-control"] == "no-cache"


def test_favicon_keeps_public_max_age(client: TestClient, web: WebApp) -> None:
    web.layout.favicon = b"<svg xmlns='http://www.w3.org/2000/svg'/>"
    response = client.get("/ui/_assets/favicon")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "public, max-age=86400"


def test_add_startup_runs_sync_and_async_hooks_in_order_before_background(web: WebApp) -> None:
    calls: list[str] = []

    def sync_hook() -> None:
        calls.append("sync")

    async def async_hook() -> None:
        calls.append("async")

    async def loop() -> None:
        calls.append("background")

    web.add_startup(sync_hook)
    web.add_startup(async_hook)
    web.add_background(loop)
    with TestClient(web.app) as c:
        assert c.get("/health").status_code == 200
    assert calls == ["sync", "async", "background"]


def test_add_startup_failure_aborts_startup(web: WebApp) -> None:
    def broken() -> None:
        raise RuntimeError("schema init failed")

    web.add_startup(broken)
    with pytest.raises(RuntimeError, match="schema init failed"), TestClient(web.app):
        pass


def test_add_shutdown_runs_hooks_in_reverse_order_after_background_cancel(web: WebApp) -> None:
    import asyncio

    calls: list[str] = []
    started = asyncio.Event()

    async def loop() -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            calls.append("cancelled")
            raise

    def sync_hook() -> None:
        calls.append("sync")

    async def async_hook() -> None:
        await asyncio.sleep(0)
        calls.append("async")

    web.add_background(loop)
    web.add_shutdown(sync_hook)
    web.add_shutdown(async_hook)
    with TestClient(web.app) as c:
        assert c.get("/health").status_code == 200
        assert calls == []
    assert calls == ["cancelled", "async", "sync"]


def test_add_shutdown_failure_is_logged_and_does_not_skip_other_hooks(
    web: WebApp, caplog: pytest.LogCaptureFixture
) -> None:
    calls: list[str] = []

    def first() -> None:
        calls.append("first")

    def broken() -> None:
        raise RuntimeError("close failed")

    web.add_shutdown(first)
    web.add_shutdown(broken)
    with TestClient(web.app):
        pass
    assert calls == ["first"]
    assert "shutdown hook" in caplog.text
    assert "close failed" in caplog.text


def test_add_shutdown_not_run_when_startup_fails(web: WebApp) -> None:
    calls: list[str] = []

    def broken() -> None:
        raise RuntimeError("schema init failed")

    web.add_startup(broken)
    web.add_shutdown(lambda: calls.append("shutdown"))
    with pytest.raises(RuntimeError), TestClient(web.app):
        pass
    assert calls == []


async def test_config_reload_escalates_once_then_logs_recovery(
    web: WebApp, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import asyncio

    from redberry_webkit import bootstrap

    outcomes = ["fail"] * (bootstrap.CONFIG_RELOAD_ERROR_AFTER + 2) + ["ok", "stop"]

    def fake_reload() -> bool:
        outcome = outcomes.pop(0)
        if outcome == "fail":
            raise OSError("locked")
        if outcome == "stop":
            raise asyncio.CancelledError
        return False

    monkeypatch.setattr(web.config, "reload_if_stale", fake_reload)
    with caplog.at_level("INFO", logger="redberry_webkit.bootstrap"), pytest.raises(asyncio.CancelledError):
        await web._config_reload_loop(0)

    errors = [r for r in caplog.records if r.levelname == "ERROR"]
    assert len(errors) == 1
    assert "failed 5 times in a row" in errors[0].getMessage()
    assert any("recovered after 7 failures" in r.getMessage() for r in caplog.records)


def test_config_page_saves_textarea_with_lf(client: TestClient, web: WebApp, tmp_path: Path) -> None:
    web.spec.config_fields = [ConfigField("WELCOME", "Messaggio", type=FieldType.TEXTAREA)]
    _login(client, web)
    response = client.post("/ui/config", data={"WELCOME": "Ciao\r\n{{name}}"}, follow_redirects=False)

    assert response.status_code in (200, 303)
    assert web.config.get("WELCOME") == "Ciao\n{{name}}"
    web.config._load()
    assert web.config.get("WELCOME") == "Ciao\n{{name}}"


def test_log_timestamps_are_utc() -> None:
    from redberry_webkit.bootstrap import _log_formatter

    formatter = _log_formatter()
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg="test message",
        args=(),
        exc_info=None,
    )
    record.created = 0.0
    record.msecs = 0.0
    assert formatter.format(record).startswith("1970-01-01 00:00:00,000Z")

    old_tz = os.environ.get("TZ")
    os.environ["TZ"] = "Europe/Rome"
    if hasattr(time, "tzset"):
        time.tzset()
    try:
        record2 = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="",
            lineno=0,
            msg="test message",
            args=(),
            exc_info=None,
        )
        record2.created = 0.0
        record2.msecs = 0.0
        assert formatter.format(record2).startswith("1970-01-01 00:00:00,000Z")
    finally:
        if old_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old_tz
        if hasattr(time, "tzset"):
            time.tzset()


def test_metrics_purge_runs_at_startup_with_configured_retention(web: WebApp, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    async def fake_purge(days: int = 30) -> None:
        calls.append(days)

    monkeypatch.setattr(web.metrics, "purge_old", fake_purge)
    web.config._cache["METRICS_RETENTION_DAYS"] = "7"
    with TestClient(web.app) as c:
        assert c.get("/health").status_code == 200
    assert calls == [7]


async def test_metrics_purge_survives_errors_and_clamps_retention(
    web: WebApp, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import asyncio

    calls: list[int] = []

    async def fake_purge(days: int = 30) -> None:
        calls.append(days)
        if len(calls) == 1:
            raise OSError("database is locked")
        if len(calls) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(web.metrics, "purge_old", fake_purge)
    web.config._cache["METRICS_RETENTION_DAYS"] = "0"
    with caplog.at_level("WARNING", logger="redberry_webkit.bootstrap"), pytest.raises(asyncio.CancelledError):
        await web._metrics_purge_loop(0)

    assert calls == [1, 1]
    assert any("metrics purge failed" in r.getMessage() for r in caplog.records)


def test_add_background_runs_for_the_app_lifetime(web: WebApp) -> None:
    import asyncio

    state = {"started": False, "cancelled": False}

    async def loop() -> None:
        state["started"] = True
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            state["cancelled"] = True
            raise

    web.add_background(loop)
    with TestClient(web.app) as c:
        assert c.get("/health").status_code == 200
        assert state["started"]
    assert state["cancelled"]


@pytest.fixture
def root_level() -> Iterator[None]:
    root = logging.getLogger()
    saved = root.level
    yield
    root.setLevel(saved)


def _common_web(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env: str, defaults: dict[str, str]) -> WebApp:
    env_file = tmp_path / ".env"
    env_file.write_text(env, encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env_file))
    monkeypatch.delenv("DEV", raising=False)
    monkeypatch.delenv("DATA_DIR", raising=False)
    (tmp_path / "static").mkdir(exist_ok=True)
    spec = AppSpec(
        name="Probe App",
        slug="probe_app",
        project_root=tmp_path,
        nav_items=[NavItem("Dashboard", "/ui/", icon("home"))],
        config_fields=[ConfigField("LOG_LEVEL", "Livello di log"), ConfigField("UI_RATE_LIMIT", "Rate limit UI")],
        config_defaults={"LOG_LEVEL": "INFO", **defaults},
    )
    return create_app(spec)


def _touch_env(web: WebApp, text: str) -> None:
    path = web.config._env_path
    path.write_text(text, encoding="utf-8")
    future = time.time() + 10
    os.utime(path, (future, future))
    web.config.reload_if_stale()


def _post_config(client: TestClient, data: dict[str, str]) -> Any:
    return client.post("/ui/config", data=data, follow_redirects=False)


async def _one_reload_pass(web: WebApp) -> None:
    task = asyncio.create_task(web._config_reload_loop(0))
    await asyncio.sleep(0.05)
    task.cancel()


def test_log_level_is_applied_at_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root_level: None) -> None:
    _common_web(tmp_path, monkeypatch, "LOG_LEVEL=ERROR\n", {})
    assert logging.getLogger().level == logging.ERROR


def test_log_level_follows_a_reload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root_level: None) -> None:
    web = _common_web(tmp_path, monkeypatch, "LOG_LEVEL=INFO\n", {})
    _touch_env(web, "LOG_LEVEL=DEBUG\n")
    asyncio.run(_one_reload_pass(web))
    assert logging.getLogger().level == logging.DEBUG


def test_log_level_warn_is_accepted_and_invalid_keeps_the_level(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root_level: None, caplog: pytest.LogCaptureFixture
) -> None:
    web = _common_web(tmp_path, monkeypatch, "LOG_LEVEL=WARN\n", {})
    assert logging.getLogger().level == logging.WARNING
    _touch_env(web, "LOG_LEVEL=LOUD\n")
    with caplog.at_level(logging.WARNING, logger="redberry_webkit.bootstrap"):
        asyncio.run(_one_reload_pass(web))
        web._apply_log_level()
    assert logging.getLogger().level == logging.WARNING
    assert len([r for r in caplog.records if "invalid LOG_LEVEL" in r.getMessage()]) == 1


def test_log_level_saved_on_the_config_page_applies_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root_level: None
) -> None:
    web = _common_web(tmp_path, monkeypatch, "", {})
    with TestClient(web.app, headers=SAME_ORIGIN) as client:
        _login(client, web)
        assert _post_config(client, {"LOG_LEVEL": "ERROR"}).status_code == 303
    assert logging.getLogger().level == logging.ERROR


def test_ui_post_over_the_limit_is_429_with_retry_after_while_get_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    web = _common_web(tmp_path, monkeypatch, "UI_RATE_LIMIT=2/minute\n", {})
    with TestClient(web.app, headers=SAME_ORIGIN) as client:
        _login(client, web)
        assert [_post_config(client, {"LOG_LEVEL": "INFO"}).status_code for _ in range(2)] == [303, 303]
        refused = _post_config(client, {"LOG_LEVEL": "INFO"})
        assert refused.status_code == 429
        assert refused.text == "Troppe richieste, riprova tra poco"
        assert int(refused.headers["Retry-After"]) >= 1
        assert client.get("/ui/config").status_code == 200


def test_blank_ui_rate_limit_in_the_file_is_the_declared_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    web = _common_web(tmp_path, monkeypatch, "UI_RATE_LIMIT=60/minute\n", {"UI_RATE_LIMIT": "2/minute"})
    _touch_env(web, "UI_RATE_LIMIT=\n")
    with TestClient(web.app, headers=SAME_ORIGIN) as client:
        _login(client, web)
        assert [_post_config(client, {"LOG_LEVEL": "INFO"}).status_code for _ in range(2)] == [303, 303]
        assert _post_config(client, {"LOG_LEVEL": "INFO"}).status_code == 429


def test_unparseable_ui_rate_limit_in_the_file_means_no_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    web = _common_web(tmp_path, monkeypatch, "UI_RATE_LIMIT=often\n", {"UI_RATE_LIMIT": "2/minute"})
    with TestClient(web.app, headers=SAME_ORIGIN) as client, caplog.at_level(logging.WARNING):
        _login(client, web)
        assert [_post_config(client, {"LOG_LEVEL": "INFO"}).status_code for _ in range(4)] == [303] * 4
    assert len([r for r in caplog.records if "UI_RATE_LIMIT" in r.getMessage()]) == 1


def test_unparseable_ui_rate_limit_saved_on_the_config_page_is_422(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    web = _common_web(tmp_path, monkeypatch, "", {})
    with TestClient(web.app, headers=SAME_ORIGIN) as client:
        _login(client, web)
        response = _post_config(client, {"UI_RATE_LIMIT": "often"})
        assert response.status_code == 422
        assert "Rate limit non valido (formato atteso: 20/minute)" in response.text
    assert web.config.get("UI_RATE_LIMIT", "") == ""


@pytest.mark.parametrize("key", ["RATE_LIMIT", "UI_RATE_LIMIT", "MCP_RATE_LIMIT"])
@pytest.mark.parametrize("value", ["0/minute", "00/minute"])
def test_zero_rate_limit_is_refused_on_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str, value: str
) -> None:
    web = _common_web(tmp_path, monkeypatch, "", {})
    assert web._validate_config({key: value}) == "Rate limit non valido (formato atteso: 20/minute)"


def test_zero_ui_rate_limit_saved_on_the_config_page_is_422(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    web = _common_web(tmp_path, monkeypatch, "UI_RATE_LIMIT=2/minute\n", {"UI_RATE_LIMIT": "2/minute"})
    with TestClient(web.app, headers=SAME_ORIGIN) as client:
        _login(client, web)
        assert _post_config(client, {"UI_RATE_LIMIT": "0/minute"}).status_code == 422
    assert web.config.get("UI_RATE_LIMIT", "") == "2/minute"


def test_zero_ui_rate_limit_in_the_file_means_no_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    web = _common_web(tmp_path, monkeypatch, "UI_RATE_LIMIT=0/minute\n", {"UI_RATE_LIMIT": "2/minute"})
    with TestClient(web.app, headers=SAME_ORIGIN) as client, caplog.at_level(logging.WARNING):
        _login(client, web)
        assert [_post_config(client, {"LOG_LEVEL": "INFO"}).status_code for _ in range(4)] == [303] * 4
        assert client.get("/ui/config").status_code == 200
    assert len([r for r in caplog.records if "UI_RATE_LIMIT" in r.getMessage()]) == 1


def test_unparseable_mcp_rate_limit_is_refused_on_save(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    web = _common_web(tmp_path, monkeypatch, "", {})
    assert web._validate_config({"MCP_RATE_LIMIT": "often"}) == "Rate limit non valido (formato atteso: 20/minute)"
    assert web._validate_config({"MCP_RATE_LIMIT": "30/minute"}) is None


def test_app_spec_without_log_level_keeps_the_level_the_app_chose(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root_level: None
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env_file))
    web = create_app(_spec(tmp_path))
    assert web.setting("LOG_LEVEL") == ""
    logging.getLogger().setLevel(logging.WARNING)
    _touch_env(web, "OTHER=1\n")
    asyncio.run(_one_reload_pass(web))
    assert logging.getLogger().level == logging.WARNING


def test_write_error_answers_409_and_keeps_memory_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root_level: None
) -> None:
    web = _common_web(tmp_path, monkeypatch, "LOG_LEVEL=INFO\n", {})

    def unwritable(updates: dict[str, str], clears: Any) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr(web.config, "save", unwritable)
    with TestClient(web.app, headers=SAME_ORIGIN) as client:
        _login(client, web)
        response = _post_config(client, {"LOG_LEVEL": "ERROR"})
    assert response.status_code == 409
    assert "Impostazioni non salvate: .env non è scrivibile (vedi log)" in response.text
    assert web.config.get("LOG_LEVEL") == "INFO"
    assert logging.getLogger().level == logging.INFO


def test_app_spec_without_the_common_keys_is_unchanged(client: TestClient, web: WebApp, root_level: None) -> None:
    _login(client, web)
    assert logging.getLogger().level == logging.INFO
    assert [_post_config(client, {"REFRESH_INTERVAL": "5"}).status_code for _ in range(10)] == [303] * 10


# --- secure cookie, PORT boot check, corrupt auth.json ------------------------------------------


def _login_response(client: TestClient, web: WebApp, **kwargs: Any) -> Any:
    web.auth.set_password("test-password-123")
    return client.post("/auth/login", data={"password": "test-password-123"}, follow_redirects=False, **kwargs)


def test_login_cookie_not_secure_from_untrusted_peer(client: TestClient, web: WebApp) -> None:
    # The test client's peer host is "testclient", not in the default trusted proxies.
    response = _login_response(client, web, headers={"x-forwarded-proto": "https"})
    assert response.status_code == 303
    assert "secure" not in response.headers["set-cookie"].lower()


def test_login_cookie_secure_from_trusted_proxy(client: TestClient, web: WebApp) -> None:
    web.trusted_proxies = {"testclient"}
    response = _login_response(client, web, headers={"x-forwarded-proto": "https"})
    assert response.status_code == 303
    assert "secure" in response.headers["set-cookie"].lower()


def test_logout_cookie_secure_follows_the_same_rule(client: TestClient, web: WebApp) -> None:
    web.trusted_proxies = {"testclient"}
    _login(client, web)
    response = client.post("/auth/logout", headers={"x-forwarded-proto": "https"}, follow_redirects=False)
    assert response.status_code == 303
    assert "secure" in response.headers["set-cookie"].lower()


def test_force_secure_cookie_env_forces_the_secure_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env_file))
    monkeypatch.delenv("DEV", raising=False)
    monkeypatch.delenv("DATA_DIR", raising=False)
    monkeypatch.setenv("AUTH_SECURE_COOKIE", "1")
    web = create_app(_spec(tmp_path))
    with TestClient(web.app, headers=SAME_ORIGIN) as client:
        response = _login_response(client, web)
    assert response.status_code == 303
    assert "secure" in response.headers["set-cookie"].lower()


@pytest.mark.parametrize("value", ["abc", "0", "70000"])
def test_invalid_port_env_ends_the_boot(
    value: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PORT", value)
    with pytest.raises(SystemExit) as exc_info:
        _boot_port()
    assert exc_info.value.code == 2
    err = capsys.readouterr().err
    assert err == "invalid env PORT: must be a number between 1 and 65535\n"
    assert value not in err


def test_port_env_defaults_and_valid_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PORT", raising=False)
    assert _boot_port() == 8000
    monkeypatch.setenv("PORT", "9000")
    assert _boot_port() == 9000


def test_corrupt_auth_file_ends_the_boot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env_file))
    monkeypatch.delenv("DEV", raising=False)
    monkeypatch.delenv("DATA_DIR", raising=False)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    corrupt = data_dir / "auth.json"
    corrupt.write_text("{ not json", encoding="utf-8")
    with pytest.raises(SystemExit) as exc_info:
        create_app(_spec(tmp_path))
    assert exc_info.value.code == 1
    err = capsys.readouterr().err
    assert err.startswith("cannot start: ")
    assert "Traceback" not in err
    # The corrupt file is never renamed, moved or overwritten.
    assert corrupt.read_text(encoding="utf-8") == "{ not json"


# --- HOST boot check, broken .env at boot, malformed forms --------------------------------------


def _create_app_with_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env_text: str) -> WebApp:
    env_file = tmp_path / ".env"
    env_file.write_text(env_text, encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env_file))
    monkeypatch.delenv("DEV", raising=False)
    monkeypatch.delenv("DATA_DIR", raising=False)
    return create_app(_spec(tmp_path))


@pytest.mark.parametrize(("value", "expected"), [("", "127.0.0.1"), ("   ", "127.0.0.1"), (" 0.0.0.0 ", "0.0.0.0")])
def test_host_env_blank_means_loopback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str, expected: str
) -> None:
    monkeypatch.setenv("HOST", value)
    web = _create_app_with_env(tmp_path, monkeypatch, "")
    assert web.host == expected


def test_run_refuses_a_blank_host(
    web: WebApp, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import sys

    monkeypatch.setattr(sys, "argv", ["app", "--host", "  "])
    with pytest.raises(SystemExit) as exc_info:
        run("app.main:asgi", web)
    assert exc_info.value.code == 2
    assert "--host must not be blank" in capsys.readouterr().err


def test_broken_env_file_ends_the_boot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=old\nB='s3cret-unclosed\n", encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env_file))
    monkeypatch.delenv("DEV", raising=False)
    monkeypatch.delenv("DATA_DIR", raising=False)
    with pytest.raises(SystemExit) as exc_info:
        create_app(_spec(tmp_path))
    assert exc_info.value.code == 1
    err = capsys.readouterr().err
    assert err.startswith("cannot start: ")
    assert "Traceback" not in err
    assert "s3cret-unclosed" not in err


def test_config_page_saves_new_value_and_clear_in_one_write(
    client: TestClient, web: WebApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    _login(client, web)
    web.config.update_many({"SMTP_TOKEN": "s3cret"})
    calls: list[dict[str, Any]] = []
    real_save = web.config.save

    def counting_save(updates: dict[str, str], clears: Any) -> None:
        calls.append({"updates": dict(updates), "clears": list(clears)})
        real_save(updates, clears)

    monkeypatch.setattr(web.config, "save", counting_save)
    response = client.post(
        "/ui/config",
        data={"REFRESH_INTERVAL": "7", "RATE_LIMIT": "20/minute", "SMTP_TOKEN__clear": "on"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert len(calls) == 1
    assert web.config.get("REFRESH_INTERVAL") == "7"
    assert web.config.get("SMTP_TOKEN") == ""


@pytest.mark.parametrize("path", ["/auth/login", "/ui/config"])
def test_malformed_form_body_is_422(client: TestClient, web: WebApp, path: str) -> None:
    _login(client, web)
    response = client.post(
        path,
        content=b"nonsense",
        headers={"Content-Type": "multipart/form-data; boundary=b"},
    )
    assert response.status_code == 422
    assert response.json() == {"detail": "invalid form body"}
