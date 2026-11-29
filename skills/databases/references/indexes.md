# Indexes and query plans (PostgreSQL)

An index is a trade: faster reads for slower writes, more disk, more vacuum work. Add one for a
query you can name, prove it with EXPLAIN, and delete indexes nobody uses.

## Workflow

1. Find the slow queries: `pg_stat_statements` (total time, not just mean).
2. Get the real plan: `EXPLAIN (ANALYZE, BUFFERS)` with realistic parameters on realistic data.
3. Change one thing (index, rewrite, statistics), re-run, compare.
4. Ship the index with `CREATE INDEX CONCURRENTLY` (see migrations.md).

## Index types

| Type | Supports | Use for |
|---|---|---|
| B-tree (default) | `= < <= > >= BETWEEN IN`, `IS NULL`, `ORDER BY`, prefix `LIKE 'abc%'` (with `text_pattern_ops` or C collation) | Almost everything |
| GIN | Containment/membership: `@> ? ?| ?&` on jsonb, arrays, full-text `@@`, trigram `%`/`ILIKE` | jsonb, arrays, search |
| GiST | Ranges, geometry, nearest-neighbor, exclusion constraints | PostGIS, `tstzrange` overlaps |
| BRIN | Range summaries per block group; tiny | Huge append-only tables where the column correlates with physical order (`created_at` on logs) |
| Hash | `=` only | Rarely better than B-tree; skip |

## B-tree composite indexes: column order

Rule: equality columns first, then one range or sort column. The index is usable for any leading
prefix of its columns.

```sql
-- Query
SELECT * FROM orders
WHERE tenant_id = $1 AND status = 'paid' AND created_at >= $2
ORDER BY created_at DESC
LIMIT 50;

-- Bad: range column first; status and tenant cannot narrow the scan after the range
CREATE INDEX ix_orders_created_tenant ON orders (created_at, tenant_id, status);

-- Good: equalities, then the range/sort column; also satisfies ORDER BY without a sort
CREATE INDEX ix_orders_tenant_status_created ON orders (tenant_id, status, created_at DESC);
```

- `(a, b)` serves `WHERE a = ?`, `WHERE a = ? AND b > ?`, `ORDER BY a, b`. It does not
  efficiently serve `WHERE b = ?` alone (PG18 can sometimes "skip scan" a low-cardinality leading
  column, but do not design for it).
- Do not create `(a)` if `(a, b)` exists; the composite covers it.
- Put the most selective equality first only as a tie-breaker; matching query shapes matters more.

## Covering indexes (index-only scans)

`INCLUDE` adds payload columns to leaf pages so the query never touches the heap.

```sql
CREATE INDEX ix_orders_customer_inc ON orders (customer_id) INCLUDE (status, total_cents);

-- Can be an Index Only Scan:
SELECT status, total_cents FROM orders WHERE customer_id = $1;
```

Index-only scans need a recently vacuumed table (visibility map). If the plan shows
`Heap Fetches` high, autovacuum is behind on that table.

## Partial indexes

Index only the rows you query. Smaller, faster, cheaper to maintain.

```sql
-- 2% of jobs are pending; the worker only ever queries those
CREATE INDEX ix_jobs_pending ON jobs (run_at) WHERE status = 'pending';

-- Query must contain the same predicate (literally implied) to use it
SELECT id FROM jobs WHERE status = 'pending' AND run_at <= now() ORDER BY run_at LIMIT 10;
```

Pitfall: with a bound parameter (`status = $1`) the planner cannot prove the predicate for a
generic plan. Keep the partial predicate as a literal in the SQL.

## Expression indexes

The query must use the exact same expression.

```sql
CREATE INDEX ix_users_email_lower ON users (lower(email));
SELECT * FROM users WHERE lower(email) = lower($1);   -- uses it
SELECT * FROM users WHERE email ILIKE $1;             -- does not
```

Bad: wrapping the indexed column in a function or cast at query time.

```sql
WHERE date(created_at) = '2026-11-01'          -- cannot use an index on created_at
WHERE created_at >= '2026-11-01' AND created_at < '2026-11-02'   -- can
```

## GIN for jsonb, arrays, and text search

```sql
-- jsonb containment queries: jsonb_path_ops is smaller and faster but only supports @> (and jsonpath @? @@)
CREATE INDEX ix_events_payload ON events USING gin (payload jsonb_path_ops);
SELECT * FROM events WHERE payload @> '{"type": "signup"}';

-- Need key-existence (? ?| ?&)? Use the default opclass.
CREATE INDEX ix_events_payload_keys ON events USING gin (payload);

-- One hot key: a B-tree expression index beats GIN
CREATE INDEX ix_events_type ON events ((payload ->> 'type'));
SELECT * FROM events WHERE payload ->> 'type' = 'signup';

-- Substring / fuzzy search
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE INDEX ix_products_name_trgm ON products USING gin (name gin_trgm_ops);
SELECT * FROM products WHERE name ILIKE '%widget%';
```

GIN writes are slower (pending list); fine for read-heavy columns, measure on write-heavy ones.

## BRIN

```sql
CREATE INDEX ix_logs_created_brin ON logs USING brin (created_at);
```

