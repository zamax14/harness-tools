# Event-driven basics: events, queues, outbox, idempotency

## Vocabulary

| Term | Meaning | Naming |
|---|---|---|
| Command | Request to do something; one handler; may be rejected | Imperative: `SubmitOrder` |
| Domain event | Fact that happened inside a context; any number of listeners | Past tense: `OrderSubmitted` |
| Integration event | Public, versioned event published to other services | `orders.order_submitted.v1` |
| Message | The envelope carrying a command or event | - |

Fowler's four event patterns - know which one you are building:
1. Event notification: thin event ("order 42 submitted"); consumers call back for details. Low coupling,
   extra calls.
2. Event-carried state transfer: event contains the data consumers need; no callback; consumers keep
   local copies.
3. Event sourcing: the event log is the source of truth; state is a fold of events. Heavy - only with a
   strong audit/temporal need.
4. CQRS: separate write and read models. Only when reads and writes truly differ in shape/scale.

## In-process domain events (monolith default)

```python
# shared/events.py
from collections import defaultdict
from collections.abc import Callable

Handler = Callable[[object], None]
_handlers: dict[type, list[Handler]] = defaultdict(list)

def subscribe(event_type: type, handler: Handler) -> None:
    _handlers[event_type].append(handler)

def publish(event: object) -> None:
    for h in _handlers[type(event)]:
        h(event)

# orders/domain/events.py
@dataclass(frozen=True, slots=True)
class OrderSubmitted:
    order_id: UUID
    customer_id: UUID
    occurred_at: datetime
```

- Collect events on the aggregate during the use case and publish *after* the transaction commits, so
  listeners never see uncommitted state.
- In-process handlers are fine for best-effort side effects. If losing the effect on a crash is
  unacceptable, use the outbox.

## Transactional outbox (reliable publish)

Problem: `db.commit(); broker.publish(event)` - a crash between the two loses the event; the reverse
order publishes events for rolled-back changes (dual-write problem).

Solution: write the event to an `outbox` table in the same DB transaction as the state change; a relay
process reads the outbox and publishes, marking rows as sent.

```python
class OutboxRow(Base):
    __tablename__ = "outbox"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    topic: Mapped[str]
    payload: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    sent_at: Mapped[datetime | None]

def submit_order(cmd: SubmitOrder, session: Session) -> None:
    with session.begin():
        order = session.get(OrderRow, cmd.order_id)
        order.status = "submitted"
        session.add(OutboxRow(topic="orders.order_submitted.v1",
                              payload={"order_id": str(order.id), "total_cents": order.total_cents}))

# relay worker loop (one of N; SKIP LOCKED lets several run safely)
def relay_once(session: Session, publish: Callable[[str, dict], None]) -> int:
    with session.begin():
        rows = session.scalars(
            select(OutboxRow).where(OutboxRow.sent_at.is_(None))
            .order_by(OutboxRow.created_at).limit(100).with_for_update(skip_locked=True)
        ).all()
        for r in rows:
            publish(r.topic, r.payload)
            r.sent_at = func.now()
    return len(rows)
```

The relay gives at-least-once delivery: consumers must be idempotent. Alternatives: CDC (Debezium) on the
outbox table; Postgres `LISTEN/NOTIFY` to wake the relay.

## Delivery semantics and idempotency

- Practically all brokers give at-least-once delivery. Exactly-once *processing* = at-least-once
  delivery + idempotent consumer.
- Idempotent consumer: record processed message IDs in the same transaction as the effect.

```python
def handle(msg_id: UUID, payload: dict, session: Session) -> None:
    with session.begin():
        inserted = session.execute(
            insert(ProcessedMessage).values(id=msg_id).on_conflict_do_nothing()   # postgresql insert
        ).rowcount
        if not inserted:
            return                         # duplicate delivery
        apply_effect(payload, session)
```

- Or make the effect naturally idempotent: upserts keyed by business ID, "set status = paid" instead of
  "increment balance".
- External APIs: send an idempotency key (Stripe `Idempotency-Key` header) derived from the message/
  business ID.
- Ordering is only guaranteed per partition/key (Kafka partition key, SQS FIFO message group). Design
  handlers to tolerate reordering, or key by aggregate ID.

## Retries, poison messages, DLQ

- Retry with exponential backoff + jitter, bounded attempts (e.g. 5). Distinguish transient errors
  (timeouts, 5xx, deadlocks) from permanent ones (validation) - don't retry permanent ones.
- After max attempts, move to a dead-letter queue with the error; alert on DLQ depth; have a replay tool.
- Handlers must finish within the broker's visibility/ack timeout or extend it.

## Choosing infrastructure (start small)

| Need | Choose |
|---|---|
| Background jobs in a Python monolith | Postgres-backed queue (procrastinate) or Redis-based (arq, RQ, Dramatiq); Celery if already in use |
| Background jobs in Node | BullMQ (Redis) or pg-boss (Postgres) |
| Fan-out events between a few services | Redis Streams, NATS JetStream, RabbitMQ, or cloud (SNS+SQS, Pub/Sub) |
| High-throughput event log, replay, many consumers | Kafka / Redpanda |
| Scheduled jobs | Platform cron/Cloud Scheduler calling a one-off process; APScheduler only in-process |

Prefer a Postgres-backed queue while you already run Postgres: no new infrastructure, jobs enqueue in
the same transaction as the data (outbox for free).

## Event schema rules

- Envelope: `id` (UUID), `type`, `version`, `occurred_at` (UTC ISO 8601), `source`, `correlation_id`,
  `data`. CloudEvents is a ready-made standard envelope.
- Versioned and backward-compatible: add optional fields; never rename/remove/retype in place - publish
  `v2` alongside `v1` and migrate consumers.
- Consumers ignore unknown fields (tolerant reader).
- Define schemas once (pydantic models / Zod / JSON Schema / AsyncAPI) and validate on publish and consume.
- No PII you don't need; events are retained and replicated.

## Webhooks (incoming)

- Verify signatures (HMAC over the raw body) before parsing; reject stale timestamps (replay protection).
- Respond 2xx fast; enqueue the work; process asynchronously and idempotently by the provider's event ID.

## Pitfalls

- Using events to hide a synchronous dependency (publish and then poll for the reply) - just call.
- Event chains so long nobody can tell what happens when an order is submitted. Document flows; trace
  with correlation IDs (OpenTelemetry context propagation in message headers).
- Shared mutable "event bus" used for commands with one listener - that's a function call.
- Publishing before commit; consuming without idempotency.

Sources:
- https://martinfowler.com/articles/201701-event-driven.html
- https://microservices.io/patterns/data/transactional-outbox.html
- https://microservices.io/patterns/communication-style/idempotent-consumer.html
- https://docs.sqlalchemy.org/en/20/dialects/postgresql.html#insert-on-conflict-upsert
- https://docs.sqlalchemy.org/en/20/core/selectable.html#sqlalchemy.sql.expression.Select.with_for_update
- https://cloudevents.io/
- https://procrastinate.readthedocs.io/
- https://docs.bullmq.io/
- https://docs.stripe.com/api/idempotent_requests
