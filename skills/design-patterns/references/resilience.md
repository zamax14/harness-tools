# Resilience and distributed-consistency patterns

Patterns for calls that cross a network: retry with backoff, circuit breaker, transactional outbox
and saga. They work together: a timeout bounds each attempt, retry handles transient faults, the
breaker stops retries from hammering a dead dependency, the outbox makes "write and publish"
atomic, and a saga coordinates multi-step workflows without distributed transactions.

Order of defense for an outbound call, from inside out: **timeout -> retry (with backoff and
jitter) -> circuit breaker -> fallback**. Every outbound call gets a timeout. No exceptions.

---

## Retry with exponential backoff and jitter

**Intent.** Re-run an operation that failed for a transient reason, waiting longer each time, with
randomness so many clients do not retry in lockstep.

**Use when.** The error is transient (connection reset, timeout, HTTP 408/429/502/503/504,
database deadlock or serialization failure) and the operation is idempotent (GET, PUT, or a POST
with an idempotency key).

**Skip when.** The error is permanent (400, 401, 403, 404, 422, validation errors): retrying
wastes time and hides bugs. Never retry non-idempotent writes without an idempotency key, or you
charge the card twice. Retry at one layer only: if the SDK retries 3 times and your code retries
3 times and the caller retries 3 times, one outage becomes 27 calls per request.

Rules:
- Cap attempts (3 to 5) and total time (a deadline), not just attempts.
- Use full or decorrelated jitter, not fixed delays.
- Honor `Retry-After` on 429/503 when present.
- Log each retry with attempt number and cause; re-raise the original error at the end.

```python
import logging
import httpx
from tenacity import (retry, stop_after_attempt, stop_after_delay, wait_random_exponential,
                      retry_if_exception, before_sleep_log)

log = logging.getLogger(__name__)
RETRYABLE_STATUS = {408, 429, 502, 503, 504}

def is_transient(exc: BaseException) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in RETRYABLE_STATUS
    return isinstance(exc, (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError))

@retry(
    retry=retry_if_exception(is_transient),
    wait=wait_random_exponential(multiplier=0.5, max=20),   # full jitter, capped
    stop=stop_after_attempt(5) | stop_after_delay(60),       # whichever comes first
    before_sleep=before_sleep_log(log, logging.WARNING),
    reraise=True,                                            # raise the real error, not RetryError
)
async def fetch_invoice(client: httpx.AsyncClient, invoice_id: str) -> dict:
    r = await client.get(f"/invoices/{invoice_id}", timeout=httpx.Timeout(5.0, connect=2.0))
    r.raise_for_status()
    return r.json()
```

Note: `httpx.HTTPTransport(retries=3)` / `AsyncHTTPTransport(retries=3)` retries only connection
failures (`ConnectError`, `ConnectTimeout`), not status codes. Use tenacity for status-based retry.

```typescript
// Dependency-free retry with full jitter and a deadline via AbortSignal.
export async function withRetry<T>(
  fn: (signal: AbortSignal) => Promise<T>,
  { attempts = 4, baseMs = 250, capMs = 10_000, deadlineMs = 30_000,
    isRetryable = (_e: unknown) => true } = {},
): Promise<T> {
  const deadline = AbortSignal.timeout(deadlineMs);
  for (let i = 0; ; i++) {
    try {
      return await fn(AbortSignal.any([deadline, AbortSignal.timeout(5_000)])); // per-attempt timeout
    } catch (e) {
      if (i + 1 >= attempts || !isRetryable(e) || deadline.aborted) throw e;
      const delay = Math.random() * Math.min(capMs, baseMs * 2 ** i); // full jitter
      await new Promise((r) => setTimeout(r, delay));
    }
  }
}

class HttpError extends Error { constructor(readonly status: number) { super(`HTTP ${status}`); } }
const retryable = (e: unknown) =>
  e instanceof HttpError ? [408, 429, 502, 503, 504].includes(e.status) : e instanceof TypeError; // fetch network error
```

Library options in TS: `cockatiel` (`retry(handleAll, { maxAttempts: 3, backoff: new ExponentialBackoff() })`),
`p-retry`. TanStack Query retries failed queries 3 times with exponential backoff by default on
the client; set `retry: false` in tests and for mutations that are not idempotent (mutations
default to no retry).

**In the wild.** tenacity, AWS SDKs (standard/adaptive retry modes), Google API clients, the
OpenAI and Anthropic SDKs (`max_retries`), TanStack Query, `urllib3.Retry`, Kubernetes
`CrashLoopBackOff`.

---

## Circuit breaker

**Intent.** After repeated failures, stop calling a dependency for a while and fail fast; then let
a trial call through (half-open) to see if it recovered.

**Use when.** A remote dependency can go down or slow down, and waiting on it ties up workers,
connections or user requests (cascading failure). Especially with retries: the breaker caps the
damage retries can do.

