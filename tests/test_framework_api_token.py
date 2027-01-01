"""The `generate-token` command, run through a copy of the example app."""

from __future__ import annotations

import importlib
import re
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from redberry_webkit.framework import run
from redberry_webkit.web.render import api_tokens_field

EXAMPLE = Path(__file__).resolve().parent.parent / "_examples" / "basic"
TOKEN_PATTERN = re.compile(r"[0-9a-f]{64}\n")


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


def _command(monkeypatch: pytest.MonkeyPatch, running: Any, *args: str) -> None:
    monkeypatch.setattr(sys, "argv", ["app", "generate-token", *args])
    run(running, "app.main:asgi")


def test_prints_one_hex_token_and_exits(
    running: Any, served: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _command(monkeypatch, running)
    output = capsys.readouterr()
    assert TOKEN_PATTERN.fullmatch(output.out)
    assert output.err == ""
    assert served == []


def test_two_runs_differ(
    running: Any, served: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _command(monkeypatch, running)
    first = capsys.readouterr().out
    _command(monkeypatch, running)
    second = capsys.readouterr().out
    assert first != second


def test_env_file_is_accepted(
    running: Any, served: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _command(monkeypatch, running, "--env-file", "/nonexistent/test.env")
    assert TOKEN_PATTERN.fullmatch(capsys.readouterr().out)
    assert served == []


def test_unknown_argument_exits_with_code_2(
    running: Any, served: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc_info:
        _command(monkeypatch, running, "--unknown")
    assert exc_info.value.code == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "python -m app generate-token" in output.err
    assert served == []


def test_a_bad_argument_is_never_repeated_on_stderr(
    running: Any, served: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc_info:
        _command(monkeypatch, running, "my-secret-value")
    assert exc_info.value.code == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "my-secret-value" not in output.err
    assert served == []


def test_api_tokens_help_names_the_command() -> None:
    assert "python -m app generate-token" in api_tokens_field("/v1/*").help
