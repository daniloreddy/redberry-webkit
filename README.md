# redberry-webkit

Shared, project-agnostic framework for FastAPI dashboard apps. An app declares its name, config keys, pages, JSON API
and MCP endpoint; pages are composed only from the [component catalogue](redberry_webkit/COMPONENTS.md). The
framework refuses raw HTML, free routes and own CSS rules at startup. The same model as `redberry-webkit-j`.

## Minimal app

`app/__init__.py` is empty. `app/main.py`:

```python
from pathlib import Path

from redberry_webkit.framework import AppContext, AppInfo, ConfigKey, PageRequest, PageResponse, WebkitApp, build, ui


async def home(req: PageRequest) -> PageResponse:
    return req.render(ui.title("Home"), ui.text(req.config.get("GREETING", "")))


class HelloApp(WebkitApp):
    def info(self) -> AppInfo:
        return AppInfo("Hello", "hello", Path(__file__).resolve().parent.parent)

    def config(self) -> list[ConfigKey]:
        return [ConfigKey.text("GREETING", "Messaggio", default="Ciao.")]

    def register(self, ctx: AppContext) -> None:
        ctx.page("/", "Home", "home", home)


running = build(HelloApp())
asgi = running.asgi
```

`app/__main__.py`:

```python
from redberry_webkit.framework import run

from .main import running

run(running, "app.main:asgi")
```

Then `python -m app set-password` once, and `python -m app` (`--host`, `--port`, `--dev`, `--env-file`).

## What the framework provides

| Area | What the app gets |
|---|---|
| Login | password login, JWT session cookie, brute-force block, `set-password` and `generate-token` commands |
| Chrome | header, menu from the declared pages, footer, light/dark theme, served `htmx` and ECharts |
| Pages | `ctx.page(...)` with POST, detail and fragment routes, all behind the login; `ui` components only |
| Settings | `/ui/config` page from the declared `ConfigKey`s, saved to `.env`, hot-reloaded |
| JSON API | `ApiInfo` + `ctx.api(router)`: metrics, per-IP rate limit, Bearer token, closed without tokens |
| MCP | `McpInfo`: `/mcp` behind its own tokens, rate limit and concurrency cap |
| Security | escaped output, same-origin check, security headers, body cap, redacted logs |
| Operations | `/health`, rotating logs and `metrics.db` retention in `data/` (or `DATA_DIR`), lifecycle hooks, background loops |
| Guards | startup checks of imports, `static/app.css` (variables only) and custom components; `ui_violations` for tests |

`bootstrap` and `web` are the internal engine: apps import only `redberry_webkit.framework`. The other modules stay
usable on their own:

| Module | What it does |
|---|---|
| `env_resolver` | `resolve_env_path()`: `--env-file` > `ENV_FILE` > `./.env`; parent directories never searched |
| `auth` | `AuthManager` (JWT cookie session, scrypt, rate limiting), `verify_api_token`, `is_secure_context`, `client_ip` |
| `config` | `ConfigManager`: `.env`-backed, hot-reload via mtime polling, writable from a UI |
| `logging_utils` | `redact()` + `CredentialFilter`: scrubs passwords, tokens and secrets from logs |
| `timezone_utils` | `resolve_timezone()`: safe `ZoneInfo`, falls back to UTC with a warning |
| `credentials` | `watch_loop()` / `CredentialsStatus`: expiry monitor of an external CLI's credentials file |
| `metrics` | `MetricsStore`: async request history on SQLite |
| `origin_check` | `is_same_origin()`: same-origin check for state-changing requests |

## Installing in a consumer app

Requires Python 3.12 or newer.

`requirements.txt` (add the `mcp` extra, `[app,mcp]`, for an MCP endpoint):

```
redberry-webkit[app] @ git+https://github.com/daniloreddy/redberry-webkit.git@v0.24.0
```

```bash
pip install -r requirements.txt
```

The import name is `redberry_webkit` (underscore).

## Running the example

`_examples/basic` is a complete app: dashboard, list page, component catalogue and JSON API. The library is not
installed in this repository's venv, so `PYTHONPATH` must point to the repository root. After the venv exists
(`scripts/checks.sh` creates it):

```bash
cd _examples/basic
cp .env.example .env
PYTHONPATH=../.. ../../.venv/bin/python -m app set-password
PYTHONPATH=../.. ../../.venv/bin/python -m app
```

Windows (PowerShell), from the same folder: `$env:PYTHONPATH = "..\.."`, then `..\..\venv\Scripts\python -m app ...`.

`python -m app set-password [--env-file PATH]` sets the dashboard password (at least 8 characters); restart a running
app afterwards. `python -m app generate-token` prints a random API token for `API_TOKENS` (nothing is
stored).

## Versioning

Every fix or feature gets a new semver tag (`vX.Y.Z`). Consumer apps update the pin in their own `requirements.txt`
explicitly: nothing propagates by itself.

## Development

```bash
scripts\checks.bat   # Windows
scripts/checks.sh    # Linux/Mac
```

Creates and activates the venv, installs `requirements.dev.txt`, runs `ruff check .`, `ruff format --check .` (also
enforces LF line endings; fix with `ruff format .`), `mypy redberry_webkit tests`, `pytest`.

## License

MIT, see [LICENSE](LICENSE).
