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
| Pages | `ctx.page(...)` with POST, detail and fragment routes, all behind the login; `ui` components only; a failing handler answers an error page (detail only in the log) |
| Settings | `/ui/config` page from the declared `ConfigKey`s, saved to `.env`, hot-reloaded |
| JSON API | `ApiInfo` + `ctx.api(router)`: one or more prefixes, metrics, per-IP rate limit, Bearer token, closed without tokens; `error_format` picks the error body |
| MCP | `McpInfo`: `/mcp` behind its own tokens, rate limit and concurrency cap, one metrics row per request |
| Notifications | `NotifyInfo`: Telegram and email channels, `NOTIFY_*` keys, a test button on `/ui/config`, `ctx.notifier` |
| Security | escaped output, same-origin check, security headers, body cap, redacted logs |
| Operations | `/health`, rotating logs and `metrics.db` retention in `data/` (or `DATA_DIR`), lifecycle hooks, background loops |
| Guards | startup checks of imports, `static/app.css` (variables only) and custom components; `ui_violations` for tests |

`bootstrap` and `web` are the internal engine: apps import only `redberry_webkit.framework`. The other modules stay
usable on their own:

| Module | What it does |
|---|---|
| `env_resolver` | `resolve_env_path()`: `--env-file` > `ENV_FILE` > `./.env`; parent directories never searched |
| `auth` | `AuthManager` (JWT cookie session, scrypt, rate limiting), `verify_api_token`, `is_secure_context`, `client_ip` |
| `config` | `ConfigManager`: `.env`-backed, hot-reload via mtime polling, writable from a UI (`save(updates, clears)`); a malformed `.env` raises `EnvFileError` |
| `logging_utils` | `redact()` + `CredentialFilter`: scrubs passwords, tokens and secrets from logs |
| `timezone_utils` | `resolve_timezone()`: safe `ZoneInfo`, falls back to UTC with a warning |
| `credentials` | `watch_loop()` / `CredentialsStatus`: expiry monitor of an external CLI's credentials file |
| `metrics` | `MetricsStore`: async request history on SQLite |
| `origin_check` | `is_same_origin()`: same-origin check for state-changing requests |

## JSON API

Declare `ApiInfo(prefix)` in `WebkitApp.api()` and register the routes with `ctx.api(router)`: the framework adds the
`API_TOKENS` and `RATE_LIMIT` keys, answers 503 while no token is configured, and records one metrics row (kind `api`)
per call. `extra_prefixes` serves the same routes under more prefixes (each valid on its own, none overlapping);
`error_format` chooses the error body, `{"detail": "..."}` by default or the OpenAI shape
`{"error": {"message": "...", "type": "..."}}` with 400 for a malformed request. `ApiError(status, type, message)`
raises an `HTTPException` carrying its own `type` (sent only in the OpenAI format).

```python
from redberry_webkit.framework import ApiErrorFormat, ApiInfo, WebkitApp


class ProxyApp(WebkitApp):
    def api(self) -> ApiInfo:
        return ApiInfo("/v1", extra_prefixes=("/completion",), error_format=ApiErrorFormat.OPENAI)
```

Every prefix goes through the same Bearer gate, one per-IP rate limit, body cap and metrics; the closed-API banner and
the config help name them all (`/v1/*, /completion/*`).

## Notifications

Declare `NotifyInfo()` in `WebkitApp.notifications()`: the app gets the `NOTIFY_*` keys on `/ui/config` (Telegram bot
token and chat id; SMTP host, port, user, password, sender and recipients) and the `Invia notifica di prova` button.
A channel is used only when complete. The `notify` extra (`[app,notify]`) is needed.

```python
from pathlib import Path

from redberry_webkit.framework import (
    AppContext,
    AppInfo,
    BannerKind,
    NoChannelsError,
    NotifyError,
    NotifyInfo,
    PageRequest,
    PageResponse,
    WebkitApp,
    build,
    ui,
)


class AlertApp(WebkitApp):
    def info(self) -> AppInfo:
        return AppInfo("Alert", "alert", Path(__file__).resolve().parent.parent)

    def notifications(self) -> NotifyInfo:
        return NotifyInfo()

    def register(self, ctx: AppContext) -> None:
        notifier = ctx.notifier

        async def alert(req: PageRequest) -> PageResponse:
            try:
                await notifier.notify("Avviso", "Un evento da controllare")
            except NoChannelsError:
                return req.render(ui.banner(BannerKind.WARN, "Nessun canale configurato."))
            except NotifyError:
                return req.render(ui.banner(BannerKind.ERR, "Invio non riuscito (vedi log)."))
            return req.render(ui.banner(BannerKind.OK, "Avviso inviato."))

        ctx.page("/", "Home", "home", alert)


running = build(AlertApp())
asgi = running.asgi
```

`await ctx.notifier.notify(subject, body)` sends to every channel and raises `NoChannelsError` when none is configured,
or `NotifyError` when all failed. Both are exported by `redberry_webkit.framework`; catch `NoChannelsError` first, it is a
subclass of `NotifyError`. Messages never carry a secret or a URL.

## MCP endpoint

Declare `McpInfo(build_server=...)` in `WebkitApp.mcp()`. `build_server` returns an `MCPServer` with at least one tool
(an app without tools refuses to start). The endpoint is `/mcp` by default, stateless streamable HTTP with JSON answers,
and needs a Bearer token from `MCP_AUTH_TOKENS` (set on `/ui/config`; empty keeps it closed with 503). The `mcp` extra
(`[app,mcp]`) is needed.

```python
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from redberry_webkit.framework import AppContext, AppInfo, McpInfo, PageRequest, PageResponse, WebkitApp, build, ui


def build_server() -> MCPServer:
    server = MCPServer("hello")

    @server.tool(name="hello_greet", description="Greets a name")
    async def hello_greet(name: str) -> str:
        return f"Ciao {name}"

    return server


class HelloApp(WebkitApp):
    def info(self) -> AppInfo:
        return AppInfo("Hello", "hello", Path(__file__).resolve().parent.parent)

    def mcp(self) -> McpInfo:
        return McpInfo(build_server=build_server)

    def register(self, ctx: AppContext) -> None:
        async def home(req: PageRequest) -> PageResponse:
            return req.render(ui.text("MCP endpoint at /mcp."))

        ctx.page("/", "Home", "home", home)


running = build(HelloApp())
asgi = running.asgi
```

Limits and defaults are declared in `McpInfo` (`path`, `rate_limit` `60/minute`, `max_concurrent` `8`, body cap 4 MiB);
the settings page can change the limits. The example app serves the read-only tool `example_items_list`.

## Installing in a consumer app

Requires Python 3.12 or newer.

`requirements.txt` (add the extras the app uses: `notify` for notifications, `mcp` for an MCP endpoint, e.g.
`[app,notify,mcp]`):

```
redberry-webkit[app] @ git+https://github.com/daniloreddy/redberry-webkit.git@v0.27.0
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
