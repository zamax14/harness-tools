# Retries, timeouts, idempotency, circuit breaking

## 1. Timeouts first

A retry without a timeout is a hang with extra steps. Set timeouts on every outbound call.

### httpx

httpx defaults to a 5 s timeout for connect, read, write and pool. Make it explicit and
create one client per process (connection pooling), not one per request.

```python
import httpx

# BAD: new client per call (no pooling), timeout disabled
def get_rate(ccy: str) -> float:
    return httpx.get(f"https://fx.example.com/{ccy}", timeout=None).json()["rate"]

# GOOD: shared client, explicit timeouts
fx = httpx.Client(
    base_url="https://fx.example.com",
    timeout=httpx.Timeout(10.0, connect=3.0),   # 10 s read/write/pool, 3 s connect
    limits=httpx.Limits(max_connections=50, max_keepalive_connections=10),
)
```

`httpx.Timeout` values are per-operation (each socket read), not a total deadline. For an
overall budget wrap the call:

```python
import asyncio

async def fetch_with_deadline(client: httpx.AsyncClient, url: str) -> httpx.Response:
    async with asyncio.timeout(15):          # total wall-clock budget, 3.11+
        return await client.get(url)
```

FastAPI: create the `AsyncClient` in the lifespan and store it on `app.state`; close it on
shutdown.

### Databases

- SQLAlchemy + psycopg: `connect_args={"connect_timeout": 5}`, `pool_timeout=10`,
  `pool_pre_ping=True`; statement timeout server-side:
  `connect_args={"options": "-c statement_timeout=5000"}`.
- asyncpg: `create_async_engine(url, connect_args={"timeout": 5, "command_timeout": 10})`.

### TypeScript `fetch`

`fetch` has no default timeout. Use `AbortSignal.timeout` and combine with a caller signal
via `AbortSignal.any`:

```ts
export async function getJson(url: string, signal?: AbortSignal): Promise<unknown> {
  const timeout = AbortSignal.timeout(8_000);
  const res = await fetch(url, { signal: signal ? AbortSignal.any([signal, timeout]) : timeout });
  if (!res.ok) throw new Error(`HTTP ${res.status} for ${url}`);
  return res.json();
}
```

A timeout aborts with a `DOMException` named `"TimeoutError"`; a caller abort is
`"AbortError"`. Do not retry on `AbortError` (the user navigated away).

### Choosing values

- Connect timeout: small (1-5 s). A healthy host accepts in milliseconds.
- Read timeout: p99 latency of the dependency x 2-3, not "60 s just in case".
- Your timeout must be shorter than your caller's. If the load balancer gives up at 30 s, a
  handler that waits 60 s on an upstream wastes the work.

## 2. What to retry

Retry when **all** hold: the failure is transient, the operation is idempotent (or carries an
idempotency key), and a retry can plausibly succeed within the caller's deadline.

```python
import httpx

RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}

def is_transient(exc: BaseException) -> bool:
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout,
                        httpx.RemoteProtocolError, httpx.PoolTimeout)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in RETRYABLE_STATUS
    return False
```

Do not retry: 400, 401, 403, 404, 409, 422, validation errors, or bugs (`TypeError`,
`KeyError`). Retrying a deterministic failure only multiplies load and latency.

## 3. Backoff: capped exponential with jitter

Without jitter, every client that failed at the same moment retries at the same moment
(thundering herd). Use full or "decorrelated" jitter, a cap on each wait, a cap on attempts,
and a total time budget.

### stamina (default choice)

Opinionated wrapper over tenacity with safe defaults: exponential backoff with jitter,
`attempts=10`, `timeout=45.0` s total, `wait_initial=0.1`, `wait_max=5.0`. `on=` is required,
so you cannot accidentally retry everything.

```python
import httpx
import stamina

@stamina.retry(on=is_transient, attempts=4, timeout=20.0)
def get_rate(ccy: str) -> float:
    r = fx.get(f"/rates/{ccy}")
    r.raise_for_status()
    return r.json()["rate"]
```

`on=` accepts an exception type, a tuple, or a predicate `(exc) -> bool`. A predicate may
return a `float`/`timedelta` to set a custom backoff, e.g. honoring `Retry-After`:

```python
def backoff_hook(exc: BaseException) -> bool | float:
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (429, 503):
        ra = exc.response.headers.get("Retry-After")
        return float(ra) if ra and ra.isdigit() else True
    return is_transient(exc)
```

Retrying a block instead of a function:

```python
for attempt in stamina.retry_context(on=httpx.TransportError, attempts=3):
    with attempt:
        resp = fx.get("/health")
```

Async functions are supported with the same decorator. In tests, turn off backoff globally:

```python
# conftest.py
import pytest
import stamina

@pytest.fixture(autouse=True, scope="session")
def _no_retry_sleep():
    stamina.set_testing(True, attempts=1)   # no waits, single attempt
    yield
    stamina.set_testing(False)
```

### tenacity (when you need custom policies)

```python
from tenacity import (
    retry, retry_if_exception, stop_after_attempt, stop_after_delay, wait_exponential_jitter,
    before_sleep_log,
)
import logging

log = logging.getLogger(__name__)

@retry(
    retry=retry_if_exception(is_transient),
    wait=wait_exponential_jitter(initial=0.2, max=5.0),
    stop=stop_after_attempt(5) | stop_after_delay(20),
    before_sleep=before_sleep_log(log, logging.WARNING),
    reraise=True,              # raise the last real exception, not tenacity.RetryError
)
def get_rate(ccy: str) -> float: ...
```

