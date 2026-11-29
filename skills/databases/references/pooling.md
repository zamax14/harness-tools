# Connection pooling

Opening a Postgres connection costs a process fork on the server and several round trips (TLS,
auth): milliseconds to tens of milliseconds, plus ~5-10 MB of server memory per connection. Pool
connections in the app; add PgBouncer when total connections across all processes get large.

## SQLAlchemy engine settings

```python
from sqlalchemy.ext.asyncio import create_async_engine

engine = create_async_engine(
    "postgresql+psycopg://app:secret@db:5432/app",
    pool_size=10,          # connections kept open per process
    max_overflow=5,        # extra connections allowed under burst, closed when returned
    pool_timeout=10,       # seconds to wait for a free connection before raising TimeoutError
    pool_recycle=1800,     # replace connections older than 30 min (LB/firewall idle cutoffs)
    pool_pre_ping=True,    # cheap liveness check on checkout; survives DB restarts/failover
    pool_use_lifo=True,    # reuse hot connections so idle ones can expire
    connect_args={
        "connect_timeout": 5,
        "options": "-c statement_timeout=30000 -c idle_in_transaction_session_timeout=60000",
    },
)
```

- Default pool is `QueuePool` (async: `AsyncAdaptedQueuePool`) with `pool_size=5, max_overflow=10`.
- Create one engine per process at startup; never per request. Dispose it at shutdown
  (`await engine.dispose()`).
- After `os.fork()` (gunicorn preload, multiprocessing), do not reuse the parent's pool: call
  `engine.dispose(close=False)` in the child, or create the engine after fork.
- `pool_timeout` errors (`QueuePool limit of size X overflow Y reached`) usually mean connections
  are held too long (slow queries, external calls inside transactions, leaked sessions), not that
  the pool is too small.

## Sizing

Start from the database, not the app:

```
total_app_connections = processes x (pool_size + max_overflow)
total_app_connections + admin/migration/cron headroom  <  max_connections
```

Example: 4 pods x 4 uvicorn workers x (10 + 5) = 240 connections. Postgres default
`max_connections` is 100. That deployment needs smaller pools or PgBouncer.

Useful heuristic for the database side: active connections doing work around
`2 x CPU cores` (plus effective spindle count) of the DB server saturate it; more concurrent
queries just queue inside Postgres with extra context switching. An async app with pool_size=10
per worker can serve far more than 10 concurrent requests as long as each holds a connection only
briefly.

Rules:
- Hold a connection only while talking to the database. With FastAPI, a session dependency holds
  the connection until the response is sent; for long streaming responses, close the session first.
- Limit concurrency upstream (FastAPI `Depends(get_session, max_concurrency=N)`, semaphores) so
  bursts wait in the app, not as pool timeouts.

## PgBouncer

Run PgBouncer when many app processes, serverless functions, or short-lived jobs connect.

| Mode | Connection returned to pool | Session features (SET, LISTEN, advisory session locks, temp tables) | Use |
|---|---|---|---|
| session | On client disconnect | Work | Long-lived clients; little gain over app pooling |
| transaction | On transaction end | Break (leak across clients) | Default for web apps |
| statement | After each statement | No multi-statement transactions | Rare |

Transaction mode caveats:
- Use `SET LOCAL` (transaction-scoped) instead of `SET`; use `pg_advisory_xact_lock` instead of
  session advisory locks; no `LISTEN` (give listeners a direct connection).
- Prepared statements: server-side prepared statements are per server connection, which a pooler
  swaps between transactions.

psycopg 3 (default SQLAlchemy 2.1 PG driver):
- psycopg 3.2+ works with prepared statements through PgBouncer 1.22+ when PgBouncer
  `max_prepared_statements > 0` and the client libpq is from PostgreSQL 17+ (check with
  `psycopg.capabilities.has_send_close_prepared()`). With an older libpq, set
  `prepared_max=None` on the connection to disable deallocation instead.
