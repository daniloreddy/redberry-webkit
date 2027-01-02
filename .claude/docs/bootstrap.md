# bootstrap.py

> Parte di [AGENTS.md](../../AGENTS.md).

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
  Error shape: every error leaves as `{"detail": "<message>"}` (FastAPI's own `HTTPException` shape) or, under a
  declared API prefix of an `ApiInfo(error_format=ApiErrorFormat.OPENAI)`, as `{"error": {"message", "type"}}` with
  400 on a malformed request (`_openai_policy` reads the `ApiErrorPolicy` from `request.app.state.webkit_api_errors`,
  set by `build()` through `WebApp.set_api_errors()`; an `ApiError` keeps its own `type`). Webkit registers the
  handlers that extend it to the cases FastAPI/slowapi render differently: `RequestValidationError`
  → 422 (400 under OPENAI) with one `field: reason` string (`validation_detail`; on a hand-validated pydantic `ValidationError.errors()` pass `strip_request_part=False`),
  `RateLimitExceeded` → 429, any unhandled exception → 500 `internal server error` (traceback only in the log).
  404 and 405 answer `not found` and `method not allowed` in lower case (`_http_error_handler`), like the Go and
  Java ports; a custom detail is untouched and the default headers (`Allow`) are kept.
  Projects raise `HTTPException` or `ApiError` and never register their own handlers for these: an OpenAI-compatible
  API declares `error_format=ApiErrorFormat.OPENAI` instead.
  Closed APIs: while `API_TOKENS` holds no valid token every protected route answers 503 (`verify_api_token`);
  there is no option to open the API without tokens, and `open_api_banner`/`api_tokens_field` say the API is
  closed. Same-origin check: state-changing requests to `/ui` and `/auth/` with neither `Sec-Fetch-Site:
  same-origin` nor a matching `Origin` are refused 403 by the `_origin_gate` middleware
  (`origin_check.is_same_origin`, same logic as the Java webkit); `X-Forwarded-Host` counts only from
  `trusted_proxies`.
  Boot: `PORT` is read through `_boot_port()` (empty → 8000, outside 1..65535 → one stderr line and exit 2, the
  value never printed) and `run()` range-checks `--port` the same way; `HOST` blank or whitespace falls back to
  `127.0.0.1` and `run()` refuses a blank `--host` the same way; a corrupt `auth.json` (`AuthFileError`) or a broken
  `.env` (`EnvFileError` from `ConfigManager(...)`) prints `cannot start: ...` and exits 1, leaving the file
  untouched. uvicorn runs with `proxy_headers=False`: webkit reads the forwarded headers itself, from
  `TRUSTED_PROXIES` only.
  Body cap: `BodyLimitMiddleware` (`body_limit.py`) raises 413 where the body is read, so the project's own exception
  handlers shape the answer; `AppSpec.max_body_bytes` is an int or a callable; `/mcp` is exempt (own cap). Order on a
  protected route: rate limit > token > handler. `verify_api_token` applies the route's `limiter.limit` itself and
  marks the request as counted (`request.state._rate_limiting_complete`), so the slowapi decorator does not count twice.
  Behaviour that tests patch lives on `WebApp` attributes (`login_max_concurrent`, `login_verify_timeout_s`,
  `login_slot_wait_s`, `auth`, `config`, `layout`), read at request time. A login waits at most
  `login_slot_wait_s` for a check slot (else `?error=limited`); a timed-out check keeps its slot until it really
  ends. A login POST with an empty or missing password answers `?error=invalid` like any wrong one.
  Forms: `read_form` turns Starlette's 400 on a malformed body into 422 `invalid form body` (`/auth/login`,
  `/ui/config`, `PageRequest.form`); `POST /ui/config` saves with one `config.save(updates, clears)` call.
  `REFRESH_INTERVAL` is validated 2..3600 s on save. Tests: `tests/test_bootstrap.py`.
