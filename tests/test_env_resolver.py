from __future__ import annotations

import sys
from pathlib import Path

import pytest

from redberry_webkit.env_resolver import resolve_env_path


def test_cli_flag_wins_over_env_file_var(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ENV_FILE", str(tmp_path / "docker.env"))
    monkeypatch.setattr(sys, "argv", ["prog", "--env-file", str(tmp_path / "cli.env")])
    assert resolve_env_path() == tmp_path / "cli.env"


def test_cli_flag_wins_when_env_file_var_unset(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("ENV_FILE", raising=False)
    monkeypatch.setattr(sys, "argv", ["prog", "--env-file", str(tmp_path / "cli.env")])
    assert resolve_env_path() == tmp_path / "cli.env"


def test_env_file_var_wins_over_current_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ENV_FILE", str(tmp_path / "docker.env"))
    monkeypatch.setattr(sys, "argv", ["prog"])
    (tmp_path / ".env").write_text("FOO=bar\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert resolve_env_path() == tmp_path / "docker.env"


def test_falls_back_to_dotenv_in_current_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("ENV_FILE", raising=False)
    monkeypatch.setattr(sys, "argv", ["prog"])
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=bar\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert resolve_env_path() == env_file


def test_parent_directories_are_never_searched(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("ENV_FILE", raising=False)
    monkeypatch.setattr(sys, "argv", ["prog"])
    (tmp_path / ".env").write_text("FOO=bar\n", encoding="utf-8")
    sub = tmp_path / "sub"
    sub.mkdir()
    monkeypatch.chdir(sub)
    assert resolve_env_path() == sub / ".env"


def test_malformed_env_file_flag_does_not_crash(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # A bare trailing "--env-file" with no value makes argparse raise SystemExit —
    # resolve_env_path() must swallow that and fall through, not crash the caller.
    monkeypatch.delenv("ENV_FILE", raising=False)
    monkeypatch.setattr(sys, "argv", ["prog", "--env-file"])
    monkeypatch.chdir(tmp_path)
    assert resolve_env_path() == tmp_path / ".env"


def test_falls_back_to_dot_env_when_none_found(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("ENV_FILE", raising=False)
    monkeypatch.setattr(sys, "argv", ["prog"])
    monkeypatch.chdir(tmp_path)
    assert resolve_env_path() == tmp_path / ".env"
