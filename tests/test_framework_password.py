"""The `set-password` command, run through a copy of the example app."""

from __future__ import annotations

import getpass
import importlib
import runpy
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient

from redberry_webkit.framework import run

EXAMPLE = Path(__file__).resolve().parent.parent / "_examples" / "basic"
PASSWORD = "correct-horse-battery"
PROMPTS = ["Nuova password: ", "Conferma password: "]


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
    monkeypatch.setattr(sys, "argv", ["app"])
    _forget_app_modules()
    try:
        yield importlib.import_module("app.main").running
    finally:
        _forget_app_modules()


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The import strings `uvicorn.run` was called with; no server is ever started."""
    calls: list[str] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: calls.append(app))
    return calls


@pytest.fixture
def auth_file(running: Any, tmp_path: Path) -> Path:
    return tmp_path / "basic" / "data" / "auth.json"


def _answers(monkeypatch: pytest.MonkeyPatch, *answers: str | BaseException) -> list[str]:
    """Replace `getpass` with the given answers; returns the prompts it was asked."""
    prompts: list[str] = []
    pending = list(answers)

    def fake(prompt: str = "") -> str:
        prompts.append(prompt)
        answer = pending.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr(getpass, "getpass", fake)
    return prompts


def _command(monkeypatch: pytest.MonkeyPatch, running: Any, *args: str) -> None:
    monkeypatch.setattr(sys, "argv", ["app", "set-password", *args])
    run(running, "app.main:asgi")


def _login(client: TestClient, password: str) -> str:
    response = client.post(
        "/auth/login", data={"password": password}, headers={"Sec-Fetch-Site": "same-origin"}, follow_redirects=False
    )
    assert response.status_code == 303
    return str(response.headers["location"])


def test_success_then_login(
    running: Any,
    auth_file: Path,
    served: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    prompts = _answers(monkeypatch, PASSWORD, PASSWORD)
    _command(monkeypatch, running, "--env-file", str(auth_file.parent.parent.parent / "test.env"))
    output = capsys.readouterr()
    assert prompts == PROMPTS
    assert output.out.splitlines() == ["Password impostata.", str(auth_file), "Riavvia l'app se è in esecuzione."]
    assert PASSWORD not in output.out + output.err + caplog.text + auth_file.read_text(encoding="utf-8")
    assert served == []
    with TestClient(running.asgi) as client:
        assert _login(client, "wrong-password") == "/login?error=invalid"
        assert "error" not in _login(client, PASSWORD)
        assert client.get("/ui/config", follow_redirects=False).status_code == 200


@pytest.mark.parametrize(
    ("answers", "message"),
    [
        ((PASSWORD, "something-else"), "Le password non coincidono."),
        (("seven77", "seven77"), "Password troppo corta (minimo 8 caratteri)."),
        ((EOFError(),), ""),
        ((PASSWORD, EOFError()), ""),
        ((KeyboardInterrupt(),), ""),
    ],
)
def test_refused_password_writes_nothing(
    running: Any,
    auth_file: Path,
    served: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answers: tuple[str | BaseException, ...],
    message: str,
) -> None:
    before = auth_file.read_bytes()
    _answers(monkeypatch, *answers)
    with pytest.raises(SystemExit) as exc_info:
        _command(monkeypatch, running)
    assert exc_info.value.code == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err.strip() == message
    assert auth_file.read_bytes() == before
    assert served == []


@pytest.mark.parametrize(
    "args", [(PASSWORD,), (f"--password={PASSWORD}",), ("--password", PASSWORD), ("--port", PASSWORD)]
)
def test_extra_argument_is_refused_without_repeating_it(
    running: Any,
    auth_file: Path,
    served: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    args: tuple[str, ...],
) -> None:
    before = auth_file.read_bytes()
    prompts = _answers(monkeypatch)
    with pytest.raises(SystemExit) as exc_info:
        _command(monkeypatch, running, *args)
    assert exc_info.value.code == 2
    output = capsys.readouterr()
    assert "python -m app set-password" in output.err
    assert PASSWORD not in output.out + output.err
    assert prompts == []
    assert auth_file.read_bytes() == before
    assert served == []


def test_without_the_command_the_server_starts(running: Any, served: list[str]) -> None:
    run(running, "app.main:asgi")
    assert served == ["app.main:asgi"]


def test_the_launcher_reaches_the_command(
    running: Any, auth_file: Path, served: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _answers(monkeypatch, PASSWORD, PASSWORD)
    monkeypatch.setattr(sys, "argv", ["app", "set-password"])
    _forget_app_modules()
    runpy.run_module("app", run_name="__main__")
    assert '"password_hash": null' not in auth_file.read_text(encoding="utf-8")
    assert served == []
