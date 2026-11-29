# Transactions, isolation, and locking (PostgreSQL)

A transaction is a unit of work that commits or rolls back as a whole. Most concurrency bugs come
from read-modify-write sequences that assume nothing changes between the read and the write.

## Rules

- Group writes that must succeed together into one transaction; nothing else.
- Keep transactions short. No HTTP calls, no LLM calls, no file uploads, no waiting on users
  inside a transaction: you hold locks and a connection the whole time, and long transactions
  block vacuum (table bloat).
- Prefer a single atomic SQL statement over read-then-write in Python.
- If you use `REPEATABLE READ`, `SERIALIZABLE`, or explicit row locks, retry the whole transaction
  on `40001` (serialization_failure) and `40P01` (deadlock_detected).
- Set `idle_in_transaction_session_timeout` on the role so a leaked transaction cannot hold locks
  forever.

## Isolation levels in Postgres

Postgres implements three distinct levels (`READ UNCOMMITTED` behaves as `READ COMMITTED`).

| Anomaly | READ COMMITTED (default) | REPEATABLE READ | SERIALIZABLE |
|---|---|---|---|
| Dirty read | No | No | No |
| Non-repeatable read (row changes between two reads) | Possible | No | No |
| Phantom (new rows match a repeated query) | Possible | No (in PG) | No |
| Lost update (two read-modify-writes, one overwrites) | Possible | Detected -> error 40001 | Detected -> 40001 |
| Write skew (two txns read overlapping data, write disjoint rows, invariant broken) | Possible | Possible | Detected -> 40001 |

- `READ COMMITTED`: each statement sees a fresh snapshot. Safe for single-statement updates.
- `REPEATABLE READ`: one snapshot for the whole transaction. Good for consistent reports/exports.
- `SERIALIZABLE`: behaves as if transactions ran one at a time; pays with retries. Use it for
  invariants spanning multiple rows ("at least one on-call doctor") when you cannot express them as
  a constraint.

SQLAlchemy:

```python
engine = create_async_engine(url)  # default READ COMMITTED
serializable = engine.execution_options(isolation_level="SERIALIZABLE")

async with AsyncSession(serializable) as session, session.begin():
    ...
```

## Lost update: the classic bug

Bad: read, compute in Python, write back.

```python
account = await session.get(Account, account_id)
account.balance_cents -= amount          # another request did the same in parallel
await session.commit()                   # one debit is lost
```

Good (1): atomic statement with the guard in SQL.

```python
from sqlalchemy import update

result = await session.execute(
    update(Account)
    .where(Account.id == account_id, Account.balance_cents >= amount)
    .values(balance_cents=Account.balance_cents - amount)
    .returning(Account.balance_cents)
)
if result.scalar_one_or_none() is None:
    raise InsufficientFunds()
```

Good (2): lock the row when logic must run in Python between read and write.

```python
account = await session.scalar(
    select(Account).where(Account.id == account_id).with_for_update()
)
# Other transactions trying to lock this row wait here until we commit.
account.balance_cents = compute_new_balance(account)
await session.commit()
```

Lock variants: `with_for_update(nowait=True)` fails immediately instead of waiting;
`with_for_update(skip_locked=True)` skips locked rows; `with_for_update(key_share=True)` renders
`FOR NO KEY UPDATE`, which is weaker and does not block inserts of child rows whose FK references
the locked row; prefer it when you are not changing the key. `read=True` renders `FOR SHARE`.

Deadlocks: always lock rows in a consistent order (e.g. `ORDER BY id` in the locking query) when a
transaction locks several rows.

## Optimistic locking (user edits)

For "two users edited the same form" conflicts, do not hold locks across HTTP requests. Use a
version column; the UPDATE includes `WHERE version = :old` and fails if someone else won.

```python
class Document(Base):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    body: Mapped[str]
    version: Mapped[int] = mapped_column(nullable=False)
    __mapper_args__ = {"version_id_col": version}
```

SQLAlchemy increments `version` on every flush and raises `sqlalchemy.orm.exc.StaleDataError`
when zero rows matched. Return `409 Conflict` (or `412` with `If-Match` ETags) and let the client
reload. Expose the version to the client and compare it with the submitted one before applying.

## Serialization failures: retry the whole unit

```python
import asyncio
import random
from collections.abc import Awaitable, Callable

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

RETRYABLE = {"40001", "40P01"}

async def run_in_tx[T](
    sessionmaker: async_sessionmaker[AsyncSession],
    work: Callable[[AsyncSession], Awaitable[T]],
    attempts: int = 5,
) -> T:
    for attempt in range(1, attempts + 1):
        try:
            async with sessionmaker() as session, session.begin():
                return await work(session)
        except DBAPIError as exc:
            code = getattr(exc.orig, "sqlstate", None)
            if code not in RETRYABLE or attempt == attempts:
                raise
            await asyncio.sleep(random.uniform(0, 0.05 * 2**attempt))  # jittered backoff
    raise AssertionError("unreachable")
```