Pitfalls:

- Default tenacity `@retry` with no arguments retries forever on any exception. Always
  set `retry=`, `stop=`, `wait=`.
- Without `reraise=True` callers get `RetryError`, breaking `except httpx.HTTPError` blocks.
- `httpx.HTTPTransport(retries=3)` only retries connection failures (connect errors), not
  read timeouts or 5xx. It is fine as a cheap first layer, but then do not add another
  retry layer that also retries connect errors.

### TypeScript

```ts
export async function withRetry<T>(
  fn: (signal: AbortSignal) => Promise<T>,
  { attempts = 4, baseMs = 200, maxMs = 5_000, deadlineMs = 20_000 } = {},
): Promise<T> {
  const deadline = AbortSignal.timeout(deadlineMs);
  for (let i = 1; ; i++) {
    try {
      return await fn(deadline);
    } catch (err) {
      if (i >= attempts || deadline.aborted || !isTransient(err)) throw err;
      const wait = Math.random() * Math.min(maxMs, baseMs * 2 ** i); // full jitter
      await new Promise((r) => setTimeout(r, wait));
    }
  }
}
```

In TanStack Query use its `retry`/`retryDelay` options instead of wrapping `queryFn`.

## 4. Retry in one layer only

```
browser -> BFF -> service -> upstream
   3x       3x      3x       = 27 upstream calls for one click
```

Rule: retry closest to the failing dependency, and only there. Outer layers fail fast and
propagate (503 + `Retry-After`). Document per client which layer owns retries.

## 5. Idempotency keys for non-idempotent writes

POST that creates or charges must not be retried blindly; a timeout does not mean it failed.
Client generates a key once per logical operation and sends it on every attempt; server stores
the first result under that key and replays it.

```python
# client
import uuid

key = str(uuid.uuid4())                         # once per user action, NOT per attempt
@stamina.retry(on=is_transient, attempts=3)
def create_payment(body: dict) -> dict:
    r = client.post("/payments", json=body, headers={"Idempotency-Key": key})
    r.raise_for_status()
    return r.json()
```

```python
# server (sketch): unique constraint does the locking
# CREATE TABLE idempotency (key text PRIMARY KEY, status int, body jsonb, created_at timestamptz);
async def create_payment(req: PaymentIn, key: str = Header(alias="Idempotency-Key")):
    if (hit := await repo.get_idempotent(key)) is not None:
        return JSONResponse(hit.body, status_code=hit.status)   # replay
    result = await payments.create(req)                          # same transaction as insert below
    await repo.save_idempotent(key, 201, result)                 # PK violation => concurrent dup
    return JSONResponse(result, status_code=201)
```

Expire keys after 24 h-7 d. Reject a reused key with a different body (409/422).

## 6. Circuit breaking and load shedding

When a dependency is down, retries make it worse. Options, simplest first:

1. Bounded retries with a total deadline (above) — enough for most apps.
2. A concurrency cap per dependency (`asyncio.Semaphore`, httpx `Limits`) so one slow
   upstream cannot exhaust your workers.
3. A circuit breaker: after N consecutive failures, fail fast for a cool-down window, then
   allow one trial request (half-open).

```python
import time

class CircuitOpen(Exception): ...

class Breaker:
    # ponytail: single-process, in-memory; use the service mesh / gateway breaker when running many replicas
    def __init__(self, threshold: int = 5, cooldown: float = 30.0) -> None:
        self.threshold, self.cooldown = threshold, cooldown
        self.failures, self.opened_at = 0, 0.0

    def call(self, fn, *args, **kwargs):
        if self.failures >= self.threshold and time.monotonic() - self.opened_at < self.cooldown:
            raise CircuitOpen("dependency circuit open")
        try:
            result = fn(*args, **kwargs)
        except Exception:
            self.failures += 1
            if self.failures >= self.threshold:
                self.opened_at = time.monotonic()
            raise
        self.failures = 0
        return result
```

Map `CircuitOpen` to `DependencyUnavailable` -> 503 with `Retry-After: <cooldown>`.

## 7. Observability of retries

- Log each retry at WARNING with attempt number and cause (`before_sleep_log`, or stamina's
  built-in structlog/logging instrumentation, which also emits Prometheus counters when
  `prometheus-client` is installed).
- Count retries and final failures as metrics; a rising retry rate is the early warning
  before the error rate moves.
- Put the attempt number on the span (`http.request.resend_count` in OTel semantic conventions).

## Checklist

- [ ] Every client has an explicit timeout; there is a total deadline for multi-step calls.
- [ ] Retries filter by transient errors and idempotency.
- [ ] Backoff is exponential, jittered, capped; attempts and total time are capped.
- [ ] Exactly one layer retries each dependency.
- [ ] Non-idempotent writes carry an `Idempotency-Key`.
- [ ] Tests disable backoff (`stamina.set_testing`) so they run fast.

Sources:
- https://www.python-httpx.org/advanced/timeouts/
- https://www.python-httpx.org/advanced/transports/
- https://stamina.hynek.me/en/stable/tutorial.html
- https://stamina.hynek.me/en/stable/testing.html
- https://tenacity.readthedocs.io/en/latest/
- https://docs.python.org/3/library/asyncio-task.html#timeouts
- https://developer.mozilla.org/en-US/docs/Web/API/AbortSignal/timeout_static
- https://developer.mozilla.org/en-US/docs/Web/API/AbortSignal/any_static
- https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/
- https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/
- https://opentelemetry.io/docs/specs/semconv/http/http-spans/
