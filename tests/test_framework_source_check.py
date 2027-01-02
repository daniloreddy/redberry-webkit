"""The startup source check: every refused import, the allowed exceptions and `build` refusing at startup."""

from __future__ import annotations

from pathlib import Path

import pytest

import redberry_webkit.framework.source_check as source_check_module
from redberry_webkit.framework import AppContext, AppInfo, WebkitApp, build
from redberry_webkit.framework.source_check import source_violations


def _project(tmp_path: Path, files: dict[str, str]) -> Path:
    """A project root whose `app/` folder holds `files` (relative name -> content)."""
    root = tmp_path / "project"
    for name, content in files.items():
        path = root / "app" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root


# --- the rules -------------------------------------------------------------------------------


def test_no_app_folder_is_clean(tmp_path: Path) -> None:
    assert source_violations(tmp_path) == []


def test_clean_source_is_clean(tmp_path: Path) -> None:
    root = _project(tmp_path, {"main.py": "import os\n\nfrom redberry_webkit.framework import build\n"})
    assert source_violations(root) == []


def test_notify_errors_from_the_framework_are_allowed(tmp_path: Path) -> None:
    root = _project(
        tmp_path,
        {"main.py": "from redberry_webkit.framework import NoChannelsError, NotifyError\n"},
    )
    assert source_violations(root) == []


def test_the_refused_framework_modules_are_every_module_file() -> None:
    framework_dir = Path(source_check_module.__file__).resolve().parent
    module_files = {path.stem for path in framework_dir.glob("*.py")} - {"__init__"}
    refused = source_check_module._FRAMEWORK_MODULES
    assert refused == module_files


def test_import_of_starlette_is_refused(tmp_path: Path) -> None:
    root = _project(tmp_path, {"main.py": "import os\nimport starlette.responses\n"})
    assert source_violations(root) == ["app/main.py:2: import of starlette.responses is not allowed"]


def test_from_import_of_starlette_is_refused(tmp_path: Path) -> None:
    root = _project(tmp_path, {"main.py": "from starlette.responses import JSONResponse\n"})
    assert source_violations(root) == ["app/main.py:1: import of starlette.responses is not allowed"]


def test_import_of_markupsafe_and_nicegui_are_refused(tmp_path: Path) -> None:
    root = _project(tmp_path, {"a.py": "import markupsafe\n", "b.py": "from nicegui import ui\n"})
    assert source_violations(root) == [
        "app/a.py:1: import of markupsafe is not allowed",
        "app/b.py:1: import of nicegui is not allowed",
    ]


# --- the fastapi.responses exception ----------------------------------------------------------


@pytest.mark.parametrize(
    "names",
    ["JSONResponse", "StreamingResponse, Response", "JSONResponse, StreamingResponse, Response, FileResponse"],
)
def test_fastapi_responses_exceptions_are_allowed(tmp_path: Path, names: str) -> None:
    root = _project(tmp_path, {"main.py": f"from fastapi.responses import {names}\n"})
    assert source_violations(root) == []


def test_fastapi_responses_other_name_is_refused(tmp_path: Path) -> None:
    root = _project(tmp_path, {"main.py": "from fastapi.responses import JSONResponse, HTMLResponse\n"})
    assert source_violations(root) == ["app/main.py:1: import of HTMLResponse from fastapi.responses is not allowed"]


def test_whole_fastapi_responses_module_is_refused(tmp_path: Path) -> None:
    root = _project(tmp_path, {"main.py": "import fastapi.responses\n"})
    assert source_violations(root) == ["app/main.py:1: import of fastapi.responses is not allowed"]


@pytest.mark.parametrize(
    ("source", "module"),
    [
        ("from fastapi.templating import Jinja2Templates", "fastapi.templating"),
        ("from fastapi.staticfiles import StaticFiles", "fastapi.staticfiles"),
        ("from fastapi.applications import FastAPI", "fastapi.applications"),
    ],
)
def test_forbidden_fastapi_modules_are_refused(tmp_path: Path, source: str, module: str) -> None:
    root = _project(tmp_path, {"main.py": source + "\n"})
    assert source_violations(root) == [f"app/main.py:1: import of {module} is not allowed"]