`work` must be safe to re-run: no side effects outside the database (emails, external API calls)
inside it. Do those after commit, or via an outbox table.

## Queue with SKIP LOCKED

A Postgres table is a fine job queue up to moderate throughput, and it shares the transaction with
your business writes (no dual-write problem).

```sql
CREATE TABLE jobs (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind       text NOT NULL,
    payload    jsonb NOT NULL,
    status     text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'done', 'failed')),
    attempts   integer NOT NULL DEFAULT 0,
    run_at     timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_jobs_pending ON jobs (run_at) WHERE status = 'pending';
```

```sql
-- Each worker claims a batch without blocking others
WITH next AS (
    SELECT id FROM jobs
    WHERE status = 'pending' AND run_at <= now()
    ORDER BY run_at
    LIMIT 10
    FOR UPDATE SKIP LOCKED
)
UPDATE jobs SET status = 'running', attempts = attempts + 1
FROM next WHERE jobs.id = next.id
RETURNING jobs.*;
```

Commit the claim, process outside the transaction, then mark `done`/`failed` in a new one. Add a
reaper for rows stuck in `running` past a timeout. Same pattern implements the transactional
outbox: write the event row in the business transaction, a worker publishes and marks it.

## Advisory locks

Application-defined locks keyed by a bigint, for "only one instance runs this cron" or
"serialize work per tenant" without a row to lock.

```sql
-- Transaction-scoped: released automatically on commit/rollback (prefer this)
SELECT pg_try_advisory_xact_lock(hashtextextended('nightly-billing', 0));
```

```python
got = await session.scalar(
    text("SELECT pg_try_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"tenant:{tid}"}
)
if not got:
    return  # someone else is running it
```

Session-level `pg_advisory_lock` survives commits and must be explicitly unlocked; with a pool or
PgBouncer transaction mode it leaks onto other requests. Use the `_xact_` variants.

## Idempotency keys

Clients retry. Make writes idempotent with a unique key so a retry returns the first result
instead of charging twice.

```sql
CREATE TABLE idempotency_keys (
    key          text PRIMARY KEY,
    request_hash text NOT NULL,
    response     jsonb,
    created_at   timestamptz NOT NULL DEFAULT now()
);
```

Flow, in one transaction with the business write:
1. `INSERT INTO idempotency_keys (key, request_hash) VALUES (...) ON CONFLICT DO NOTHING RETURNING key`.
2. No row returned: the key exists. If `request_hash` differs return 422; if `response` is set
   return it; else return 409 (in progress).
3. Perform the write, store `response`, commit.

Expire old keys with a scheduled delete. Simpler variant: a natural unique constraint on the
business row (`UNIQUE (merchant_id, external_payment_id)`) plus `ON CONFLICT DO NOTHING`.

## Sessions and transaction scope in SQLAlchemy

- One `AsyncSession` per request/task; never share a session across concurrent tasks.
- Use `async with session.begin():` to commit on success and roll back on exception.
- Do not call `commit()` inside repositories; the caller (service/request boundary) owns the
  transaction so multiple repository calls commit atomically.
- Savepoints for partial rollback: `async with session.begin_nested():`.
- Since 2.1, autoflush runs before every execution, including Core and `text()` statements, so
  pending ORM changes are visible to raw SQL in the same session.

## Checklist

- [ ] No read-modify-write in Python without `FOR UPDATE`, a version column, or an atomic UPDATE.
- [ ] No external I/O inside a transaction.
- [ ] Retries wrap whole transactions and only for 40001/40P01.
- [ ] Multi-row locks taken in a consistent order.
- [ ] Advisory locks are transaction-scoped.
- [ ] Endpoints that create money/side effects accept an idempotency key or have a natural unique key.
- [ ] `idle_in_transaction_session_timeout` and `statement_timeout` set for app roles.

Sources:
- https://www.postgresql.org/docs/current/transaction-iso.html
- https://www.postgresql.org/docs/current/explicit-locking.html
- https://www.postgresql.org/docs/current/sql-select.html#SQL-FOR-UPDATE-SHARE
- https://www.postgresql.org/docs/current/functions-admin.html#FUNCTIONS-ADVISORY-LOCKS
- https://www.postgresql.org/docs/current/runtime-config-client.html
- https://docs.sqlalchemy.org/en/21/orm/versioning.html
- https://docs.sqlalchemy.org/en/21/orm/session_transaction.html
- https://docs.sqlalchemy.org/en/21/changelog/migration_21.html
