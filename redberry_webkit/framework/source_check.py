"""The startup source check: refuses the imports an app would use to go around the framework."""

from __future__ import annotations

import ast
from collections.abc import Sequence
from pathlib import Path
from typing import Final

_APP_DIR: Final = "app"
_FASTAPI: Final = "fastapi"
_WEBKIT: Final = "redberry_webkit"
_FRAMEWORK: Final = "redberry_webkit.framework"

#: The whole module trees the app must never import: the engine lives behind the framework.
_FORBIDDEN_TREES: Final = ("starlette", "markupsafe", "nicegui")

#: The refused modules: a module is refused when it equals one of these or starts with it plus a dot.
_FORBIDDEN_MODULES: Final = frozenset(
    {
        "fastapi.responses",
        "fastapi.templating",
        "fastapi.staticfiles",
        "fastapi.applications",
        "redberry_webkit.bootstrap",
        "redberry_webkit.web",
        "redberry_webkit.components",
    }
)

#: The whole packages are refused on a bare import: every refused name is reachable as an attribute.
_FORBIDDEN_PACKAGES: Final = frozenset({_FASTAPI, _WEBKIT})

#: The module files of `redberry_webkit.framework`: the app may only import the package re-exports.
_FRAMEWORK_MODULES: Final = frozenset(
    {
        "api",
        "api_token",
        "app",
        "app_css",
        "audit",
        "custom",
        "declarations",
        "mcp_info",
        "notify_info",
        "pages",
        "password",
        "source_check",
    }
)

#: The only names `fastapi.responses` may contribute, for the declared JSON API.
_RESPONSES_ALLOWED: Final = frozenset({"JSONResponse", "StreamingResponse", "Response", "FileResponse"})


def source_violations(project_root: Path) -> list[str]:
    """Every import of the `*.py` files under `<project_root>/app` that goes around the framework,
    one line each: `app/x.py:12: import of starlette.responses is not allowed`.

    Refused: any import of `starlette`, `markupsafe`, `nicegui` (and their submodules), of
    `fastapi.responses` (except `JSONResponse`, `StreamingResponse`, `Response`, `FileResponse`,
    for the JSON API), of `fastapi.templating`, `fastapi.staticfiles`, `fastapi.applications`
    (and their submodules), of `FastAPI` from `fastapi`, of `redberry_webkit.bootstrap`,
    `web` or `components` (and their submodules, also as `from redberry_webkit import web`),
    of any submodule of `redberry_webkit.framework` (only the package itself is allowed, and
    only its re-exported names: `from redberry_webkit.framework import pages` is refused), of
    the bare `import fastapi` / `import redberry_webkit` and of any `from fastapi import *` or
    `from redberry_webkit... import *`, and of any name starting with `_` from a
    `redberry_webkit` module. Imports inside functions and `import x as y` count. A file that
    does not parse is a violation, not a crash. Empty when there is no `app/` folder.
    """
    app_dir = project_root / _APP_DIR
    if not app_dir.is_dir():
        return []
    found: list[str] = []
    for path in sorted(app_dir.rglob("*.py")):
        found.extend(_file_violations(path, project_root))
    return found


def _file_violations(path: Path, project_root: Path) -> list[str]:
    """The violations of one file, in source order; a file that does not parse is one violation line."""
    rel = path.relative_to(project_root).as_posix()
    try:
        source = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return [f"{rel}: cannot be read as UTF-8"]
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        line = f":{exc.lineno}" if exc.lineno else ""
        return [f"{rel}{line}: syntax error: {exc.msg}"]
    visitor = _ImportVisitor(rel)
    visitor.visit(tree)
    return visitor.found


class _ImportVisitor(ast.NodeVisitor):
    """Collects the refused imports of one file, depth-first, so the lines come in source order."""

    def __init__(self, rel: str) -> None:
        """Remember the file the messages are prefixed with."""
        self._rel = rel
        self.found: list[str] = []

    def visit_Import(self, node: ast.Import) -> None:
        """Check every `import a.b` / `import a.b as c` of the statement."""
        for alias in node.names:
            reason = _refused_module(alias.name)
            if reason is not None:
                self.found.append(f"{self._rel}:{node.lineno}: {reason}")
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        """Check every name of one `from x import y` statement."""
        for reason in _refused_names(node.module, node.names, node.level):
            self.found.append(f"{self._rel}:{node.lineno}: {reason}")
        self.generic_visit(node)