def test_fastapi_import_is_refused_but_the_rest_is_allowed(tmp_path: Path) -> None:
    root = _project(tmp_path, {"main.py": "from fastapi import FastAPI, Request\n"})
    assert source_violations(root) == ["app/main.py:1: import of FastAPI from fastapi is not allowed"]


def test_fastapi_submodule_via_from_is_refused(tmp_path: Path) -> None:
    root = _project(tmp_path, {"main.py": "from fastapi import responses\n"})
    assert source_violations(root) == ["app/main.py:1: import of fastapi.responses is not allowed"]


# --- the engine and the private names --------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "module"),
    [
        ("import redberry_webkit.bootstrap", "redberry_webkit.bootstrap"),
        ("from redberry_webkit.web import WebLayout", "redberry_webkit.web"),
        ("from redberry_webkit.components import ui", "redberry_webkit.components"),
        ("from redberry_webkit import web", "redberry_webkit.web"),
        ("from redberry_webkit import bootstrap", "redberry_webkit.bootstrap"),
        ("import redberry_webkit._internal", "redberry_webkit._internal"),
    ],
)
def test_engine_modules_are_refused(tmp_path: Path, source: str, module: str) -> None:
    root = _project(tmp_path, {"main.py": source + "\n"})
    assert source_violations(root) == [f"app/main.py:1: import of {module} is not allowed"]


def test_private_names_from_webkit_modules_are_refused(tmp_path: Path) -> None:
    root = _project(
        tmp_path,
        {
            "a.py": "from redberry_webkit.config import _helper\n",
            "b.py": "from redberry_webkit import _hidden\n",
        },
    )
    assert source_violations(root) == [
        "app/a.py:1: import of _helper from redberry_webkit.config is not allowed",
        "app/b.py:1: import of _hidden from redberry_webkit is not allowed",
    ]


def test_private_module_path_is_refused(tmp_path: Path) -> None:
    root = _project(tmp_path, {"main.py": "from redberry_webkit._internal import thing\n"})
    assert source_violations(root) == ["app/main.py:1: import of redberry_webkit._internal is not allowed"]


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            "from redberry_webkit.components.base import make",
            "import of redberry_webkit.components.base is not allowed",
        ),
        ("from redberry_webkit.web.icons import icon", "import of redberry_webkit.web.icons is not allowed"),
        ("import redberry_webkit.components.base as b", "import of redberry_webkit.components.base is not allowed"),
        (
            "from redberry_webkit.framework.pages import Page",
            "import of redberry_webkit.framework.pages is not allowed",
        ),
        ("import redberry_webkit.framework.app", "import of redberry_webkit.framework.app is not allowed"),
        ("from redberry_webkit.framework import pages", "import of redberry_webkit.framework.pages is not allowed"),
        ("from redberry_webkit.framework import api", "import of redberry_webkit.framework.api is not allowed"),
        ("from redberry_webkit.framework import audit", "import of redberry_webkit.framework.audit is not allowed"),
        (
            "from redberry_webkit.framework import mcp_info",
            "import of redberry_webkit.framework.mcp_info is not allowed",
        ),
        (
            "from redberry_webkit.framework import password",
            "import of redberry_webkit.framework.password is not allowed",
        ),
        ("import fastapi", "import of fastapi is not allowed"),
        ("import fastapi as f", "import of fastapi is not allowed"),
        ("import redberry_webkit", "import of redberry_webkit is not allowed"),
        ("import redberry_webkit as rw", "import of redberry_webkit is not allowed"),
        ("from fastapi import *", "import of * from fastapi is not allowed"),
        ("from redberry_webkit import *", "import of * from redberry_webkit is not allowed"),
        ("from redberry_webkit.framework import *", "import of * from redberry_webkit.framework is not allowed"),
        ("from redberry_webkit.config import *", "import of * from redberry_webkit.config is not allowed"),
    ],
)
def test_submodule_and_whole_package_imports_are_refused(tmp_path: Path, source: str, message: str) -> None:
    root = _project(tmp_path, {"main.py": source + "\n"})
    assert source_violations(root) == [f"app/main.py:1: {message}"]