**Skip when.** Batch jobs that can simply fail and rerun, or a single client that already gives
up after a timeout. Breakers are per-process state; with many instances each has its own view,
which is usually fine. Do not count business errors (404, validation) as failures.

States: **closed** (calls pass, failures counted) -> **open** (calls fail immediately for
`reset_timeout`) -> **half-open** (one trial; success closes, failure reopens).

```python
# Minimal async breaker. pybreaker covers sync code (and Tornado async only).
import time
from collections.abc import Awaitable, Callable

class CircuitOpen(Exception): ...

class Breaker:
    def __init__(self, fail_max: int = 5, reset_timeout_s: float = 30.0) -> None:
        self.fail_max, self.reset_timeout_s = fail_max, reset_timeout_s
        self.failures = 0
        self.opened_at: float | None = None

    async def call[T](self, fn: Callable[[], Awaitable[T]]) -> T:
        if self.opened_at is not None:
            if time.monotonic() - self.opened_at < self.reset_timeout_s:
                raise CircuitOpen("dependency unavailable")
            # ponytail: half-open lets concurrent callers through, add a trial lock if that matters
        try:
            result = await fn()
        except Exception:
            self.failures += 1
            if self.failures >= self.fail_max or self.opened_at is not None:
                self.opened_at = time.monotonic()   # open, or reopen after a failed trial
            raise
        self.failures, self.opened_at = 0, None     # success closes the circuit
        return result

payments = Breaker(fail_max=5, reset_timeout_s=30)
charge = await payments.call(lambda: client.post("/charges", json=body))
```

```python
# Sync code: pybreaker.
import pybreaker
db_breaker = pybreaker.CircuitBreaker(fail_max=5, reset_timeout=60, exclude=[ValidationError])

@db_breaker
def load_customer(customer_id: int) -> Customer: ...
```

```typescript
import { circuitBreaker, retry, wrap, handleAll, ConsecutiveBreaker, ExponentialBackoff,
         timeout, TimeoutStrategy, BrokenCircuitError } from "cockatiel";

const retryPolicy = retry(handleAll, { maxAttempts: 3, backoff: new ExponentialBackoff() });
const breakerPolicy = circuitBreaker(handleAll, { halfOpenAfter: 10_000, breaker: new ConsecutiveBreaker(5) });
const timeoutPolicy = timeout(5_000, TimeoutStrategy.Aggressive);

// Outermost first: retry wraps breaker wraps timeout.
const resilient = wrap(retryPolicy, breakerPolicy, timeoutPolicy);

try {
  const data = await resilient.execute(({ signal }) => fetch(url, { signal }).then((r) => r.json()));
} catch (e) {
  if (e instanceof BrokenCircuitError) return cachedFallback(); // fail fast path
  throw e;
}
```

Composition note: retry outside the breaker means a broken circuit fails each retry instantly
(cheap); breaker outside retry means one whole retry sequence counts as one failure. Pick one,
document it.

**In the wild.** cockatiel, opossum (Node), resilience4j and Polly (JVM/.NET), Envoy/Istio outlier
detection, pybreaker.

---

## Transactional outbox

**Intent.** Make "change the database and publish an event" atomic by writing the event to an
outbox table in the same transaction, then publishing it from that table asynchronously.

**Use when.** A state change must reliably produce a message (order placed -> email, inventory,
analytics) and losing or inventing the message is a bug. The naive version
(`commit(); publish()`) loses the event if the process dies between the two, and
`publish(); commit()` publishes events for rolled-back changes.

**Skip when.** The side effect is best-effort (a metrics ping), or the consumer can poll the
source table directly. Delivery is at-least-once: the relay can publish and crash before marking
the row sent, so consumers must be idempotent (dedupe on message id).

Relay options: **polling publisher** (works with any SQL database, simple; use
`FOR UPDATE SKIP LOCKED` so multiple relays do not collide) or **transaction log tailing** (CDC
with Debezium on Postgres WAL / MySQL binlog; lower latency, more infrastructure).

```python
import uuid
from datetime import datetime, UTC
from sqlalchemy import JSON, DateTime, String, select
from sqlalchemy.orm import Mapped, mapped_column

class Outbox(Base):
    __tablename__ = "outbox"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    topic: Mapped[str] = mapped_column(String(100))
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)

def place_order(session: Session, cmd: PlaceOrder) -> Order:
    order = Order(customer_id=cmd.customer_id, total=cmd.total)
    session.add(order)
    session.flush()  # get order.id
    session.add(Outbox(topic="order.placed", payload={"order_id": order.id, "total": cmd.total}))
    return order     # caller's unit of work commits both rows or neither

def relay_once(session_factory, publish, batch: int = 100) -> int:
    with session_factory.begin() as session:
        rows = session.scalars(
            select(Outbox).where(Outbox.sent_at.is_(None)).order_by(Outbox.created_at)
            .limit(batch).with_for_update(skip_locked=True)
        ).all()
        for row in rows:
            publish(row.topic, row.payload, message_id=str(row.id))  # consumer dedupes on id
            row.sent_at = datetime.now(UTC)
        return len(rows)
```