Kilobytes instead of gigabytes. Only effective if rows were inserted in `created_at` order
(check `correlation` near 1 or -1 in `pg_stats`). Useless for randomly ordered columns.

## Reading EXPLAIN

```sql
EXPLAIN (ANALYZE, BUFFERS, SETTINGS)
SELECT ... ;
```

`ANALYZE` executes the query. For `UPDATE`/`DELETE`, wrap it: `BEGIN; EXPLAIN ANALYZE ...; ROLLBACK;`.

What to look for, top-down:

| Signal | Meaning | Typical fix |
|---|---|---|
| `Seq Scan` on a large table with few rows returned | No usable index | Index matching the predicate |
| `rows=10` estimated vs `actual rows=100000` | Bad statistics | `ANALYZE table`; `CREATE STATISTICS` for correlated columns; raise `default_statistics_target` for that column |
| `Rows Removed by Filter` large | Index narrows poorly | Add the filtered column to the index, or a partial index |
| `Sort Method: external merge Disk` | Sort spilled | Index providing the order, or more `work_mem` for that query |
| `Nested Loop` with large outer `loops=` | Inner side executed many times | Index on the inner join key; check estimates |
| `Heap Fetches` high on Index Only Scan | Visibility map stale | Vacuum tuning |
| `Buffers: shared read` >> `hit` | Cold cache / reading lots of pages | Smaller index, covering index, less data |

Each node shows `actual time=startup..total rows=N loops=L`; total time for the node is
`total x loops`. Find the node where time jumps, not the top line.

From SQLAlchemy, print the SQL your ORM produced and EXPLAIN it:

```python
stmt = select(Order).where(Order.tenant_id == 7, Order.status == "paid")
print(stmt.compile(engine, compile_kwargs={"literal_binds": True}))  # debugging only, never execute
```

## pg_stat_statements

```sql
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;  -- also add to shared_preload_libraries

SELECT calls,
       round(total_exec_time::numeric, 1) AS total_ms,
       round(mean_exec_time::numeric, 2)  AS mean_ms,
       rows,
       left(query, 120) AS query
FROM pg_stat_statements
ORDER BY total_exec_time DESC
LIMIT 20;
```

Optimize by total time: a 2 ms query called 5 million times beats a 3 s query called twice.

## Finding unused and duplicate indexes

```sql
-- Never scanned since stats reset (check on the primary AND replicas before dropping)
SELECT s.relname AS table, s.indexrelname AS index,
       pg_size_pretty(pg_relation_size(s.indexrelid)) AS size, s.idx_scan
FROM pg_stat_user_indexes s
JOIN pg_index i ON i.indexrelid = s.indexrelid
WHERE s.idx_scan = 0
  AND NOT i.indisunique          -- unique indexes enforce constraints; keep them
  AND NOT i.indisprimary
ORDER BY pg_relation_size(s.indexrelid) DESC;
```

Also drop indexes whose columns are a leading prefix of another index with the same predicate.
Drop with `DROP INDEX CONCURRENTLY`.

## Building indexes safely

- `CREATE INDEX` blocks writes for the whole build. On any table in production use
  `CREATE INDEX CONCURRENTLY` (cannot run inside a transaction block).
- A failed concurrent build leaves an `INVALID` index; find with
  `SELECT indexrelid::regclass FROM pg_index WHERE NOT indisvalid;`, drop it, retry.
- `REINDEX INDEX CONCURRENTLY` rebuilds bloated indexes online.

## Pitfalls

- Indexing low-cardinality booleans alone (`is_active`) rarely helps; use a partial index on the
  rare value instead.
- `OR` across different columns often defeats a composite index; rewrite as `UNION ALL` or rely on
  BitmapOr with separate indexes.
- Leading-wildcard `LIKE '%x'` cannot use B-tree; use trigram GIN.
- Implicit casts (`WHERE varchar_col = 123`, comparing `uuid` to `text`) can prevent index use.
- `OFFSET 100000` scans and discards 100k rows; use keyset pagination on an indexed sort key.
- Each extra index slows every INSERT/UPDATE on the table and disables HOT updates when an indexed
  column changes.

## Checklist

- [ ] The index matches a named query; EXPLAIN before/after recorded in the PR.
- [ ] Composite order: equality columns, then range/sort column.
- [ ] Partial-index predicates appear literally in the query.
- [ ] Every FK column is indexed.
- [ ] Built with `CONCURRENTLY` on live tables; no invalid indexes left behind.
- [ ] Unused/duplicate indexes reviewed periodically.

Sources:
- https://www.postgresql.org/docs/current/indexes.html
- https://www.postgresql.org/docs/current/indexes-multicolumn.html
- https://www.postgresql.org/docs/current/indexes-index-only-scans.html
- https://www.postgresql.org/docs/current/using-explain.html
- https://www.postgresql.org/docs/current/gin.html
- https://www.postgresql.org/docs/current/brin.html
- https://www.postgresql.org/docs/current/pgstatstatements.html
- https://www.postgresql.org/docs/current/sql-createindex.html
- https://www.postgresql.org/docs/current/pgtrgm.html