- Otherwise disable them: `prepare_threshold=None`.

```python
engine = create_async_engine(
    "postgresql+psycopg://app:secret@pgbouncer:6432/app",
    connect_args={"prepare_threshold": None},   # only if the pooler cannot handle prepared statements
)
```

asyncpg:
- Disable its statement cache: `connect_args={"statement_cache_size": 0}` and SQLAlchemy's
  `?prepared_statement_cache_size=0` in the URL, or give statements unique names with
  `connect_args={"prepared_statement_name_func": lambda: f"__asyncpg_{uuid4()}__"}`.
- SQLAlchemy docs recommend `NullPool` in the app when PgBouncer pools, and PgBouncer configured to
  run `DISCARD ALL` on release, to avoid accumulating prepared statements.

Double pooling: with PgBouncer in transaction mode, keep a small app-side pool (or `NullPool`);
PgBouncer is the real pool. Size PgBouncer's `default_pool_size` against the DB as above.

## NullPool: when not to pool in-process

```python
from sqlalchemy.pool import NullPool

engine = create_async_engine(url, poolclass=NullPool)
```

Use for:
- Serverless/FaaS (each invocation may be a new process; pooled connections would leak or freeze).
- Alembic migrations and one-off scripts (the templates already use `NullPool`).
- Tests that create an engine per event loop (pytest-asyncio function-scoped loops: a pooled
  connection bound to a closed loop raises "attached to a different loop").
- Behind an external pooler in transaction mode.

## Timeouts: set all of them

| Setting | Where | Protects against |
|---|---|---|
| `connect_timeout` | driver connect args | DB unreachable; hang on startup |
| `pool_timeout` | engine | Waiting forever for a pooled connection |
| `statement_timeout` | role/connection | Runaway queries |
| `idle_in_transaction_session_timeout` | role/connection | Leaked open transactions holding locks |
| `lock_timeout` | migrations / role | DDL queueing behind traffic |
| `pool_recycle` | engine | Connections killed by idle timeouts in LBs/NAT |
| `tcp_keepalives_idle` etc. | libpq params | Half-open connections after network failover |

Prefer setting server-side timeouts on the role (`ALTER ROLE app SET statement_timeout = '30s'`)
so every client inherits them; override per transaction with `SET LOCAL statement_timeout` for
known long reports.

## Observability

```sql
-- Who is connected and what are they doing
SELECT state, count(*) FROM pg_stat_activity WHERE datname = 'app' GROUP BY state;

-- Long idle-in-transaction sessions (leaks)
SELECT pid, now() - xact_start AS age, left(query, 80)
FROM pg_stat_activity
WHERE state = 'idle in transaction' ORDER BY age DESC;
```

SQLAlchemy: `engine.pool.status()` prints checked-in/out counts; enable `echo_pool="debug"` in
dev to see checkouts and returns.

## Checklist

- [ ] One engine per process, created at startup, disposed at shutdown.
- [ ] `workers x (pool_size + max_overflow)` summed across all deployments stays under `max_connections`.
- [ ] `pool_pre_ping=True` and `pool_recycle` set below any idle cutoff in the network path.
- [ ] Connect, pool, statement, and idle-in-transaction timeouts set.
- [ ] With PgBouncer transaction mode: prepared statements handled, no session-level state.
- [ ] Serverless/tests/migrations use `NullPool`.

Sources:
- https://docs.sqlalchemy.org/en/21/core/pooling.html
- https://docs.sqlalchemy.org/en/21/core/engines.html
- https://docs.sqlalchemy.org/en/21/dialects/postgresql.html
- https://www.psycopg.org/psycopg3/docs/advanced/prepare.html
- https://www.pgbouncer.org/features.html
- https://www.pgbouncer.org/config.html
- https://www.postgresql.org/docs/current/runtime-config-client.html
- https://www.postgresql.org/docs/current/libpq-connect.html
- https://wiki.postgresql.org/wiki/Number_Of_Database_Connections
