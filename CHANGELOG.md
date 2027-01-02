# Changelog

## v0.27.0

- **A malformed `.env` refuses the start:** a `.env` that is not valid UTF-8 or holds a line python-dotenv cannot parse
  stops the app at boot with one stderr line (`cannot start: <path>: line <n> is not valid`, or `...: not valid UTF-8`;
  the line itself is never printed) and exit code 1; the file is left exactly as it is. A save on such a file answers
  409 `Impostazioni non salvate: .env non è scrivibile (vedi log)` and writes nothing; a running app that finds the
  file broken on reload logs one warning per change and keeps the cached values.
- **A failing UI handler answers an HTML page:** an unhandled exception in a page handler is logged with its traceback
  and answered with the 500 page `Errore interno` in the page's chrome; a refused body is the 413 page
  `Richiesta troppo grande`, a malformed form the 422 page `Richiesta non valida`. The exception's detail never reaches
  the browser; a custom `HTTPException` (e.g. a 404) keeps its JSON answer.
- **A blank `HOST` means `127.0.0.1`:** an empty or whitespace `HOST` falls back to `127.0.0.1` (it used to be used
  as is); `--host` with a blank value ends the process with one stderr line and exit code 2.
- **Values with backslashes are stored:** a value ending in `\` is written and read back unchanged (it used to be
  refused), and so are `\\host\share`, quotes, `#` and newlines. `.env` is rewritten from its own text: untouched lines
  (comments and blank lines included) are kept byte for byte, a replaced or added key is single-quoted with `\` and
  `'` escaped, a duplicate key is dropped, the file keeps its mode (a new one is 0o600) and a symlinked `.env` stays
  a link. A value holding `${NAME}` cannot be stored: the save raises and writes nothing.
- **One write per save:** `/ui/config` saves updates and clears in a single rewrite of `.env`
  (`ConfigManager.save(updates, clears)`), so either every key lands or none does; clearing a key that is not in the
  file no longer creates or touches the file.
- **A malformed form body answers 422:** a multipart/form body Starlette refuses as a 400 (on `/auth/login`,
  `/ui/config` and `PageRequest.form()`) is 422 `{"detail": "invalid form body"}`.
- **Several API prefixes:** `ApiInfo.extra_prefixes` (default `()`; a bare string is refused) serves the same routes
  under every prefix, behind the same Bearer gate, one shared per-IP rate limit, body cap and metrics. Every prefix
  is validated like `prefix` and no two may overlap (`ApiInfo prefixes overlap: '/v1' and '/v1/x'`). The closed-API
  banner and the config help name every prefix (`/v1/*, /completion/*`); an `McpInfo.path` is refused against every
  prefix.