```typescript
// Prisma: write the entity and its outbox row in one transaction.
await prisma.$transaction([
  prisma.order.create({ data: { id: orderId, customerId, total } }),
  prisma.outbox.create({ data: { topic: "order.placed", payload: { orderId, total } } }),
]);

// Consumer side: idempotency via a unique processed-message id (skipDuplicates: Postgres/MySQL/CockroachDB).
async function handle(msg: { id: string; payload: OrderPlaced }) {
  await prisma.$transaction(async (tx) => {
    const fresh = await tx.processedMessage.createMany({ data: [{ id: msg.id }], skipDuplicates: true });
    if (fresh.count === 0) return;            // already handled: at-least-once made safe
    await applyOrderPlaced(tx, msg.payload);
  });
}
```

Pitfalls: relay ordering is per row, not global; partition by aggregate id if order matters.
Prune or archive sent rows. Never call the broker inside the business transaction.

**In the wild.** Debezium outbox event router, Eventuate Tram, MassTransit/NServiceBus outbox,
Temporal and Inngest (durable execution replaces the outbox for workflows).

---

## Saga

**Intent.** Run a business transaction that spans several services as a sequence of local
transactions; if a step fails, run compensating actions for the steps already done.

**Use when.** One operation touches several services or external systems that cannot share a
database transaction (reserve inventory, charge card, book shipping), and you need eventual
consistency with explicit rollback logic.

**Skip when.** Everything is in one database: use one transaction (unit of work). Splitting a
monolith's transaction into a saga trades ACID for a distributed system. Prefer a durable
workflow engine (Temporal, AWS Step Functions, Inngest, Restate) over a hand-rolled orchestrator
in production; they persist progress, retry steps and survive crashes.

Styles:
- **Orchestration**: a coordinator tells each participant what to do. Easier to read and test;
  default choice.
- **Choreography**: each service reacts to events and emits the next. No central point, but the
  flow is spread across services and hard to follow beyond three or four steps.

Compensations are semantic, not rollbacks: "refund", not "delete the charge". They must be
idempotent and retryable, because they can run more than once and can fail too.

```python
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

@dataclass(frozen=True, slots=True)
class Step:
    name: str
    action: Callable[[], Awaitable[None]]
    compensate: Callable[[], Awaitable[None]]

async def run_saga(steps: list[Step]) -> None:
    done: list[Step] = []
    try:
        for step in steps:
            await step.action()
            done.append(step)
    except Exception:
        for step in reversed(done):          # undo in reverse order
            try:
                await step.compensate()
            except Exception:
                log.exception("compensation %s failed; needs manual repair", step.name)
        raise
# ponytail: in-memory progress, a crash mid-saga loses it; persist state or use Temporal for real workflows

await run_saga([
    Step("reserve", lambda: inventory.reserve(order_id), lambda: inventory.release(order_id)),
    Step("charge", lambda: payments.charge(order_id, key=f"charge-{order_id}"),
         lambda: payments.refund(order_id, key=f"refund-{order_id}")),
    Step("ship", lambda: shipping.book(order_id), lambda: shipping.cancel(order_id)),
])
```

```typescript
type Step = { name: string; action: () => Promise<void>; compensate: () => Promise<void> };

export async function runSaga(steps: Step[]): Promise<void> {
  const done: Step[] = [];
  try {
    for (const s of steps) { await s.action(); done.push(s); }
  } catch (e) {
    for (const s of done.reverse()) {
      await s.compensate().catch((ce) => console.error(`compensation ${s.name} failed`, ce));
    }
    throw e;
  }
}
```

Pitfalls: no idempotency keys on steps (a retried charge double-bills); compensations that assume
the action fully succeeded (the action may have half-succeeded before timing out); missing
visibility (log saga id and step on every line).

**In the wild.** Temporal (Python and TS SDKs), AWS Step Functions, Azure Durable Functions,
Camunda, MassTransit state machines, Stripe payment flows with idempotency keys.

---

Sources:
- https://tenacity.readthedocs.io/en/latest/
- https://www.python-httpx.org/advanced/transports/
- https://github.com/connor4312/cockatiel
- https://github.com/danielfm/pybreaker
- https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/
- https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/
- https://martinfowler.com/bliki/CircuitBreaker.html
- https://microservices.io/patterns/data/transactional-outbox.html
- https://microservices.io/patterns/data/polling-publisher.html
- https://microservices.io/patterns/data/transaction-log-tailing.html
- https://microservices.io/patterns/data/saga.html
- https://learn.microsoft.com/en-us/azure/architecture/patterns/saga
- https://tanstack.com/query/latest/docs/framework/react/guides/query-retries
- https://developer.mozilla.org/en-US/docs/Web/API/AbortSignal/any_static
