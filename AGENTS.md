# redberry-webkit — agent instructions

Shared, project-agnostic pip package. Every module takes paths/names/TTLs/fields
as parameters: the package provides the mechanism, never the project-specific
values.

## Why it exists

Born to avoid drift between projects that each reimplement the same logic
(auth, config, log redaction, etc.) their own way — duplicated scrypt
parameters with different values, different file locations. Goal: same code
= same behavior, imported once instead of regenerated project by project.
Before reimplementing one of these functions in a consumer project, check
whether this package already covers it.

## Per-module operational notes

- **`auth.py`** — `verify_password()`/`set_password()` are synchronous,
  CPU/memory-bound (scrypt N=131072 → ~150-250ms, ~128MB per call): in an
  async FastAPI handler they must **always** be invoked via
  `asyncio.to_thread(...)`, never inline (would block the event loop) — and
  the caller should wrap that call in a semaphore + timeout, so a burst of
  unauthenticated requests can't push N unbounded parallel scrypt calls
  (~128MB each) onto the event loop. KDF params (N/r/p) are persisted
  per-hash in `auth.json`: a hash with no stored params (pre-0.2.0
  installs) is verified against the old defaults (`_LEGACY_SCRYPT_N =
  16384`), not against the current constant — no automatic re-hash on
  login, only on the next `set_password()`. `set_password()` also rotates
  the JWT secret (`auth.json["secret"]`), invalidating every existing
  session. `_save()` chmods the temp file **before** `os.replace()` (not
  after), so there's no window where the file sits at umask-default
  permissions, readable by others. `client_ip()` only trusts
  `X-Forwarded-For`/`CF-Connecting-IP` if the request arrives from an IP in
  `trusted_proxies`, and takes the **leftmost** entry as the client IP —
  this requires the proxy to *overwrite* the header, not append to it
  (nginx appends by default: a client can inject a fake
  `X-Forwarded-For` that stays leftmost and bypasses the per-IP rate
  limit). `verify_api_token()` wraps the comparison in `try/except
  TypeError` — `hmac.compare_digest` raises `TypeError` on a non-ASCII
  Bearer token, otherwise propagated as an unhandled 500.
  `purge_expired_blocks()` also cleans up stale sub-threshold
  `_failed_attempts` entries, not just blocked IPs — otherwise unbounded
  growth for IPs that make a few attempts under the block threshold
  without ever crossing it.

- **`config.py`** — `update_many()`: a key that doesn't match `_KEY_RE` →
  rejected; an empty/whitespace value → silently skipped (a UI save with a
  blank field must never wipe an existing key — clearing one is the explicit
  `clear_keys()`, driven by the password field's "Rimuovi il valore attuale"
  checkbox; new value + ticked box = 422, nothing saved); a value ending in a single backslash → rejected
  (confirmed: `set_key(..., quote_mode="always")` still writes the line,
  but python-dotenv's own *reader* can't parse it back and
  `dotenv_values()` silently returns an empty dict for **the whole file**,
  not just that key). Embedded newline/carriage-return values **are
  allowed** as of v0.2.1 — `quote_mode="always"` alone closes the injection
  path (see CHANGELOG v0.2.1); rejecting them on top of that broke a
  legitimate use case (a multi-line textarea from a web UI) for no extra
  security gain. Don't reintroduce that rejection without re-reading that
  changelog entry.

- **`logging_utils.py`** — `_kv_pattern(key)` also matches snake_case
  suffixes and plurals (`(?:\b|_){key}s?`), not just an exact word
  boundary. `CredentialFilter` also scrubs `record.exc_text` (formatting it
  from `record.exc_info` if not yet populated) — a traceback with a secret
  interpolated into an exception message still gets redacted.

- **`timezone_utils.py`** — `resolve_timezone()` catches both
  `ZoneInfoNotFoundError` and `ValueError`: an empty string or a path-like
  value passed to `ZoneInfo(...)` raises `ValueError`, not
  `ZoneInfoNotFoundError` — a single `except` isn't enough, both are needed
  so a malformed `TZ` doesn't crash the app.