def _refused_module(module: str) -> str | None:
    """The refusal for a whole-module import (`import x.y`), or None when it is allowed."""
    if _root(module) in _FORBIDDEN_TREES:
        return f"import of {module} is not allowed"
    if module in _FORBIDDEN_PACKAGES:
        return f"import of {module} is not allowed"
    if _is_refused(module) or _is_framework_submodule(module):
        return f"import of {module} is not allowed"
    if _is_webkit(module) and _has_private_segment(module):
        return f"import of {module} is not allowed"
    return None


def _refused_names(module: str | None, names: Sequence[ast.alias], level: int) -> list[str]:
    """The refusals of one `from ... import ...`, one line per refused name."""
    if level > 0 or module is None:
        # A relative import cannot reach a refused module from inside the app package.
        return []
    if _root(module) in _FORBIDDEN_TREES:
        return [f"import of {module} is not allowed"]
    if module == f"{_FASTAPI}.responses":
        # The one exception: the JSON API names are allowed, every other name is refused.
        return [
            f"import of {alias.name} from {module} is not allowed"
            for alias in names
            if alias.name not in _RESPONSES_ALLOWED
        ]
    if _is_refused(module) or _is_framework_submodule(module):
        return [f"import of {module} is not allowed"]
    if module == _FRAMEWORK:
        return _refused_framework_names(names)
    if module == _FASTAPI:
        return _refused_fastapi_names(names)
    if _root(module) == _WEBKIT:
        return _refused_webkit_names(module, names)
    return []


def _refused_framework_names(names: Sequence[ast.alias]) -> list[str]:
    """The refusals of `from redberry_webkit.framework import ...`: only the re-exports are allowed."""
    found: list[str] = []
    for alias in names:
        if alias.name == "*":
            found.append(f"import of * from {_FRAMEWORK} is not allowed")
        elif alias.name in _FRAMEWORK_MODULES:
            found.append(f"import of {_FRAMEWORK}.{alias.name} is not allowed")
        elif alias.name.startswith("_"):
            found.append(f"import of {alias.name} from {_FRAMEWORK} is not allowed")
    return found


def _refused_fastapi_names(names: Sequence[ast.alias]) -> list[str]:
    """The refusals of `from fastapi import ...`: `FastAPI`, the refused submodules and `*`."""
    found: list[str] = []
    for alias in names:
        if alias.name == "*":
            found.append(f"import of * from {_FASTAPI} is not allowed")
        elif alias.name == "FastAPI":
            found.append(f"import of FastAPI from {_FASTAPI} is not allowed")
        elif _is_refused(f"{_FASTAPI}.{alias.name}"):
            found.append(f"import of {_FASTAPI}.{alias.name} is not allowed")
    return found


def _refused_webkit_names(module: str, names: Sequence[ast.alias]) -> list[str]:
    """The refusals of a `from redberry_webkit... import ...`: refused submodules, `*` and private names."""
    found: list[str] = []
    if _has_private_segment(module):
        found.append(f"import of {module} is not allowed")
    for alias in names:
        if alias.name == "*":
            found.append(f"import of * from {module} is not allowed")
            continue
        combined = f"{module}.{alias.name}"
        if _is_refused(combined):
            found.append(f"import of {combined} is not allowed")
        elif alias.name.startswith("_"):
            found.append(f"import of {alias.name} from {module} is not allowed")
    return found


def _root(module: str) -> str:
    """The first segment of a dotted module path."""
    return module.split(".", 1)[0]


def _is_refused(module: str) -> bool:
    """Whether a module path equals a refused module or is one of its submodules."""
    return any(module == bad or module.startswith(f"{bad}.") for bad in _FORBIDDEN_MODULES)


def _is_framework_submodule(module: str) -> bool:
    """Whether a module path lives inside `redberry_webkit.framework`, which itself is allowed."""
    return module.startswith(f"{_FRAMEWORK}.")


def _is_webkit(module: str) -> bool:
    """Whether a module path is `redberry_webkit` or one of its submodules."""
    return module == _WEBKIT or module.startswith(f"{_WEBKIT}.")


def _has_private_segment(module: str) -> bool:
    """Whether a `redberry_webkit` path carries a private segment (`redberry_webkit._x`)."""
    return any(segment.startswith("_") for segment in module.split(".")[1:])
