---
description: Error handling design (exceptions vs results, domain error hierarchies, RFC 9457 problem details), retries and timeouts, structured JSON logging (logging/structlog), OpenTelemetry traces and metrics, health checks. Use when adding error handling, try/except, API error responses, retries, logging, tracing, metrics or health endpoints.
---

# Errors and observability

## Core rules: errors

- Never swallow an exception. `except Exception: pass` and bare `except:` are bugs; if you catch, you handle (recover, retry, translate) or re-raise. Because silent failure turns a crash into corrupted data.
- Catch the narrowest type you can name. Catching `Exception` is allowed only at a top-level boundary (request handler, worker loop, CLI `main`) that logs and converts it.
- Wrap with context: `raise OrderNotFound(order_id) from exc` (Python), `new Error("load order", { cause: err })` (TS). Never `raise X` inside `except` without `from` — the chain is your stack of evidence.
- Define one domain error base per app (`AppError`) with a small hierarchy keyed by what the *caller* does differently (not-found, conflict, validation, unavailable). Do not create one class per call site.
- Domain code raises domain errors; it never imports HTTP. Boundaries translate: one FastAPI exception handler maps `AppError` subclasses to RFC 9457 `application/problem+json`.
- Expected outcomes the caller must branch on (parse failure, "not found" in a lookup) may be return values (`T | None`, discriminated union). Unexpected faults are exceptions. Do not mix both styles for the same function.
- Never leak internals in responses: no stack traces, SQL, file paths, or upstream error bodies. Log them with a correlation id; return the id.
- Validate at the edge (pydantic / zod) and trust the types inside. Do not re-validate the same data in every layer.

## Core rules: retries and timeouts

- Every network call has an explicit timeout. httpx defaults to 5 s, `fetch` has none — set `AbortSignal.timeout(ms)`.
- Retry only transient failures (connect errors, timeouts, 429, 502/503/504) and only idempotent operations, or non-idempotent ones carrying an idempotency key.
- Retry with capped exponential backoff plus jitter and a total deadline. Never a fixed-sleep `while True` loop.
- Retry in exactly one layer. Retries stacked in client + SDK + caller multiply (3 x 3 x 3 = 27 attempts).

## Core rules: logging, metrics, tracing

- Log structured events, not prose: `log.info("order.created", order_id=..., total_cents=...)`. JSON in production, pretty console in dev.
- Configure logging once, at the entry point. Libraries only call `logging.getLogger(__name__)` and never add handlers.
- Never log secrets, tokens, passwords, full card numbers, or raw request bodies. Redact by key in a processor, not by remembering at each call site.
- Every log line in a request carries `request_id` (and `trace_id`/`span_id` when OTel is on) via contextvars, not by threading arguments.
- `log.exception(...)` only where the error is handled for the last time. Logging and re-raising at every layer produces N copies of one failure.
- Use OpenTelemetry for traces and metrics; start with zero-code instrumentation and add manual spans only around meaningful business operations.
- Metrics answer "how many / how slow" (RED: rate, errors, duration). Keep label cardinality bounded: never user ids, raw URLs, or emails as labels.
- Health: liveness checks the process only; readiness checks dependencies with short timeouts. Never make liveness depend on the database.

## Decision tables

| Situation | Use |
|---|---|
| Caller must handle the case on the happy path (lookup miss, parse fail) | Return value: `T \| None`, `Result` union |
| Invariant broken, I/O failure, programmer error | Raise / throw |
| Several independent failures to report together (TaskGroup, batch validation) | `ExceptionGroup` + `except*` |
| Error crosses a process boundary (HTTP API) | RFC 9457 problem details |
| Error crosses a module boundary | Domain exception, chained with `from` |

| Failure | Retry? |
|---|---|
| `httpx.ConnectError`, `ConnectTimeout`, `ReadTimeout` on GET/PUT/DELETE | Yes |
| 429 / 503 with `Retry-After` | Yes, honor the header |
| 500 on POST without idempotency key | No |
| 400 / 401 / 403 / 404 / 409 / 422 | No — fix the request |

| Need | Default choice |
|---|---|
| Python retry library | `stamina` (opinionated tenacity wrapper); `tenacity` when you need custom stop/wait logic |
| Python structured logs | `structlog` rendering JSON, stdlib logging routed through it |
| Plain-stdlib constraint | `logging.config.dictConfig` + a JSON formatter |
| Tracing / metrics | OpenTelemetry SDK + OTLP exporter to a Collector |
| Next.js tracing | `instrumentation.ts` + `@vercel/otel` |

## Level guide

| Level | Meaning | Example |
|---|---|---|
| DEBUG | Developer detail, off in prod | parsed payload shape |
| INFO | Business event happened | `order.created` |
| WARNING | Degraded but handled | retry 2/5, fallback cache used |
| ERROR | Operation failed, needs attention | payment failed after retries |
| CRITICAL | Process cannot continue | config invalid at startup |

## References

- `${CLAUDE_SKILL_DIR}/references/error-design-python.md` — read when designing exception hierarchies, chaining, `add_note`, `ExceptionGroup`, or choosing exceptions vs return values in Python.
- `${CLAUDE_SKILL_DIR}/references/error-design-typescript.md` — read for TS errors: `cause`, Result unions, zod at edges, React error boundaries, TanStack Query error handling.
- `${CLAUDE_SKILL_DIR}/references/http-problem-details.md` — read when shaping API error responses: RFC 9457 in FastAPI handlers and parsing them in a TS client.
- `${CLAUDE_SKILL_DIR}/references/retries-timeouts.md` — read before adding any retry, timeout, backoff, idempotency key or circuit breaker.
- `${CLAUDE_SKILL_DIR}/references/logging.md` — read when configuring logging, structlog, request ids, redaction, or uvicorn log integration.
- `${CLAUDE_SKILL_DIR}/references/opentelemetry.md` — read when adding traces, metrics, trace-log correlation, or instrumenting FastAPI / Node / Next.js.
- `${CLAUDE_SKILL_DIR}/references/health-checks.md` — read when adding liveness/readiness/startup endpoints or container health probes.
- `${CLAUDE_SKILL_DIR}/examples/logging_setup.py` — copy as the starting logging config for a Python service (`python logging_setup.py` self-checks).

## Related skills

- `testing` — asserting on raised errors, `caplog`, testing retries with `stamina.set_testing`.
- `secure-coding` — what must never appear in logs or error responses; security logging and alerting (OWASP A09:2025, A10:2025).
