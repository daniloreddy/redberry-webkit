# framework/

> Parte di [AGENTS.md](../../AGENTS.md).

- **`framework/`** — FastAPI wiring of the declared-pages model, the only package an app imports: `WebkitApp`,
  `build`/`run`, `AppContext`, `PageRequest`, `ConfigKey`, `ApiInfo`, `ApiError`, `ApiErrorFormat`, `McpInfo`,
  `NotifyInfo`, `CustomComponent`, `ui_violations`.
  It wraps `bootstrap` and `web`, which are **internal**. `source_check` refuses at startup the imports in the app's
  `app/` folder that go around it: a new public name must be re-exported by `framework/__init__.py`, a new module file
  must be added to `_FRAMEWORK_MODULES`. `python -m app set-password` (`password.py`, dispatched by `run`) sets the
  dashboard password; a running app must be restarted. `python -m app generate-token` (`api_token.py`) prints an API
  token. The parser is silent, like `set-password`'s: a bad argument exits 2 without repeating its value.
  `DATA_DIR` (boot setting) replaces `data/` for `auth.json`, `metrics.db` and logs. From `_examples/basic` in
  this repo these commands need `PYTHONPATH` set to the repo root (the library is not installed in the venv).
  Framework keys, reserved (an app that declares one is refused at startup): `LOG_LEVEL`, `UI_RATE_LIMIT`,
  `METRICS_RETENTION_DAYS` always; `API_TOKENS`, `RATE_LIMIT` with an `ApiInfo`; `MCP_AUTH_TOKENS`, `MCP_RATE_LIMIT`,
  `MCP_MAX_CONCURRENT` with an `McpInfo`; the eight `NOTIFY_*` names always (`NOTIFY_TELEGRAM_BOT_TOKEN`,
  `NOTIFY_TELEGRAM_CHAT_ID`, `NOTIFY_SMTP_HOST`, `NOTIFY_SMTP_PORT`, `NOTIFY_SMTP_USER`, `NOTIFY_SMTP_PASSWORD`,
  `NOTIFY_SMTP_FROM`, `NOTIFY_SMTP_TO`), their keys shown on `/ui/config` only with a `NotifyInfo`. Order on the page:
  after `UI_RATE_LIMIT`, then the MCP keys, then the API keys. A blank value in `.env` means the declared default, for
  every framework key. Notifications add `POST /ui/config/notify-test` (same login and origin gates as `/ui` POSTs).
  `AppInfo.token_ttl` (default 7 days, minimum 1 s) declares the session duration: `build` passes it to
  `AppSpec.token_ttl_s`, which reaches the auth manager (JWT and cookie `Max-Age`).
  An `ApiInfo` holds `prefix`, `rate_limit`, `max_body_bytes`, `error_format` (`ApiErrorFormat.DETAIL`, the default
  `{"detail": "..."}`, or `OPENAI`) and `extra_prefixes` (the same routes under more prefixes, each valid on its own,
  none overlapping another): `prefixes` and `prefix_pattern` (`/v1/*, /completion/*`) feed the closed-API banner and
  the config help. Under `OPENAI` the error handlers and the `ApiGuard` answer `{"error": {"message", "type"}}` and a
  malformed request is 400; `ApiError` carries its own `type`. `McpInfo.path` is refused at startup when it collides
  with any declared prefix.
  With an `ApiInfo` and no valid token the closed-API banner on the pages names every declared prefix
  (`API_TOKENS non configurato: API chiuse, ogni chiamata riceve 503 (/v1/*, /completion/*). Imposta almeno un token
  in Impostazioni.`), the same text Go and Java print.
  A failing page handler answers an HTML page in the page's chrome: 500 `Errore interno` (the exception goes to the
  log, never the browser), 413 `Richiesta troppo grande`, 422 `Richiesta non valida` for a malformed form body; any
  other `HTTPException` is re-raised unchanged.
  Extras: `[app]` for the framework, `[app,notify]` for notifications (httpx), `[app,mcp]` for MCP.