- **API error format:** `ApiInfo.error_format` chooses the error body: `ApiErrorFormat.DETAIL` (default,
  `{"detail": "..."}`, malformed request 422) or `ApiErrorFormat.OPENAI` (`{"error": {"message": "...", "type": "..."}}`,
  malformed request 400; an app's own 422 stays 422). `ApiError(status, type, message)` raises an `HTTPException` with
  its own `type` (sent only in the OpenAI format); `ApiError` and `ApiErrorFormat` are exported by
  `redberry_webkit.framework`.
- **Icon `mail`:** the shared icon set gains `mail`.
- **`aria-label` on the chrome:** the menu links (the active entry included), the theme button and the logout button
  carry an `aria-label` next to their `title`.
- **`ALLOWED_CLASSES` is the set of the three ports:** `refresh-lbl` and `wk-has-live-status` (the live status line of the
  chrome) are in. A test checks that every class selector of `app.css` is listed.

### Breaking

- A `.env` that is not valid UTF-8 or holds a broken line stops the app at start (exit 1) instead of starting with the
  values that could be read; the file is untouched.
- A page handler that raises answers the generic 500 page and its detail is only in the log; a handler returning
  anything but a `PageResponse` gets the same page (both used to answer the exception's JSON).
- `ConfigManager` writes with its own rewrite: a replaced or added value is single-quoted (no more `set_key`), and a
  value holding `${...}` raises `EnvFileError` instead of being stored as something else.
- `primary` and `wk-show` left `ALLOWED_CLASSES` (no rule in `app.css`): the UI audit answers `unknown class` for an app
  template that still uses them.
- Internal: `ApiGuard(...)` takes `policy: ApiErrorPolicy` instead of `prefix`, and `PageRequest`/`_make_endpoint` take
  `api_scope` (the glob pattern, e.g. `/v1/*, /completion/*`) instead of `api_prefix`.

## v0.26.0

- **Corrupt `auth.json` refused, never touched:** an undecodable, unparsable or non-object `auth.json` stops the app at boot with one line
  (`cannot start: auth file <path> is not valid JSON: restore a backup, or delete it and run set-password`) and exit code 1; the file is
  left exactly as it is. A missing or empty `secret` is regenerated and saved. A failed save no longer publishes the in-memory state
  (`set_password` keeps the old hash until the file is written).
- **A blank value in `.env` means the declared default**, for every config key: `KEY=` or `KEY=   ` falls back to the default instead of
  overriding it with an empty string.
- **`X-Forwarded-Proto` counts only from `TRUSTED_PROXIES`**, like `X-Forwarded-For`: behind a proxy that is not trusted the session
  cookie follows the connection scheme, not the header. uvicorn's own `proxy_headers` (on by default) are switched off, so the peer
  address webkit tests is the real one, not `X-Forwarded-For`'s.
- **`PORT` is checked at start:** empty means 8000, a value outside 1..65535 ends the process with one stderr line and exit code 2 (the
  value is never printed). `--port` on the command line is range-checked the same way.
- **Empty login password:** a POST without a password field (or empty) answers `/login?error=invalid` like any wrong password, instead of
  a 422.
- **`REFRESH_INTERVAL` range 2..3600 seconds:** a saved value outside the range is refused with
  `Intervallo auto-refresh non valido (da 2 a 3600 secondi)`.
- **Closed API text names the prefix:** the banner on a page of an app with `ApiInfo` and no valid token reads
  `API_TOKENS non configurato: API chiuse, ogni chiamata riceve 503 (<prefix>/*). Imposta almeno un token in Impostazioni.`, with the
  app's own prefix.
- **`generate-token` never repeats its arguments:** a bad argument exits 2 without echoing the value (same silent parser as `set-password`).
- **404 and 405 answer in lower case:** `not found` and `method not allowed`, like the Go and Java ports; a custom detail is untouched.
- **`AppInfo.token_ttl`:** the app declares the session duration (JWT and cookie, default 7 days); `AppSpec.token_ttl_s` carries it to
  the auth manager.
- **Static assets are revalidated by the browser:** files under `/ui/_assets/` and `/ui/_static/` are sent with
  `Cache-Control: no-cache` (as in Go): the browser asks the server every time, and a matching `ETag` answers 304 with the same header.
  Favicon and logo keep `public, max-age=86400`: they are separate routes.
- **Install pin:** `README.md` shows `v0.26.0`.

### Breaking

- `is_secure_context` now takes `(headers, client_host, trusted_proxies, connection_secure)`; it no longer reads `AUTH_SECURE_COOKIE`
  itself (the framework reads it and forces the flag).
- A blank key in `.env` no longer overrides a declared default with an empty string: it means "not set".
- Behind a proxy that is not in `TRUSTED_PROXIES` the session cookie is no longer `Secure` (it follows the connection scheme): set
  `TRUSTED_PROXIES` to the proxy's IP, or `AUTH_SECURE_COOKIE=1` to force the flag.

## v0.25.0

- **Notifications** (new extra `notify`, `httpx`): `redberry_webkit.notify` sends one message to every complete channel,
  Telegram (bot token + chat id) and email (SMTP host + recipients + sender or user). An app opts in with
  `WebkitApp.notifications()` returning `NotifyInfo`; it then gets the eight `NOTIFY_*` keys on `/ui/config`, the
  `Invia notifica di prova` button (`POST /ui/config/notify-test`, behind the login and the origin check) and
  `ctx.notifier`. A send goes to every channel in parallel within 20 s and succeeds when one channel delivered.
- **Notify errors exported:** `NotifyError` and `NoChannelsError` (the latter a subclass of the former) are importable from
  `redberry_webkit.framework`, so an app can catch the failures of `ctx.notifier.notify()` without the `notify` internals.
  They live in `redberry_webkit.notify_errors`, which needs no optional import; `redberry_webkit.notify` re-exports them.
- **Email:** port 465 is implicit TLS, otherwise STARTTLS when offered; the certificate is always checked. A user name is
  sent only over TLS: without it the send fails before the login. Without a user, a server without TLS is accepted.
- **MCP aligned with redberry-webkit-j:** `McpInfo` gains `path` (default `/mcp`; `/ui`, `/auth`, `/login`, `/static`,
  `/health` and the API prefix are refused), `rate_limit` (default `60/minute`) and `max_concurrent` (default `8`). The
  declared defaults apply when `.env` holds an invalid value, warned once. A blank value means the default.
- **MCP metrics:** every request to the endpoint writes one metrics row with `kind` `mcp` (API rows get `api`), without
  the Authorization header and the body. Refused requests (429, 401, 503) are recorded too.
- **MCP tools are required:** an app whose `build_server` registers no tool refuses to start.
- **Config page order:** the MCP keys come before the API keys.
- **Example app:** the `notify` button test, a `notifications()` declaration and the read-only MCP tool
  `example_items_list` at `/mcp`; the new keys are in `.env.example`.
- **Install pin:** `README.md` shows `v0.25.0`.

### Breaking

- The eight `NOTIFY_*` names are reserved by the framework: an app that declares one is refused at startup.
- An `McpInfo` whose `build_server` registers no tool refuses to start (it used to start and answer with no tools).
- Direct `mount_mcp` users: every request to the endpoint now also writes a metrics row (`kind` `mcp`). An app that
  records its own MCP rows must drop one of the two. `McpGuard(...)` takes the metrics store as its third argument.
- `bootstrap.BODY_LIMIT_EXEMPT_PATHS` is gone: use `WebApp.body_limit_exempt`, a set of exact paths (not prefixes), per app.
- New extra `notify`: install `redberry-webkit[app,notify]` to use notifications; `mcp` still needs `[app,mcp]`.

## v0.24.0

- **`LOG_LEVEL`** (default `INFO`): the root log level, read from `.env` and applied within 5 seconds. An invalid value keeps
  the current level. Like `UI_RATE_LIMIT`, it exists in every app on the framework; `AppSpec` apps keep their own keys.
- **`UI_RATE_LIMIT`** (default `60/minute`): POST requests under `/ui` are limited per IP; over the limit the answer is 429
  with `Retry-After` and `Troppe richieste, riprova tra poco`. An unparseable value means no limit, logged once.
- **A blank rate limit in `.env` means the default**, for `RATE_LIMIT`, `UI_RATE_LIMIT` and `MCP_RATE_LIMIT`. A limit of
  zero is refused (422 on `/ui/config`, unparseable in the file).
- **`MCP_RATE_LIMIT`** is checked on save, like `RATE_LIMIT` and `UI_RATE_LIMIT`.
- **409 when `.env` cannot be written:** a refused `/ui/config` save answers `Impostazioni non salvate: .env non è scrivibile
  (vedi log)` with status 409.
- **Texts aligned with redberry-webkit-j and redberry-webkit-go**: same labels and help for the framework keys.
- **Example app:** `HOME_NOTICE` (empty = hidden) replaces `HOME_GREETING`; `REFRESH_INTERVAL` (2 to 3600 s, default 5)
  replaces `LIVE_SECONDS`.

### Breaking

- An app can no longer declare `LOG_LEVEL` or `UI_RATE_LIMIT`: the framework owns them, as it does `METRICS_RETENTION_DAYS`
  and the API keys. Remove the declaration.
- POST requests under `/ui` are limited to 60/minute per IP by default. A busy form may hit the limit: raise `UI_RATE_LIMIT`.
- A blank rate limit in `.env` now means the default, not "no limit".

## v0.23.0

- **`DATA_DIR`**: a boot setting (environment variable or `.env`) that chooses the data directory, default `data/` in the project. It holds
  `auth.json` (dashboard password), `metrics.db` and the logs: move the existing files when you set it, or the app starts without a password.
- **`python -m app generate-token`** prints one random API token, for `API_TOKENS`, without starting the server.
- **Login check slots:** a login waits at most 2 s for a check slot and otherwise answers `?error=limited`. A check
  that times out keeps its slot until it really ends, so slow checks cannot stack up.
- **Log redaction** also covers `*_AUTH_TOKENS`, `token` and comma-separated lists of secrets.
- **UTC log timestamps**: log lines carry UTC, so a log read on any machine is unambiguous.
- **Metrics purge every 6 hours** (was every hour), still keeping `METRICS_RETENTION_DAYS`.

### Breaking

- Python 3.12 is the minimum (`requires-python >=3.12`).
- `AuthManager.ui_storage_secret` and `request_view.STATUS_CELL_SLOT` are removed. An old `auth.json` still loads.
- A refused `/ui/config` save answers 422 (it was 400).
- `DATA_DIR` can no longer be declared as a config key.

## v0.22.1

- **Pager:** on the first and last page `ui.pager` shows the unavailable first/previous/next/last items as
  disabled instead of dropping them, as Java, Go and the contract do.

## v0.22.0

- **Declared-pages framework.** New `redberry_webkit.framework` (extra `[app]`), the same model as
  `redberry-webkit-j`: an app subclasses `WebkitApp` and declares `AppInfo`, `ConfigKey`s, pages
  (`ctx.page(...)`), JSON API (`ApiInfo` + `ctx.api(router)`), MCP (`McpInfo`) and lifecycle hooks, then
  `build`/`run`. Startup refuses imports that go around it, a `static/app.css` that does more than redefine
  `--*` variables, and invalid declarations.
- **Component catalogue.** New `redberry_webkit.components` (`ui`): sealed, escaped components with the same HTML
  as Java, documented in `redberry_webkit/COMPONENTS.md`. `CustomComponent` covers, with a written reason, what the
  catalogue does not; `ui_violations` audits a page in tests. `tools/check_catalogue.py` compares the goldens with
  `redberry-webkit-j`.
- **`python -m app set-password`** (`redberry_webkit/framework/password.py`): sets the dashboard password, replacing
  each project's `scripts/set_password.py`.
- **Shared CSS/JS** for the components: confirm, dependent fields, live areas, charts (`app.js` loads ECharts only
  where there is one), double-submit guard. No inline style left in the chrome.
- **Expired session on an htmx request** answers 200 with `HX-Redirect: /login` instead of the 302.
- **Example app** in `_examples/basic`.

### Breaking

- The legacy NiceGUI module `redberry_webkit.ui`, the `nicegui` extra and its tests are removed.
- `create_app(AppSpec)` is internal, like `redberry_webkit.bootstrap` and `redberry_webkit.web`: apps import only
  `redberry_webkit.framework`. No raw HTML, free routes or own CSS rules.

### Upgrading to 0.22.0

An app moves only when its owner chooses to; until then it stays on its old pin. The code lives in `app/`
(`app/main.py` declares, `app/__main__.py` runs), as in `_examples/basic`.

| Before | Now |
|---|---|
| `AppSpec(name, slug, project_root)`, footer text, language | `AppInfo(name, slug, project_root, footer_right, lang)` |
| `nav_items` | `ctx.page(path, title, icon, handler)`; `Impostazioni` is added by itself |
| `config_fields`, `config_defaults`, `secret_keys` | `WebkitApp.config()` returning `ConfigKey.text/number/bool/textarea/select/secret/hidden` |
| `API_TOKENS`, `RATE_LIMIT`, `MCP_*`, `METRICS_RETENTION_DAYS` in the app | remove: the framework adds them (declaring one is refused) |
| `validate_config` | no equivalent: use typed keys and check values where they are read |
| `extra_head`, own CSS | `static/app.css` with variables only; `CustomComponent` |
| `routers` with UI pages | `ctx.page(...)` and its `.get`/`.post` routes |
| `routers` with a JSON API, `verify_api_token`, `limiter.limit`, manual metrics | `ApiInfo(prefix, rate_limit)` + `ctx.api(router)`: all automatic, one prefix |
| `max_body_bytes` | `ApiInfo(max_body_bytes=...)`, an int; without an API the default 4 MiB applies |
| templates and `Markup` pages, `layout.render_page` | `req.render(...)` / `req.fragment(...)` with `ui` components |
| `RedirectResponse`, `status_badge`, `open_api_banner` | `req.redirect`, `ui.status`/`Cell.status`; the banner is shown on the home page by itself |
| `add_startup`, `add_background`, `add_shutdown` | `ctx.on_startup`, `ctx.background`, `ctx.on_shutdown` |
| `mount_mcp(web, build_server)` | `WebkitApp.mcp()` returning `McpInfo(build_server)` |
| `create_app(spec)` + `run(import_string, web)` | `running = build(App())`, `asgi = running.asgi`, `run(running, "app.main:asgi")` |
| `scripts/set_password.py` (delete it) | `python -m app set-password`, then restart a running app |

Tests use `running.asgi`, `running.session_cookie()`, `running.page_hrefs()` and `ui_violations`.

## v0.21.0

- **Every request body is capped.** New `AppSpec.max_body_bytes` (default 4 MiB, or a callable read on every request
  for a value kept in config): a route that reads a larger body, declared or chunked, answers 413
  `{"detail": "request body too large"}` through the app's own exception handlers. `/mcp` keeps its own cap
  (`mount_mcp(max_request_body_size=...)`).
- **Rate limit before the token.** On a route with `web.limiter.limit(...)` and `web.verify_api_token` the limit is
  now checked first: a flood with a wrong token gets 429 instead of an endless 401. Routes do not change, a request
  still counts once.
- **CI**: GitHub Actions runs `scripts/checks.sh` on push and pull request to `main`.

### Upgrading to 0.21.0

- A project that receives more than 4 MiB (uploads, base64 images, attachments, database restore) must set
  `max_body_bytes` in its `AppSpec`, forms under `/ui` included. A lower cap inside a route still works.
- A project's own body-reading helper that only repeats the cap can be deleted.
- Requests with a missing or wrong token now consume the client's rate limit.

## v0.20.0

- **APIs closed without tokens.** While `API_TOKENS` holds no valid token, every route protected by
  `verify_api_token` answers 503 (`API disabled: API_TOKENS not configured`) instead of being open without
  authentication; there is no option to reopen it. The `open_api_banner`/`api_tokens_field` texts changed to
  match ("API chiuse, ogni richiesta riceve 503"). Same public names, only behaviour and texts change.
- **`.env` lookup order: `--env-file` > `ENV_FILE` > `./.env`.** `resolve_env_path()` reads the `--env-file` CLI
  flag first, then the `ENV_FILE` env var, then the `.env` in the current directory; parent directories are never
  searched (`find_dotenv` is gone). An app started from a subfolder no longer finds a parent's `.env`.
- **`REFRESH_INTERVAL` minimum 2 seconds.** The config page refuses values below the new `REFRESH_INTERVAL_MIN_S`
  (2) instead of 1; the rejection message follows the constant.
- **Same-origin check on `/ui` and `/auth/` writes.** New framework-free `origin_check.is_same_origin()` (same
  logic as the Java webkit): a state-changing request with neither `Sec-Fetch-Site: same-origin` nor a matching
  `Origin` is refused with 403 (`Richiesta rifiutata: origine non valida`). `create_app` wires it for `/ui` and
  `/auth/` paths; `X-Forwarded-Host` is honoured only from an IP in `trusted_proxies`.
- **HTMX and ECharts served by webkit.** `web/static/` vendors `htmx.min.js` (2.0.4, 0BSD) and `echarts.min.js`
  (5.6.0, Apache-2.0) — see `web/static/THIRD-PARTY.md`, copied byte for byte, never edited — served by the host
  at `/ui/_assets` like the other static files. The shared layout loads HTMX itself
  (`/ui/_assets/htmx.min.js`); ECharts is only served: a project that charts adds its own `<script>` tag pointing
  at `/ui/_assets/echarts.min.js`. `*.min.js` is marked `-text` in `.gitattributes`.
- **`redberry_webkit.mcp` restored** (extras `[app,mcp]`: mcp >= 2, limits), after its removal in v0.14.3. The
  project builds its own `MCPServer` and calls `mount_mcp(web, build_server)`: stateless-JSON streamable HTTP at
  `/mcp` behind `McpGuard` — global rate limit (`MCP_RATE_LIMIT`, an unparseable value falls back to the default
  with one warning), global concurrency cap (`MCP_MAX_CONCURRENT`, over-cap requests wait up to 2 s then 503
  `server busy`), then a fail-closed Bearer check on **`MCP_AUTH_TOKENS`** (its own key, never `API_TOKENS`;
  unset = 503). `MCP_CONFIG_DEFAULTS`/`MCP_CONFIG_FIELDS` plug the guard settings into `AppSpec`;
  `current_client()` and `validation_message()` are tool helpers.

### Upgrading to 0.20.0

- Set `API_TOKENS` before upgrading, or every API answers 503; tests calling an API need a token; texts of the
  banner changed.
- `--env-file` now beats `ENV_FILE`; an app started from a subfolder no longer finds the `.env` of a parent folder.
- `REFRESH_INTERVAL=1` is refused by the config page.
- Tests that POST to `/ui` or `/auth/` need `TestClient(app, headers={"Sec-Fetch-Site": "same-origin"})`; scripts
  must send `Sec-Fetch-Site` or `Origin`; a reverse proxy that changes `Host` must send `X-Forwarded-Host` and be
  in `TRUSTED_PROXIES`.
- Delete `static/htmx.min.js` and its `<script>` in `EXTRA_HEAD` (otherwise HTMX loads twice); delete
  `static/echarts.min.js` and point its tag to `/ui/_assets/echarts.min.js`.
- MCP: extras `[app,mcp]`, tokens in `MCP_AUTH_TOKENS`.

## v0.19.0

- **Shared open-API warning.** `WebApp.open_api_banner(scope)` returns the dashboard banner shown while
  `API_TOKENS` is unset (API open without authentication), empty once a token is configured; styled by the new
  shared `.wk-banner.warn` class. `api_tokens_field(scope)` (in `redberry_webkit.web`) is the standard `API_TOKENS`
  field for the config page. `scope` names the protected routes (e.g. `/v1/*`). Every project with
  `web.verify_api_token` routes uses both and drops its own banner markup and `.banner` CSS.
- **Shared page banners.** `.wk-banner` with `.ok`/`.err`/`.warn`/`.info` styles every message (action results,
  errors), the login and config forms included: the form-scoped `.wk-form .banner` is gone, one banner class
  everywhere. Projects drop their own banner classes (`.banner`, `.pf-banner`, `.rb-banner`).
- **Standard `METRICS_RETENTION_DAYS` field.** `metrics_retention_field()` (in `redberry_webkit.web`) is the
  config-page field for the skeleton key; the config page rejects values below 1. Projects drop their own
  `METRICS_RETENTION_DAYS` default (already a skeleton default) and their own minimum check.
- **`body_error_detail(exc)`** (in `redberry_webkit.bootstrap`): the error message for a hand-parsed JSON body
  (`json.loads` + `model_validate`, or `model_validate_json`): the first validation error, else `invalid JSON body`.
  Replaces the per-project `"invalid request body"`/`"invalid JSON body"` fallbacks.

## v0.18.0

- **Metrics retention runs in webkit.** The `create_app` lifespan purges `metrics.db` at startup and then every
  hour, keeping `METRICS_RETENTION_DAYS` days (new skeleton config default `30`, minimum 1, hot-reloaded). A failed
  purge (e.g. a locked database) is logged as a warning and retried on the next cycle, it never stops the app.
  Projects drop their own purge code (background loop or throttled `purge_old` in the record helper); keeping it
  for a while is harmless, it only purges twice.

## v0.17.1

- **Fix `validation_detail` for hand-validated bodies.** It drops a leading `body`/`query`/`path`/`header`/`cookie`
  from the field path (FastAPI prefixes them), so a model field really named `body` lost its name
  (`"Field required"` instead of `"body: Field required"`). New keyword `strip_request_part` (default `True`, the
  422 handler is unchanged): callers of `Model.model_validate(...)` pass
  `validation_detail(exc.errors(), strip_request_part=False)`.

## v0.17.0

(v0.15.0 and v0.16.0 are skipped: those tags were withdrawn, see v0.14.2.)

- **One error shape for every project: `{"detail": "<message>"}`.** `create_app` registers three exception
  handlers:
  - `RequestValidationError` (body/query/path validated by FastAPI) → 422 `{"detail": "field: reason"}`, a single
    string instead of FastAPI's list of error objects; malformed JSON → `"invalid JSON body"`.
  - `RateLimitExceeded` → 429 `{"detail": "rate limit exceeded: 20 per 1 minute"}` (slowapi's default was
    `{"error": ...}`).
  - any unhandled exception → 500 `{"detail": "internal server error"}` (was plain text); the traceback is still
    logged by the server.
- **New `validation_detail(errors)`** in `bootstrap`: the `field: reason` string from `exc.errors()`, for projects
  that validate a body by hand with `Model.model_validate(...)`.
- Projects that registered their own handler for `RequestValidationError` (mid-service) drop it. Clients that read
  `error` from a 429 now read `detail`.

## v0.14.3

- **`redberry_webkit.mcp` removed**, with its tests and the `mcp` extra (`mcp`, `limits`). No project imports it any
  more; projects pinned to `@v0.14.2` move to `@v0.14.3` with no code change. A project still installing
  `redberry-webkit[app,mcp]` must drop `mcp` from the extras.

## v0.14.2

- **`MetricsRecord.status` accepts `"timeout"`** (`MetricsStatus = Literal["ok", "error", "timeout"]`): a call that
  hit its deadline is recorded apart from a plain error. Projects that already wrote `"timeout"` with
  `# type: ignore[arg-type]` can drop the ignore. `get_stats()` gains `timeout_requests` (`error_requests` still
  counts only `"error"`). The status badge shows `timeout` as `warn` (unchanged fallback of `status_class`).
- v0.15.0 and v0.16.0 (MCP tool annotations, shared MCP tool plumbing, `call_record`, automatic retention purge)
  were withdrawn: their tags are deleted and their commits are no longer on `main`. Projects pinned to `@v0.15.0`
  move to `@v0.14.2` with no code change.

## v0.14.1

- **`app.css`: content links use `var(--primary)`** (`a { color: var(--primary); }`): with no rule the browser
  default blue/purple was unreadable on the dark theme. Classed anchors (`.nav-link`, project buttons) keep their
  own color. Projects that added the same rule in their `static/app.css` can drop it.

## v0.14.0

- **New `WebApp.add_shutdown(hook)`**: sync or async callables run once when the lifespan ends, after the
  background tasks are cancelled, in reverse registration order (counterpart of `add_startup`, e.g. stop a
  Telegram poller or close a client session). A failing hook is logged (`logger.exception`) and the remaining
  ones still run. Not run when the startup itself failed. Register right after `create_app()`.

## v0.13.0

- **New `FieldType.TEXTAREA`** for the config page: `ConfigField(..., type=FieldType.TEXTAREA)` renders a
  `<textarea rows="6">` (multi-line values, e.g. message templates). `parse_config_form()` normalizes CRLF/CR to LF
  before saving; `.env` round-trip of embedded newlines was already supported by `ConfigManager.update_many()`.
  A TEXTAREA cannot be a password (`ValueError`). `app.css` styles `.wk-form textarea` like the inputs; the config
  golden fixture gained a textarea field.
- **New `WebApp.add_startup(hook)`**: sync or async callables run once in the lifespan, in registration order,
  after `metrics.init_db()` and before the background tasks. An exception aborts the startup (fail-fast for DB
  schema/migrations instead of failing on the first request). Register right after `create_app()`.
- **Config reload logging**: the `.env` reload loop still retries forever on errors (a restart cannot fix an
  unreadable `.env`, and the app keeps serving last-known values), but now logs one `ERROR` after
  `CONFIG_RELOAD_ERROR_AFTER` (5) consecutive failures and an `INFO` when it recovers.
- **ruff `SIM` rule enabled** (`contextlib.suppress` in `auth.py`, merged `async with` in `metrics.py`).

## v0.12.0

- **Security headers from `create_app`**: every response gets `X-Content-Type-Options: nosniff` (no MIME sniffing
  of served content) and `X-Frame-Options: DENY` (no framing of the dashboard/login: clickjacking). Outermost
  middleware, so gate redirects and static assets are covered too. Set with `setdefault`: a project route that
  needs another policy (e.g. `SAMEORIGIN`) sets the header itself and keeps it. Projects that added their own
  `_security_headers` middleware (mid-service) can drop it.

## v0.11.0

- **New `FieldType.SELECT`** for the config page: `ConfigField(..., type=FieldType.SELECT, options=("A", "B"))`
  renders a `<select>` with the current value preselected; a posted value outside `options` is rejected by
  `parse_config_form()` ("Valore non valido per <label>"). A stored value not in `options` (or unset) is shown as
  a first `"<value> (non in elenco)"` / `"(non impostato)"` option posting blank, so saving other settings keeps it
  instead of silently switching to the first option. `ConfigField` raises `ValueError` for a SELECT without
  options, a SELECT password, or `options` on a non-SELECT field. `app.css` styles `.wk-form select` like the inputs;
  the config golden fixture gained a select field.

## v0.10.1

- **Fix: the "Rimuovi il valore attuale" checkbox on `/ui/config` now works.** `create_app`'s config save handler
  never called `parse_config_clears()`/`ConfigManager.clear_keys()` (both existed since v0.6.0), so ticking it on a
  password field did nothing. A ticked box now removes the key from `.env` (back to its default). A new value
  typed in the same field together with the ticked box is rejected (400, nothing saved): the two contradict.

## v0.10.0

- **`nicegui` is no longer a dependency**: it moved to the optional extra `redberry-webkit[nicegui]`. Only projects
  that import `redberry_webkit.ui` (the legacy NiceGUI helpers, today ragbot) need it; Jinja2/HTMX apps
  (`web`, `bootstrap`) install without NiceGUI and its dependency tree. Importing `redberry_webkit.ui` without the
  extra raises the usual `ModuleNotFoundError: nicegui`. No code change.

## v0.9.0

- **`WebApp.add_background(factory)`**: run an extra coroutine (collector, poller, retention purge) for the app's
  lifetime. Started in the lifespan next to the built-in loops, cancelled at shutdown; one that dies unexpectedly
  ends the process like they do (`_crash_on_task_error`). Additive: existing apps are unaffected.

## v0.8.0

- **New `redberry_webkit.mcp`** (optional extras `redberry-webkit[app,mcp]`): the transport side of an in-process MCP
  server, extracted from `imap-rest`. `mount_mcp(web, build_server)` serves the project's `MCPServer` (mcp >= 2) at
  `/mcp` (stateless JSON streamable HTTP, rebuilt on each lifespan start); `McpGuard` applies a global rate limit
  (`MCP_RATE_LIMIT`), a global concurrency cap (`MCP_MAX_CONCURRENT`) and the fail-closed Bearer check on
  `API_TOKENS`, in that order. `MCP_CONFIG_DEFAULTS` / `MCP_CONFIG_FIELDS` plug the two guard settings into
  `AppSpec` (editable from `/ui/config`); `current_client()` and `validation_message()` are helpers for tools.

## v0.7.0

- **New `redberry_webkit.bootstrap`** (optional extra `redberry-webkit[app]`): `AppSpec` + `create_app()` + `run()`.
  Moves into the package the wiring every project used to copy from the template's `main.py`/`router.py`/`pages.py`:
  .env loading, logging with credential redaction, `ConfigManager`, `AuthManager` (cookie `<slug>_session`),
  login/logout routes with the scrypt semaphore + timeout, the `/ui/*` auth gate, `/health`, `/`, the `/ui/config`
  page (REFRESH_INTERVAL / RATE_LIMIT validation plus an optional `validate_config` hook), favicon/logo routes,
  static mounts, slowapi rate limiter, the `verify_api_token` dependency, lifespan background loops that crash the
  process if they die, and the `--host/--port/--dev/--env-file` CLI. `web/` stays framework-free.
  A project now supplies only its name/slug/nav/config fields/defaults and its own routers.
## v0.6.0

- **Golden conformance with webkit-go/-j** (repo `redberry-webkit-ui`): `tests/test_web_golden.py` renders the
  shared fixtures and compares them, after normalization, with the HTML webkit-go produces. `tests/ui/` and
  `web/static/{app.css,app.js}` are copies synced by that repo's `scripts/sync.py`; never edit them here.
- **Inline scripts moved to `web/static/app.js`** (theme toggle, footer live-status relocation, status popover),
  loaded by `layout.html` as `/ui/_assets/app.js`. Hosts that mount `STATIC_DIR` at `/ui/_assets` get it for free;
  a host that serves the assets some other way must serve `app.js` too. The anti-flash boot script stays inline.
- **Aligned with webkit-go** (found by the golden test): the login page title is `Login — <app>`; password
  fields get `autocomplete="new-password"` and a "Rimuovi il valore attuale" checkbox (`<key>__clear`).
- **New `ConfigManager.clear_keys()`** and `web.parse_config_clears()`: the explicit way to remove a key from
  `.env` (a blank form value still never clears). `parse_config_form()` is unchanged.

## v0.5.1

- **Favicon/logo in `web`**, same logic as `redberry-webkit-go`/`-j`: `WebLayout(favicon=bytes, logo=bytes)`
  (replaces the unused `has_favicon`/`has_logo` flags). The layout links the favicon on every page and
  shows the logo left of the app name in the topbar (not on the login page). `WebLayout.asset(name)` returns
  `(bytes, content_type)` for the host app's `/ui/_assets/favicon` and `/logo` routes (auth-exempt, send
  `ASSET_CACHE_CONTROL`). New `detect_image_content_type()` sniffs PNG/JPEG/GIF/ICO/WebP/SVG by magic number
  (SVG included: that is what webkit-go's `http.DetectContentType` got wrong; fixed there too).

## v0.5.0

- **New package `redberry_webkit.web`**: framework-free port of `redberry-webkit-go`'s shared HTML
  layer (Jinja2, no FastAPI/NiceGUI import). `WebLayout` renders the page chrome (`render_page`),
  pre-auth shell (`render_auth`), login (`render_login`) and runtime-config page (`render_config`);
  `NavItem`, `icon()`, `status_badge()`, `ConfigField`/`FieldType`, `parse_config_form()`,
  `login_error_message()`. `STATIC_DIR` holds `app.css` (verbatim copy of webkit-go's): mount it at
  `/ui/_assets` (auth-exempt) in the host app. Autoescape is on: `content` must be `Markup` to emit HTML.
- **Logout is POST** (form in the topbar), same as `ui.py` and `redberry-webkit-j`. `redberry-webkit-go`
  still uses GET `/auth/logout` and has to catch up.
- **No `__clear` checkbox on the config page**: `ConfigManager.update_many()` deliberately never clears a
  key from the UI, so the Go-side "Rimuovi il valore attuale" control has no Python counterpart.
- **Additive**: `ui.py` (NiceGUI) and the `nicegui` dependency are untouched; remove them only once the
  last consumer has migrated to `web`. New dependency: `jinja2>=3.1.0`.

## v0.4.1

- **`request_view.py`**: `REQUEST_TABLE_BASE_COLUMNS` timestamp column label changed
  from `"Quando"` to `"TimeStamp"`.

## v0.4.0

- **New module `ui.py`**: `page()`, `page_setup()`, `header()`, `footer()`,
  `metric_card()`, `logout_action()`, `NavItem`. Extracted after confirming
  `_page_setup`/`_header`/`_footer`/`_logout_action` were duplicated near-verbatim
  across mid_service_py, mailmanager, ragbot, PRO-form, parallax-py, dca_signal — the
  Python-side gap in the same problem `redberry-webkit-go`'s `app.RenderPage`/
  `Options`/`NavItem` already solved. `page()` is the single entry point that replaces
  a project's `base_layout()` contextmanager; the individual functions stay exported
  for projects that need finer control. `NavItem` is a `NamedTuple`, not a dataclass —
  an existing bare-tuple `NAV_ITEMS` list keeps unpacking correctly, no forced
  migration.
- **Deliberate break from the "no FastAPI/NiceGUI import" rule** (see `AGENTS.md`):
  `ui.py` imports NiceGUI directly — the only module that does. Every other module
  stays framework-free. Accepted trade-off: the package now pulls NiceGUI's full
  dependency tree for every consumer, but every current consumer already depends on
  NiceGUI directly anyway.
- Consumers must bump their `requirements.txt` pin to `v0.4.0` before importing
  `redberry_webkit.ui` (new module — `v0.3.0` doesn't have it).
- Test infra: `tests/conftest.py` + `tests/_nicegui_app.py` added to support
  `nicegui.testing.User` (in-process DOM simulation) without pulling in Selenium —
  bypasses `nicegui.testing.plugin`'s unconditional `screen_plugin`/`selenium` import
  by registering `general_fixtures`/`user_plugin` directly. See `AGENTS.md`'s `ui.py`
  note for the full mechanism.

## v0.3.0

- **New module `request_view.py`**: `RequestRow` view-model, `request_rows_from_metrics()`,
  `REQUEST_TABLE_BASE_COLUMNS`, `STATUS_CELL_SLOT` — the request-history table shape
  (timestamp/ip/status/duration/user-agent + the `body-cell-status` Vue badge slot) that
  mid_service_py and mailmanager had each hand-duplicated (identical slot string in both).
  Pure logic, no NiceGUI import — the project still owns `ui.table(...)`/`add_slot(...)`.
  `ip`/`user_agent` come from `MetricsRecord.extra["client_ip"]`/`extra["user_agent"]`
  (no schema migration on already-deployed `data/metrics.db` files) — a record missing
  either key renders as an empty string, same fallback `redberry-webkit-go` uses for its
  own pre-0.3.0 records. Native `ip`/`user_agent` columns are a deliberately deferred
  follow-up, same two-stage path the Go sibling already took.
- **New helper `request_meta()`**: resolves `(ip, user_agent)` from request headers for
  passing into `metrics.record(extra=...)`. Delegates IP resolution to `auth.client_ip()`
  (trusted-proxy aware) instead of letting each project reimplement forwarded-header
  handling at the metrics call site.

## v0.2.4

Findings from a security/bug audit ahead of making this repo public:

- **auth.py**: `verify_api_token()` catches `TypeError` from `compare_digest` on a
  non-ASCII Bearer token instead of letting it surface as a 500.
- **auth.py**: `purge_expired_blocks()` now also drops stale sub-threshold
  `_failed_attempts` entries (previously only IPs already in `_blocked_until` were
  purged, leaking unbounded memory per distinct attacker-controlled IP).
- **auth.py**: `set_password()` rotates the JWT signing secret, invalidating every
  existing session (including a stolen cookie) on password change.
- **auth.py**: `_save()` chmods the temp file before `os.replace()` instead of after,
  closing a window where `auth.json` (holds the JWT secret) was briefly
  world/group-readable per umask.
- **auth.py**: `client_ip()` docstring documents the required proxy contract (must
  overwrite `X-Forwarded-For`, not append) — an appending proxy lets a client spoof
  its way past the per-IP brute-force block.
- **config.py**: `update_many()` rejects a value ending in a backslash instead of
  writing it — confirmed that shape breaks python-dotenv's own parser and silently
  blanks the entire `.env` file on next reload.
- **logging_utils.py**: `redact()` now matches `secret`/`token`/`password` as the tail
  of a snake_case identifier (e.g. `ui_storage_secret`) and matches the plural
  `API_TOKENS`; `CredentialFilter` now also redacts a record's formatted exception
  traceback (`exc_text`), not just its message.
- **timezone_utils.py**: `resolve_timezone()` also catches `ValueError` (raised by
  `ZoneInfo("")` or a path-like value), not just `ZoneInfoNotFoundError`.
- Added `LICENSE` (MIT).

Test suite grown from 76 to 88 cases covering each fix.

## v0.2.3

- **credentials.py**: `_DEFAULT_EXPIRY_KEY_PATH` updated from `("claudeAiOauth",
  "refreshTokenExpiresAt")` to `("claudeAiOauth", "expiresAt")` — the Claude Code CLI
  renamed this field in a newer version; the old default made `read_credentials_status()`
  raise `KeyError` on every check against a current `.credentials.json`, silently falling
  back to `readable=False` (fail-open, so requests were never blocked, but the expiry
  warning/error logging was permanently inert). Confirmed against a real production
  credentials file. Consumers passing a custom `expiry_key_path` are unaffected.

## v0.2.1

- **config.py**: `update_many()` no longer rejects values with embedded newlines/carriage
  returns. The v0.2.0 fix closed an env-injection path (a value containing `\n` planting an
  unrelated `KEY=value` line) by rejecting such values outright — but that also broke a
  legitimate use case surfaced by a consumer project (PRO-form): a multi-line value written
  from a web-UI textarea (e.g. a customizable message template). `quote_mode="always"`
  (already in place since v0.2.0) turns out to be sufficient on its own: python-dotenv's
  `set_key()` quotes the value and backslash-escapes any embedded quote character, which
  closes the injection path regardless of content — a value's embedded newlines stay inside
  the quoted block and round-trip correctly through `dotenv_values()`. Verified empirically
  (see `tests/test_config.py::test_update_many_embedded_newline_cannot_inject_a_new_key`)
  before relaxing the check, not just by reasoning about it. `docker compose`'s own `.env`
  parser (compose-go, a joho/godotenv-compatible implementation) also supports multi-line
  quoted values — a **manually hand-edited** `.env` with an *unquoted* multi-line value still
  breaks `docker compose up` (the two parsers don't share this codepath), but anything written
  through `ConfigManager.update_many()` is always quoted, so this class of consumer never hits
  that failure mode via the UI.

## v0.2.0

Fixes from a security/quality audit (REPORT.md, 23 findings). ~17 fixed below; L5 (in-memory
rate-limit state resets on restart) and I3 (MetricsStore has no built-in access control) were
reviewed and accepted as by-design, not fixed. Four findings were checked against source and
found to be false positives (see bottom) — this list isn't exhaustive line-accounting, just
what changed:

- **auth.py**: scrypt cost raised to OWASP-2023 minimum (N=16384→131072); KDF params now persisted per-hash so old passwords keep verifying under the old N instead of breaking (`maxmem` raised accordingly — OpenSSL's default 32MB is too low for N=131072,r=8). `auth.json` writes are now atomic (temp file + `os.replace`) and chmod'd to owner-only where supported. Fixed a TOCTOU (`exists()`+`read_text()` race) in `_load_or_init`. `verify_api_token` no longer short-circuits on first match (timing side-channel). JWT now sets an explicit `typ` header.
- **config.py**: `update_many()` now rejects invalid keys and values with embedded newlines, and writes via `quote_mode="always"` instead of `"never"` — closes an env-injection path where a value containing `\n` could plant arbitrary new `KEY=value` lines. `get_public()` now masks secret keys unconditionally (an empty secret value used to leak "not configured" in cleartext).
- **logging_utils.py**: redaction regex now matches quoted values (`{"password": "..."}`), not just bare ones — JSON-formatted log lines previously bypassed redaction entirely.
- **credentials.py**: fixed the same TOCTOU pattern as auth.py; `resolve_credentials_path()` normalizes `config_dir` (documented as trusted-input-only, not sandboxed); malformed-file log messages now log the exception type only, not its message, which could echo file content.
- **metrics.py**: `get_stats()`/`get_history()` now share the same lock as `record()`/`purge_old()` (previously reads weren't locked, risking inconsistent reads under concurrent purge); `get_history(redact_sensitive=True)` applies `logging_utils.redact()` to `error_message`/`extra` for callers exposing history to a wider audience than the recorder; `purge_old()` now runs `PRAGMA optimize` so the DB file doesn't grow unbounded across purge cycles.
- **env_resolver.py**: `resolve_env_path()` no longer crashes on a malformed `--env-file` CLI flag (argparse raising `SystemExit` is now caught and treated as "flag not given").

Four report findings were checked against source and found to be false positives (not fixed):
"getMessage() exposes secret before redaction" (the filter contract is correct when attached
to every handler, as this repo's consumers already do), "ReDoS-prone redaction pattern" (a
single negated character class is linear, not exponential), "cache updated before verifying
write succeeded" (the code already updates cache *after* `set_key()`, not before), and
"test_env_resolver.py mutates sys.argv globally" (it uses `monkeypatch.setattr`, which
auto-reverts per test — not a global mutation).

**Known tradeoffs from this release, not yet addressed:**
- The scrypt N bump (16384→131072) makes `verify_password`/`set_password` ~8x slower
  (~150-250ms) and each call transiently allocates ~128MB. Both are synchronous CPU-bound
  calls — a consumer calling them from an async request handler should run them via
  `asyncio.to_thread` (done in `redberry-webapp-template`'s `router.py.jinja`) or accept the
  blocking cost. Concurrent logins each cost ~128MB RAM; on a memory-constrained container
  this is a real capacity/OOM consideration, not just latency.
- Existing passwords hashed under the old N=16384 are verified against the params stored
  at hash time (see `set_password`) and are **not** automatically re-hashed at the new cost
  on next successful login — they stay at N=16384 until the password is reset.

## v0.1.3

- Add one-line docstrings to all public API (classes/functions exported by each module) — this is a published pip package consumed by multiple projects, so docstrings are the API contract surface (`help()`, IDE hover), distinct from the app-level "no comments" convention.
- Uniform `from __future__ import annotations` across all 7 modules (was present in 4/7).

## v0.1.2

- Add `py.typed` marker (PEP 561) — without it, mypy in consumer projects silently treated every `redberry_webkit` export as `Any`, hiding real type errors (found while migrating `cli_agent_bridge`).

## v0.1.1

- Fix `requires-python` (was `>=3.12`, broke install on the actual runtime — every project on this machine, including `cli_agent_bridge`, runs Python 3.11.4). Now `>=3.11`, ruff/mypy target aligned.

## v0.1.0

- Initial extraction from `cli_agent_bridge`: `env_resolver`, `auth` (AuthManager, JWT cookie sessions, scrypt password hashing, per-IP/global rate limiting), `config` (ConfigManager, hot-reloadable `.env`-backed settings), `logging_utils` (secret redaction), `timezone_utils` (safe `ZoneInfo` resolution), `credentials` (generic CLI-tool OAuth expiry watcher).
