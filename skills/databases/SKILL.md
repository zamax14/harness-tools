---
description: SQL and data modeling - schema design, constraints, indexes and EXPLAIN, transactions/isolation, SQLAlchemy 2.x N+1 and eager loading, alembic zero-downtime migrations, Postgres types, pooling, SQLite/DuckDB, safe queries. Use when designing tables, writing SQL or ORM queries, adding migrations, or debugging slow queries.
---

# Databases

Default stack: PostgreSQL (current docs: 19), SQLAlchemy 2.1 (`sqlalchemy[asyncio]` for async),
psycopg 3 (SQLAlchemy 2.1's default PG driver), alembic 1.20. SQLite/DuckDB for local and analytics.

## Core rules

- Model first, query second: normalize to 3NF; denormalize only with a measured read problem and a
  named mechanism that keeps the copy in sync (generated column, trigger, materialized view).
- Enforce invariants in the database: `NOT NULL`, `CHECK`, `UNIQUE`, `FOREIGN KEY`. App-level checks
  race under concurrency; a constraint cannot.
- Every FK column gets an index (Postgres does not create one). Every FK states its `ON DELETE`.
- Timestamps are `timestamptz`, stored in UTC. Never `timestamp without time zone` for instants.
- Use `text` (plus `CHECK (length(x) <= n)` if a limit is a business rule), not `varchar(n)`.
- Primary keys: `bigint GENERATED ALWAYS AS IDENTITY` for internal tables; UUIDv7 when IDs are
  exposed, generated client-side, or merged across systems. Never UUIDv4 as a clustered/hot PK.
- Never build SQL with f-strings or `%` on user input. Bind parameters; quote identifiers with the
  driver/ORM helpers. See safe-queries.
- Add an index only for a query you can name; verify with `EXPLAIN (ANALYZE, BUFFERS)`. Remove
  indexes with zero scans in `pg_stat_user_indexes`.
- Composite index order: equality columns first, then the range/sort column.
- Keep transactions short: no network calls, no user think-time, no sleeps inside a transaction.
- Retry on serialization failure (`40001`) and deadlock (`40P01`) when using `REPEATABLE READ`/
  `SERIALIZABLE` or row locks; the retry wraps the whole transaction, not one statement.
- ORM: SQLAlchemy 2.x style only (`select()`, `Mapped[]`, `session.scalars()`); no legacy `Query`.
- Kill N+1: set `lazy="raise"` on relationships (mandatory in async) and load explicitly with
  `selectinload` (collections) or `joinedload` (many-to-one).
- Migrations: autogenerate, then read and edit every file. Never edit a migration already applied
  anywhere shared. Breaking changes go expand -> migrate -> contract across deploys.
- In migrations on live tables: `SET lock_timeout`, `CREATE INDEX CONCURRENTLY`, add constraints
  `NOT VALID` then `VALIDATE CONSTRAINT`, backfill in batches.
- Pool size is per process: total connections = workers x (pool_size + max_overflow). Keep it under
  the server's `max_connections` minus headroom; use PgBouncer beyond that.

## Decision tables

| Question | Default | Deviate when |
|---|---|---|
| Primary key | `bigint` identity | Public/opaque IDs, offline creation, sharding -> UUIDv7 (`uuidv7()` PG18+, `uuid.uuid7()` Py3.14+) |
| Enumerated values | `text` + `CHECK (x IN (...))` or lookup table | Rarely changing, many tables share it -> PG `ENUM` (values cannot be removed) |
| Flexible attributes | Real columns | Truly sparse/user-defined keys -> `jsonb` + GIN; never for fields you filter/join on routinely |
| Delete | Hard delete + audit/history table | Legal undo/restore requirement -> `deleted_at` + partial unique indexes + views |
| Eager load collection | `selectinload` | Need to filter by the child in the same query -> `join` + `contains_eager` |
| Eager load scalar (many-to-one) | `joinedload` (`innerjoin=True` if FK NOT NULL) | Huge parent rows repeated -> `selectinload` |
| Concurrency control | Default `READ COMMITTED` + atomic `UPDATE ... SET x = x + 1` | Read-modify-write across rows -> `SELECT ... FOR UPDATE` or `SERIALIZABLE` + retry |
| User-edit conflicts | Optimistic lock (`version_id_col`) | High contention on same row -> pessimistic `FOR UPDATE` |
| Job queue | `FOR UPDATE SKIP LOCKED` table | >1k jobs/s, fan-out, cross-service -> dedicated broker |
| Local/embedded DB | SQLite (WAL, STRICT, `foreign_keys=ON`) | Multiple writer processes, network access -> Postgres |
| Analytics on files | DuckDB over Parquet | Concurrent OLTP writes -> Postgres |
| Async driver | `postgresql+psycopg` (one driver for app + alembic) | Max throughput, no PgBouncer -> `postgresql+asyncpg` |

## Query review checklist

1. Is every filter/join column covered by an index that matches the predicate shape?
2. Does the plan show `Seq Scan` on a large table, `Rows Removed by Filter` >> rows, or sorts
   spilling to disk (`external merge`)?
3. Is there one query per row in a loop (N+1)? Check the SQL log (`echo=True`) count per request.
4. Is pagination keyset (`WHERE (created_at, id) < (:c, :i) ORDER BY ... LIMIT n`) for deep pages?
5. Are writes that must succeed together in one transaction, and nothing slow inside it?
6. Are all user values bound parameters?

## References

- `${CLAUDE_SKILL_DIR}/references/modeling.md` - designing tables: normalization, denormalizing safely, keys (identity vs UUIDv7), naming, soft delete, enums.
- `${CLAUDE_SKILL_DIR}/references/constraints.md` - adding NOT NULL/CHECK/UNIQUE/FK/EXCLUDE, partial and `NULLS NOT DISTINCT` uniques, deferrable FKs, SQLAlchemy `naming_convention`.
- `${CLAUDE_SKILL_DIR}/references/indexes.md` - choosing or debugging indexes: B-tree order, covering, partial, expression, GIN/BRIN, reading EXPLAIN, `pg_stat_statements`.
- `${CLAUDE_SKILL_DIR}/references/transactions.md` - isolation levels and anomalies, row locks, SKIP LOCKED queues, optimistic locking, retries, advisory locks, idempotency keys.
- `${CLAUDE_SKILL_DIR}/references/sqlalchemy-orm.md` - writing ORM models/queries: 2.x style, N+1 detection, loader strategies, async rules, bulk upsert, 2.1 changes.
- `${CLAUDE_SKILL_DIR}/references/migrations.md` - alembic setup, autogenerate review, expand/contract, CONCURRENTLY, lock timeouts, batched backfills, CI checks.
- `${CLAUDE_SKILL_DIR}/references/postgres.md` - Postgres types and features: timestamptz, text, JSONB, UUIDv7, identity, generated columns, upsert, RETURNING, CTEs, windows, LISTEN/NOTIFY.
- `${CLAUDE_SKILL_DIR}/references/pooling.md` - engine/pool settings, sizing, PgBouncer with prepared statements, NullPool, timeouts.
- `${CLAUDE_SKILL_DIR}/references/local-analytics.md` - SQLite pragmas and STRICT tables; DuckDB 2.x over Parquet/CSV with polars/pandas.
- `${CLAUDE_SKILL_DIR}/references/safe-queries.md` - building dynamic SQL safely: binding, `text()`, identifiers, LIKE escaping, IN lists, least privilege.

## Related skills

- `python` - typing, async, project tooling around the data layer.
- `fastapi` - session dependency, repositories, request-scoped transactions, pagination endpoints.
- `data-engineering` - pipelines and dataframe work on top of DuckDB/polars.
- `secure-coding` - broader injection, secrets, and authorization guidance.
- `testing` - test strategy; run DB tests against real Postgres.
