# redberry-webkit — state and decisions

Last updated: 2026-12-31. Read this before asking "what did we decide".

## Direction (user decisions)

- **Declared pages and component catalogue in Python and Go as in Java** (decision of 2026-12-29). Apps are aligned one
  by one by the owner's choice, not all of them. Python: done in 0.22.0; Java is the reference of the catalogue.
- **Python, Go and Java stay**, aligned to the same rules (decisions of 2026-12-27). `redberry-webkit-ui` is
  retired and its files are edited here: `web/static/{app.css,app.js}`, `tests/ui/` (fixtures + golden HTML).
- UI per project (no single shared UI). Text shown in the UI is **Italian**; code (comments, variables, classes,
  methods) is **English**; project docs are English. API error payloads stay English.
- Config format is `.env` (`ConfigManager`).
- Python 3.12 minimum since 0.23.0 (projects run 3.12 in their Docker images and venvs).
- `redberry_webkit.framework` (v0.22.0, extra `[app]`) is what apps import: they declare name, config keys, pages, API
  and MCP. `bootstrap` (login, `/ui` gate, `/health`, `/ui/config`, logging, rate limit, lifespan loops, CLI) and `web`
  are its internal engine.
- Template docs files (`AGENTS.md`, `CLAUDE.md`, `README.md`, ...) are created once (`_skip_if_exists`): `copier update`
  never touches them.

## TODO

- Existing Python projects (dca_signal, mid_service_py, parallax-py, PRO-form, ragbot) still carry a hand-copied
  bootstrap and pin v0.6.0; each moves to the framework only when the owner chooses it.

## Enforcement

- `redberry-webapp-template/tools/check_template.py` (scaffold + invariants + scaffold ruff/pytest + `--trust`; a
  template pin behind this version is only a warning), run by the hooks installed with `python tools/install_hooks.py`
  (not versioned: rerun after a clone). Releases are not coupled to the template: see
  `~/.claude/guidelines/webkit-release.md`.
- This repo: `scripts/checks.bat|sh` (ruff check, ruff format --check with LF line endings, mypy, pytest); pre-push hook runs the same.

## Traps already hit

- copier mishandles staged changes on paths with spaces: the check scaffolds from a plain copy of the working tree.
- Starlette `TestClient` wants `httpx2`; non-ASCII header bytes go in as a list of tuples.
- On Windows always write files with `encoding="utf-8"`; `sed -i` can strip CRLF from `.bat`.
- Git hooks export `GIT_*` env vars; strip them before spawning git/copier.