@pytest.mark.parametrize(
    "source",
    [
        "import redberry_webkit.framework",
        "from redberry_webkit.framework import AppInfo, WebkitApp, build, run, ui, ui_violations",
        "from fastapi import APIRouter, Request, HTTPException",
        "from fastapi.responses import JSONResponse, StreamingResponse, Response, FileResponse",
        "from redberry_webkit.config import load_config",
        "from redberry_webkit.auth import client_ip",
        "from redberry_webkit.metrics import MetricsStore",
        "from redberry_webkit import config",
    ],
)
def test_allowed_imports_stay_allowed(tmp_path: Path, source: str) -> None:
    root = _project(tmp_path, {"main.py": source + "\n"})
    assert source_violations(root) == []


def test_public_framework_imports_are_allowed(tmp_path: Path) -> None:
    root = _project(
        tmp_path,
        {
            "main.py": (
                "from redberry_webkit.framework import AppInfo, WebkitApp, build, ui\n"
                "from redberry_webkit.framework import ui_violations\n"
            )
        },
    )
    assert source_violations(root) == []


# --- the shapes of the imports ----------------------------------------------------------------


def test_import_inside_a_function_is_refused(tmp_path: Path) -> None:
    root = _project(tmp_path, {"main.py": "def go():\n    import nicegui\n    return nicegui\n"})
    assert source_violations(root) == ["app/main.py:2: import of nicegui is not allowed"]


def test_import_as_is_refused(tmp_path: Path) -> None:
    root = _project(tmp_path, {"main.py": "import starlette.responses as sr\n"})
    assert source_violations(root) == ["app/main.py:1: import of starlette.responses is not allowed"]


def test_relative_imports_are_allowed(tmp_path: Path) -> None:
    root = _project(tmp_path, {"main.py": "from .helpers import go\nfrom . import other\n"})
    assert source_violations(root) == []


def test_nested_folders_are_scanned(tmp_path: Path) -> None:
    root = _project(tmp_path, {"pkg/deep/mod.py": "import markupsafe\n"})
    assert source_violations(root) == ["app/pkg/deep/mod.py:1: import of markupsafe is not allowed"]


def test_syntax_error_is_a_violation_not_a_crash(tmp_path: Path) -> None:
    root = _project(tmp_path, {"main.py": "def f(:\n    pass\n"})
    assert source_violations(root) == ["app/main.py:1: syntax error: invalid syntax"]


def test_files_are_scanned_in_sorted_order(tmp_path: Path) -> None:
    root = _project(tmp_path, {"b.py": "import nicegui\n", "a.py": "import markupsafe\n"})
    assert source_violations(root) == [
        "app/a.py:1: import of markupsafe is not allowed",
        "app/b.py:1: import of nicegui is not allowed",
    ]


# --- build refuses at startup ------------------------------------------------------------------


class _StubApp(WebkitApp):
    """An app that declares nothing: the source refusal must come before every other check."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def info(self) -> AppInfo:
        return AppInfo("Stub App", "stub_app", self._root)

    def register(self, ctx: AppContext) -> None:
        return


def _stub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: dict[str, str]) -> _StubApp:
    """A project with the given `app/` files, `ENV_FILE` pointed at an empty file and DEV off."""
    root = _project(tmp_path, files)
    env_file = tmp_path / "test.env"
    env_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("ENV_FILE", str(env_file))
    monkeypatch.delenv("DEV", raising=False)
    return _StubApp(root)


def test_build_refuses_an_app_with_a_bad_import(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = _stub(tmp_path, monkeypatch, {"main.py": "import starlette.responses\n"})
    with pytest.raises(ValueError, match=r"app/main\.py:1: import of starlette\.responses is not allowed"):
        build(app)


def test_build_lists_every_violation_one_per_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = _stub(tmp_path, monkeypatch, {"main.py": "import starlette.responses\nimport nicegui\n"})
    with pytest.raises(ValueError) as exc_info:
        build(app)
    assert str(exc_info.value).splitlines() == [
        "app/main.py:1: import of starlette.responses is not allowed",
        "app/main.py:2: import of nicegui is not allowed",
    ]


def test_build_refuses_before_the_missing_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The stub declares no page: without the source check first the refusal would be "no page declared".
    app = _stub(tmp_path, monkeypatch, {"main.py": "import nicegui\n"})
    with pytest.raises(ValueError, match="import of nicegui"):
        build(app)