- **`credentials.py`** — `_DEFAULT_EXPIRY_KEY_PATH` points at the
  `expiresAt` field (renamed by the Claude Code CLI from
  `refreshTokenExpiresAt`, fixed in v0.2.3). `watch_loop()` degrades softly
  on a read error (`readable=False`, never a crash) — a consumer with a
  differently-shaped credentials file passes its own `expiry_key_path`.

- **`metrics.py`** — `MetricsStore` has no access control of its own (I3,
  reviewed and accepted by-design in the v0.2.0 audit): whoever mounts the
  endpoint exposing the history decides the auth, not the module.

- **`request_view.py`** — pure view-model over `MetricsRecord`, no
  FastAPI import. `ip`/`user_agent` live in `MetricsRecord.extra["client_ip"]`/
  `extra["user_agent"]`, not native columns — deliberate, avoids a
  migration on `data/metrics.db` files already deployed across projects.
  `request_meta()` delegates IP resolution to `auth.client_ip()`; don't
  reimplement trusted-proxy/forwarded-header handling at a project's
  `metrics.record()` call site.

- **`components/`** — the catalogue (`ui`), no FastAPI import. Components and `Cell` are sealed (built only by the
  library), every text is escaped with `markupsafe`, a wrong value is `ValueError`, a wrong type `TypeError`.
  Documented in `redberry_webkit/COMPONENTS.md` (`tests/test_components_docs.py` requires every name of `ui.__all__`
  there); `classes.py` lists the classes a page may carry. `redberry-webkit-j` is the **reference**: a new component is
  added there first, then its goldens are copied here (`tests/ui/golden/components/`, compared as parsed HTML). Check
  the alignment by hand with `python tools/check_catalogue.py [path of redberry-webkit-j]` (default
  `../redberry-webkit-j`; exit 1 on differences, 2 if a folder is missing; not in CI).

- **`framework/`** — FastAPI wiring of the declared-pages model, the only package an app imports: `WebkitApp`,
  `build`/`run`, `AppContext`, `PageRequest`, `ConfigKey`, `ApiInfo`, `McpInfo`, `NotifyInfo`, `CustomComponent`, `ui_violations`.
  It wraps `bootstrap` and `web`, which are **internal**. `source_check` refuses at startup the imports in the app's
  `app/` folder that go around it: a new public name must be re-exported by `framework/__init__.py`, a new module file
  must be added to `_FRAMEWORK_MODULES`. `python -m app set-password` (`password.py`, dispatched by `run`) sets the
  dashboard password; a running app must be restarted. `python -m app generate-token` (`api_token.py`) prints an API
  token. `DATA_DIR` (boot setting) replaces `data/` for `auth.json`, `metrics.db` and logs. From `_examples/basic` in
  this repo these commands need `PYTHONPATH` set to the repo root (the library is not installed in the venv).
  Framework keys, reserved (an app that declares one is refused at startup): `LOG_LEVEL`, `UI_RATE_LIMIT`,
  `METRICS_RETENTION_DAYS` always; `API_TOKENS`, `RATE_LIMIT` with an `ApiInfo`; `MCP_AUTH_TOKENS`, `MCP_RATE_LIMIT`,
  `MCP_MAX_CONCURRENT` with an `McpInfo`; the eight `NOTIFY_*` names always (`NOTIFY_TELEGRAM_BOT_TOKEN`,
  `NOTIFY_TELEGRAM_CHAT_ID`, `NOTIFY_SMTP_HOST`, `NOTIFY_SMTP_PORT`, `NOTIFY_SMTP_USER`, `NOTIFY_SMTP_PASSWORD`,
  `NOTIFY_SMTP_FROM`, `NOTIFY_SMTP_TO`), their keys shown on `/ui/config` only with a `NotifyInfo`. Order on the page:
  after `UI_RATE_LIMIT`, then the MCP keys, then the API keys. A blank value in `.env` means the declared default, for
  every framework key. Notifications add `POST /ui/config/notify-test` (same login and origin gates as `/ui` POSTs).
  Extras: `[app]` for the framework, `[app,notify]` for notifications (httpx), `[app,mcp]` for MCP.

## Known risks, accepted by design

From the v0.2.0 audit (see CHANGELOG): **L5** — rate-limit state
(`_failed_attempts`/`_blocked_until`) is in-process, reset on every
restart — acceptable only if the consumer runs a single worker/process
(state not shared across replicas). **I3** — see `metrics.py` above. Don't
"fix" these without discussing first: they're design choices, not
forgotten tech debt.

