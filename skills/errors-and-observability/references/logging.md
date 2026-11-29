# Structured logging (Python stdlib + structlog; notes for TS)

Runnable starting point: `${CLAUDE_SKILL_DIR}/examples/logging_setup.py` (verified with
structlog 26.1).

## 1. Principles

- A log line is an **event** with fields, not a sentence. `event="order.created"` is
  greppable and aggregatable; `"Created order 42 for bob"` is not.
- One JSON object per line to stdout in production; the platform (Docker, k8s, systemd,
  Cloud Run) ships it. Do not write log files or rotate them from the app.
- Configure once at the process entry point. Libraries never call `basicConfig`, never add
  handlers, never set levels on the root logger.
- Context (request id, user id, tenant, trace id) is bound once per request via contextvars and
  appears on every line automatically.

```python
# BAD
logger.info(f"User {user.id} paid {amount} with card {card_number}")

# GOOD
log.info("payment.captured", user_id=user.id, amount_cents=amount, card_last4=card_number[-4:])
```

Why f-strings are bad here beyond style: they defeat aggregation (every message is unique),
format even when the level is disabled, and invite pasting secrets.

## 2. Event naming and fields

- `event`: `noun.verb_past` in snake case: `order.created`, `payment.failed`, `cache.miss`.
- Units in field names: `duration_ms`, `size_bytes`, `amount_cents`.
- Stable keys across services: `request_id`, `trace_id`, `span_id`, `user_id`, `tenant_id`,
  `http.method`, `http.status_code` (or OTel names if you export logs via OTel).
- IDs, not objects: `user_id=7`, not `user=<User ...>` (repr may contain PII and is unstable).

## 3. Levels

| Level | Use for | Not for |
|---|---|---|
| DEBUG | Internal detail for developers | Anything you need in prod to debug an incident |
| INFO | Business events and lifecycle (startup, shutdown, job done) | Per-row loops (one line per batch instead) |
| WARNING | Handled degradation: retry, fallback, slow call, deprecated input | Expected 4xx from clients |
| ERROR | An operation failed and was not recovered | Validation failures caused by the caller |
| CRITICAL | Process cannot continue | |

Client errors (4xx) are INFO at most; your service worked correctly. Alert on ERROR rate,
so ERROR must mean "someone may need to act".

## 4. Exceptions: log once, with traceback, at the handling point

```python
# BAD: logged at every layer, then raised -> 3 copies, two without context
def repo_get(id):
    try:
        return db.get(id)
    except Exception as e:
        log.error(f"db error {e}")
        raise

# GOOD: lower layers wrap and raise; the boundary logs once
try:
    process(msg)
except AppError:
    log.warning("message.rejected", exc_info=True, message_id=msg.id)
except Exception:
    log.exception("message.failed", message_id=msg.id)   # ERROR + traceback
    raise
```

`log.exception` = `log.error(..., exc_info=True)`; call it only inside `except`.

## 5. stdlib-only configuration

If structlog is not an option, use `dictConfig` and a JSON formatter. Python 3.12 has no
built-in JSON formatter; a 15-line one is fine:

```python
import json, logging, logging.config

class JsonFormatter(logging.Formatter):
    RESERVED = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {"message", "asctime"}

    def format(self, record: logging.LogRecord) -> str:
        out = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "event": record.getMessage(),
            **{k: v for k, v in vars(record).items() if k not in self.RESERVED},
        }
        if record.exc_info:
            out["exception"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)

logging.config.dictConfig({
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"json": {"()": JsonFormatter}},
    "handlers": {"stdout": {"class": "logging.StreamHandler", "formatter": "json"}},
    "root": {"handlers": ["stdout"], "level": "INFO"},
})
logging.getLogger(__name__).info("order.created", extra={"order_id": 42})
```

Always use `%`-style lazy args with stdlib (`log.info("loaded %d rows", n)`); ruff rule
`G004` flags f-strings in logging calls.

`disable_existing_loggers: False` matters: the default `True` silences every logger created
at import time (i.e. most of your libraries).

## 6. structlog configuration (default choice)

The example file routes **both** structlog events and stdlib records (uvicorn, SQLAlchemy,
httpx, your libraries) through one `ProcessorFormatter`, so everything is JSON with the same
context. Key parts:

```python
shared = [
    structlog.contextvars.merge_contextvars,   # MUST be first so bound context is on every line
    structlog.stdlib.add_logger_name,
    structlog.stdlib.add_log_level,
    structlog.stdlib.ExtraAdder(),
    structlog.processors.TimeStamper(fmt="iso", utc=True),
    redact,
]
structlog.configure(
    processors=[structlog.stdlib.filter_by_level, *shared,
                structlog.processors.StackInfoRenderer(),
                structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
    logger_factory=structlog.stdlib.LoggerFactory(),
    wrapper_class=structlog.stdlib.BoundLogger,
    cache_logger_on_first_use=True,
)
```

Pure-structlog alternative (no stdlib integration, fastest) when nothing else logs through
stdlib: `wrapper_class=structlog.make_filtering_bound_logger(logging.INFO)` with
`structlog.processors.JSONRenderer()` as the last processor and the default
`PrintLoggerFactory`.

Dev vs prod: `ConsoleRenderer()` when `sys.stderr.isatty()`, else `JSONRenderer()` +
`dict_tracebacks`. Do not ship colored console output into a log aggregator.

## 7. Request context and correlation ids

Bind per request in middleware; clear first so contexts never leak across requests (the
event loop reuses tasks, threads are pooled).

```python
import uuid
import time
import structlog
from starlette.types import ASGIApp, Receive, Scope, Send

access = structlog.get_logger("access")

class RequestContextMiddleware:
    """Pure ASGI middleware (BaseHTTPMiddleware breaks contextvars propagation in some cases)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        headers = dict(scope["headers"])
        incoming = headers.get(b"x-request-id", b"").decode()
        # accept the caller's id only if it looks sane (avoid log injection / huge values)
        request_id = incoming if incoming.isascii() and 0 < len(incoming) <= 64 else uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id

        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        start = time.perf_counter()
        status = 500

        async def send_wrapper(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", []).append((b"x-request-id", request_id.encode()))
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            access.info(
                "http.request",
                method=scope["method"],
                path=scope["path"],              # path, not full URL: query strings carry tokens
                status=status,
                duration_ms=round((time.perf_counter() - start) * 1000, 1),
            )

app.add_middleware(RequestContextMiddleware)
```

Then anywhere downstream:

```python
structlog.contextvars.bind_contextvars(user_id=user.id)   # after auth
log.info("order.created", order_id=order.id)               # has request_id and user_id
```

With OpenTelemetry on, add trace ids to every log line (see `opentelemetry.md`) and prefer the
W3C `traceparent` header over a custom request id for cross-service correlation; keep
`request_id` as the short id you show users in error responses.

Background work: `asyncio.create_task` copies the current context, so bound vars follow.
Thread pools do not unless you use `contextvars.copy_context().run` (or
`asyncio.to_thread`, which copies it).

## 8. Never log secrets or PII

- Redact by key in a processor (example: `redact`), so the safety does not depend on every
  call site. Covers `password`, `token`, `authorization`, `cookie`, `api_key`, etc.
- Never log full request/response bodies or headers by default. If you must for debugging,
  allowlist fields.
- Never log query strings raw (`?token=...`, `?code=...` in OAuth callbacks). Log `path`.
- Log identifiers, not personal data: `user_id`, not email/name/phone/address. If an email is
  needed for support, hash it or keep the last characters only.
- Exceptions can contain secrets (`ValueError(f"bad key {key}")`, DB URLs with passwords in
  connection errors). Do not interpolate secrets into exception messages; use
  `pydantic.SecretStr` for config secrets so `repr` prints `**********`.
- Sanitize newlines/control chars in user-supplied values if you ever log in plain text (log
  injection, OWASP A09). JSON rendering escapes them for you.

## 9. uvicorn and FastAPI

- Run uvicorn with `--log-config` pointing to your dictConfig or, simpler, call
  `configure_logging()` at import of the app module and pass `log_config=None` to
  `uvicorn.run` so uvicorn does not install its own handlers.
- Disable `uvicorn.access` (or drop it with `--no-access-log`) and emit your own access event
  from the middleware: it has `request_id`, duration and consistent JSON.
- `uvicorn.error` is just uvicorn's general logger (startup, shutdown), not only errors.

```python
# main.py
from contextlib import asynccontextmanager
from fastapi import FastAPI
from app.logging_setup import configure_logging

configure_logging()

@asynccontextmanager
async def lifespan(app: FastAPI):
    structlog.get_logger().info("app.startup")
    yield
    structlog.get_logger().info("app.shutdown")

app = FastAPI(lifespan=lifespan)
```

```python
# run.py: log_config=None stops uvicorn from replacing your dictConfig
import uvicorn

uvicorn.run("app.main:app", host="0.0.0.0", port=8000, log_config=None, access_log=False)
```

With the `uvicorn` CLI instead, pass `--no-access-log`; the `configure_logging()` call at import
of `app.main` runs after uvicorn's own setup, so your handlers win.

## 10. Testing logs

```python
from structlog.testing import capture_logs

def test_emits_event():
    with capture_logs() as logs:
        create_order(...)
    assert {"event": "order.created", "log_level": "info"}.items() <= logs[0].items()
```

For stdlib logs use pytest's `caplog` (`caplog.records`, `caplog.set_level`). Note
`capture_logs` bypasses your processors; test the `redact` processor directly as a function.

## 11. TypeScript / Node

- Use `pino` (JSON by default, fast). `pino-pretty` only in dev.
- Redaction is built in: `pino({ redact: ["req.headers.authorization", "*.password"] })`.
- Child loggers bind context: `const log = logger.child({ requestId })`; propagate with
  `AsyncLocalStorage` for request scope.
- Browser: do not ship `console.log` debugging; report errors to your error tracker, never
  log tokens to the console.

## Checklist

- [ ] JSON logs to stdout in prod; console only in a TTY.
- [ ] Configured once; `disable_existing_loggers` is `False`.
- [ ] Every request line has `request_id`; context cleared at request start.
- [ ] Redaction processor active; no bodies, query strings, or headers logged by default.
- [ ] Exceptions logged once, with traceback, where handled.
- [ ] Noisy libraries (`httpx`, `sqlalchemy.engine`) at WARNING unless debugging.

Sources:
- https://www.structlog.org/en/stable/standard-library.html
- https://www.structlog.org/en/stable/contextvars.html
- https://www.structlog.org/en/stable/logging-best-practices.html
- https://www.structlog.org/en/stable/testing.html
- https://docs.python.org/3/library/logging.config.html#dictionary-schema-details
- https://docs.python.org/3/howto/logging.html#optimization
- https://docs.astral.sh/ruff/rules/logging-f-string/
- https://www.uvicorn.org/settings/#logging
- https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html
- https://getpino.io/#/docs/redaction