## Versioning — workflow

Every fix/feature → bump `pyproject.toml` `version` → commit → semver Git
tag (`vX.Y.Z`) on that same commit → update `CHANGELOG.md`. Consumer apps
do **not** get the update automatically: bump the pin manually in
`requirements.txt` (`redberry-webkit @ git+...@vX.Y.Z`) for each one. A fix
here isn't "live" for any consumer until that bump has happened — don't
assume a recent fix is already in production somewhere without checking
that consumer project's pin.

## Testing & conventions

`pyproject.toml`: ruff `select = ["E", "F", "I", "UP", "B", "SIM"]`, mypy
`strict = true`, pytest `asyncio_mode = "auto"` (no scattered
`@pytest.mark.asyncio`). `scripts/checks.bat`/`checks.sh` do the venv detection +
ruff + mypy + pytest in sequence — use them before every commit, not the
individual commands by hand, so no step gets forgotten.

Every public module: a corresponding `test_<module>.py` in `tests/`. A
behavior fix (not just a feature) needs a test that fails *before* the fix
and passes *after* — see the style of the tests in `test_config.py` for
`update_many()` (one per rejection/acceptance case).

- **`web/`** — framework-free Jinja2 port of `redberry-webkit-go/app` (layout, login/config
  forms, `app.css`, status badge). Returns `str`, never touches FastAPI/Starlette: the host app owns the
  routes (`/login`, `/auth/login|logout`, `/ui/config`, `/health`) and mounts `web.STATIC_DIR` at
  `/ui/_assets`. Internal since 0.22.0: apps never import it. Autoescape is on (`StrictUndefined`): HTML goes in as `Markup`, plain `str` is
  escaped. This package is now the single source of the UI: `web/static/{app.css,app.js}` and the golden files are edited here.
  Logout is POST.
  `tests/ui/` (fixtures + golden HTML) and `tests/test_web_golden.py` freeze the rendered chrome: when a change to
  the templates or `app.css` is intended, update the golden files in the same commit. (The former `redberry-webkit-ui`
  repo, which synced these files to the Go/Java webkits, is retired: the three webkits follow the same rules, each
  with its own files.)
  HTMX and ECharts are vendored in `web/static` (`htmx.min.js`, `echarts.min.js`, see `THIRD-PARTY.md`, never
  edited): the layout loads HTMX itself (`/ui/_assets/htmx.min.js`); `app.js` loads ECharts only on a page that has a
  chart.
  Favicon/logo: `WebLayout(favicon=bytes, logo=bytes)` + `asset(name)` (host serves `/ui/_assets/favicon|logo`,
  `ASSET_CACHE_CONTROL`); `detect_image_content_type` = same magic-number set as webkit-go/-j (SVG included).

- **`bootstrap.py`** — internal engine under `framework/` (extra `[app]`: fastapi, uvicorn, python-multipart,
  slowapi): login routes, auth gate, `/ui/config`, lifespan loops, security headers (`_security_headers`: nosniff +
  `X-Frame-Options: DENY`, `setdefault` so a route can override) and CLI. Apps never call `create_app(AppSpec(...))`
  and never copy any of this into their repo.
  Lifecycle hooks: `add_startup` (fail-fast init, before the background tasks), `add_background` (loops for the
  app's lifetime), `add_shutdown` (orderly close, reverse order, after the background tasks are cancelled, errors
  logged and skipped).
  Metrics retention: the lifespan purges `metrics.db` at startup and every 6 hours (`METRICS_PURGE_INTERVAL_S`),
  keeping `METRICS_RETENTION_DAYS` days (config, default 30, minimum 1); a failed purge is logged and retried.
  Projects never call `purge_old` themselves.
  Error shape: every error leaves as `{"detail": "<message>"}` (FastAPI's own `HTTPException` shape). Webkit
  registers the handlers that extend it to the cases FastAPI/slowapi render differently: `RequestValidationError`
  → 422 with one `field: reason` string (`validation_detail`; on a hand-validated pydantic `ValidationError.errors()` pass `strip_request_part=False`),
  `RateLimitExceeded` → 429, any unhandled exception → 500 `internal server error` (traceback only in the log).
  Projects raise `HTTPException` and never register their own handlers for these (an OpenAI-compatible API such as
  cli-agent-bridge, whose clients require `{"error": {...}}`, is the documented exception).
  Closed APIs: while `API_TOKENS` holds no valid token every protected route answers 503 (`verify_api_token`);
  there is no option to open the API without tokens, and `open_api_banner`/`api_tokens_field` say the API is
  closed. Same-origin check: state-changing requests to `/ui` and `/auth/` with neither `Sec-Fetch-Site:
  same-origin` nor a matching `Origin` are refused 403 by the `_origin_gate` middleware
  (`origin_check.is_same_origin`, same logic as the Java webkit); `X-Forwarded-Host` counts only from
  `trusted_proxies`.
  Body cap: `BodyLimitMiddleware` (`body_limit.py`) raises 413 where the body is read, so the project's own exception
  handlers shape the answer; `AppSpec.max_body_bytes` is an int or a callable; `/mcp` is exempt (own cap). Order on a
  protected route: rate limit > token > handler. `verify_api_token` applies the route's `limiter.limit` itself and
  marks the request as counted (`request.state._rate_limiting_complete`), so the slowapi decorator does not count twice.
  Behaviour that tests patch lives on `WebApp` attributes (`login_max_concurrent`, `login_verify_timeout_s`,
  `login_slot_wait_s`, `auth`, `config`, `layout`), read at request time. A login waits at most
  `login_slot_wait_s` for a check slot (else `?error=limited`); a timed-out check keeps its slot until it really
  ends. Tests: `tests/test_bootstrap.py`.

- **`mcp.py`** — in-process MCP server for a webkit app (extras `[app,mcp]`: mcp >= 2, limits). The project builds its
  own `MCPServer` (tools) and calls `mount_mcp(web, build_server)`; the module owns the transport side that is
  identical for every service: stateless-JSON streamable HTTP at `/mcp` and `McpGuard` (global rate limit
  `MCP_RATE_LIMIT` -> global concurrency cap `MCP_MAX_CONCURRENT` -> Bearer from `MCP_AUTH_TOKENS`, its own key,
  never `API_TOKENS`, 503 when unset, constant-time compare). An unparseable `MCP_RATE_LIMIT` falls back to the
  default (one warning per distinct bad value); over-cap requests wait up to 2 s (`CONCURRENCY_WAIT_S`) then 503.
  The framework wires it from `McpInfo` and adds `MCP_CONFIG_DEFAULTS`/`MCP_CONFIG_FIELDS` to the config keys.
  `build_server` is called on **every lifespan start** (the SDK session manager runs once per instance); the
  endpoint object carries `__name__` because slowapi's middleware reads it; SDK DNS-rebinding protection is
  disabled on purpose (tunnel forwards the public Host to 127.0.0.1; the Bearer gate covers the risk).
  `current_client()` gives tools the caller's IP/User-Agent (ContextVar set by the guard). Guideline:
  `~/.claude/guidelines/py-mcp.md`. Tests: `tests/test_mcp.py`.
  Refused at start: a declared path under a reserved prefix or colliding with the API prefix, and a server without tools.
  Every guarded request writes one metrics row, `kind` `mcp` (refusals included), without the Authorization header.

- **`notify.py`** — Telegram and email notifications (extra `notify`: httpx). `Dispatcher` reads the config on every
  call; a channel is used only when complete. `send_each` sends to every channel in parallel within 20 s and returns
  `(name, error|None)` per channel; `notify` succeeds when one channel delivered. Telegram posts a form to
  `<base>/bot<token>/sendMessage`, follows no redirect, cuts the error body at 512 characters. Email is plain UTF-8:
  port 465 is implicit TLS, otherwise STARTTLS when offered, the certificate is always checked; a user name is sent
  only over TLS. CR/LF in subject and addresses become spaces. Errors never carry a URL or a secret. Tests:
  `tests/test_notify.py`, `tests/test_framework_notify.py`.
- **`notify_errors.py`** — `NotifyError` and `NoChannelsError` (no optional import). The framework re-exports both, so an
  app catches the failures of `ctx.notifier.notify()` from `redberry_webkit.framework`; `notify.py` re-exports them too.
