# PostgreSQL specifics

Current docs: PostgreSQL 19. Features below note the minimum version when it matters.

## Types: defaults

| Need | Use | Avoid | Why |
|---|---|---|---|
| Instant in time | `timestamptz` | `timestamp` | `timestamp` drops the offset; DST and multi-region bugs |
| Calendar date | `date` | `timestamptz` at midnight | Birthdays have no time zone |
| String | `text` | `varchar(n)`, `char(n)` | Same storage; `n` limits need migrations to change; `char` pads |
| Integer IDs | `bigint GENERATED ALWAYS AS IDENTITY` | `serial`, `int` | `int` overflows at 2.1B; serial is legacy |
| Opaque IDs | `uuid` (v7) | `text` UUIDs | 16 bytes vs 36+; v7 is index-friendly |
| Money | `bigint` minor units or `numeric(p,s)` | `money`, `float` | `money` is locale-dependent; floats are inexact |
| Boolean | `boolean` | `int` 0/1, `'Y'/'N'` | |
| Semi-structured | `jsonb` | `json`, `text` | `json` keeps text, cannot be indexed with GIN |
| Interval/range | `tstzrange`, `daterange`, `int8range` | two columns when overlap matters | Exclusion constraints, `&&` operator |
| IP addresses | `inet`, `cidr` | `text` | Containment operators, validation |

## timestamptz semantics

`timestamptz` stores a UTC instant; it does not store the zone. Input with an offset is converted;
output is rendered in the session `TimeZone`.

```sql
SET TIME ZONE 'UTC';                          -- set app roles to UTC: ALTER ROLE app SET timezone = 'UTC'
SELECT '2026-03-29 02:30:00+02'::timestamptz; -- 2026-03-29 00:30:00+00
SELECT now() AT TIME ZONE 'Europe/Madrid';    -- local wall time (returns timestamp without tz) for display
```

Python side: always aware datetimes.

```python
from datetime import UTC, datetime

datetime.now(UTC)        # good
datetime.utcnow()        # bad: naive, deprecated since 3.12
```

Store the user's IANA zone name (`'America/Mexico_City'`) in a separate `text` column when you need
local-time rules (e.g. "send at 9am local").

## text and length limits

```sql
-- Bad: limit changes require ALTER TYPE, and 255 is cargo cult
name varchar(255)
-- Good: unlimited type, explicit rule when the business has one
name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 200)
```

## JSONB: use and abuse

Use for: payloads you store and return whole, sparse user-defined attributes, event bodies,
external API snapshots. Do not use for: fields you filter, join, sort, or constrain on regularly;
those are columns.

Bad: a relational entity hidden in a blob.

```sql
CREATE TABLE orders (id bigint PRIMARY KEY, data jsonb);   -- customer_id, status, total all inside
-- No FK, no NOT NULL, no CHECK, every query parses JSON, stats are poor
```

Good: columns for the core, jsonb for the genuinely variable part.

```sql
CREATE TABLE orders (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id bigint NOT NULL REFERENCES customers (id),
    status      text NOT NULL,
    metadata    jsonb NOT NULL DEFAULT '{}'::jsonb
        CHECK (jsonb_typeof(metadata) = 'object')
);
```

Operators and indexing:

```sql
SELECT metadata ->> 'source' FROM orders;              -- text value
SELECT metadata -> 'utm' ->> 'campaign' FROM orders;   -- nested
SELECT * FROM orders WHERE metadata @> '{"source": "ads"}';   -- containment (GIN-indexable)
SELECT * FROM orders WHERE metadata ? 'coupon';                -- key exists (default GIN opclass)
SELECT * FROM orders WHERE metadata @? '$.items[*] ? (@.qty > 10)';  -- jsonpath

CREATE INDEX ix_orders_metadata ON orders USING gin (metadata jsonb_path_ops);  -- @>, @?, @@ only
CREATE INDEX ix_orders_source ON orders ((metadata ->> 'source'));              -- one hot key: B-tree
UPDATE orders SET metadata = jsonb_set(metadata, '{source}', '"email"') WHERE id = 1;
UPDATE orders SET metadata = metadata || '{"flag": true}' WHERE id = 1;          -- merge
```

Pitfalls: every update rewrites the whole jsonb value (large docs = write amplification and
TOAST churn); no per-key statistics, so the planner guesses selectivity; `->` returns jsonb while
`->>` returns text, so compare with the right type.

SQLAlchemy: `from sqlalchemy.dialects.postgresql import JSONB`; `Mapped[dict[str, Any]] =
mapped_column(JSONB)`. In-place mutation (`obj.metadata["k"] = v`) is not detected unless you wrap
with `MutableDict.as_mutable(JSONB)`; otherwise reassign a new dict.

## UUIDs

```sql
-- PG18+: native time-ordered UUIDv7
id uuid PRIMARY KEY DEFAULT uuidv7()
SELECT uuid_extract_timestamp(id) FROM events;   -- creation time from a v7 UUID
-- gen_random_uuid() is v4 (random): fine for tokens, bad for hot PK indexes
```

Python 3.14+: `uuid.uuid7()`. Generating in Python lets you know the ID before insert (idempotency,
logging, building related rows without a round trip). Note v7 IDs reveal creation time; do not use
them as secrets. Secrets/tokens: `secrets.token_urlsafe(32)`, never UUIDs.

## Identity and generated columns

```sql
id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY      -- rejects manual values unless OVERRIDING SYSTEM VALUE
id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY  -- allows manual values (data imports)

-- Generated columns: PG18+ default kind is VIRTUAL (computed on read, no storage).
-- STORED is needed to index it or reference user-defined functions.
total_cents bigint GENERATED ALWAYS AS (quantity * unit_price_cents) STORED,
email_domain text GENERATED ALWAYS AS (split_part(email, '@', 2)) VIRTUAL
```

After bulk loading with explicit IDs into an identity column, reset the sequence:
`SELECT setval(pg_get_serial_sequence('users', 'id'), max(id)) FROM users;`

## Upsert: INSERT ... ON CONFLICT

```sql
INSERT INTO product_prices (product_id, region, price_cents)
VALUES ($1, $2, $3)
ON CONFLICT (product_id, region)          -- needs a unique index/constraint on exactly these columns
DO UPDATE SET price_cents = EXCLUDED.price_cents, updated_at = now()
WHERE product_prices.price_cents IS DISTINCT FROM EXCLUDED.price_cents
RETURNING product_id, (xmax = 0) AS inserted;   -- xmax trick: true if inserted, false if updated

INSERT INTO webhooks_seen (event_id) VALUES ($1) ON CONFLICT DO NOTHING RETURNING event_id;
-- no row returned -> duplicate
```

- Upsert is atomic under concurrency, unlike SELECT-then-INSERT.
- `ON CONFLICT DO NOTHING` without a target also swallows conflicts on other unique constraints;
  name the target when you mean a specific one.
- `MERGE` (PG15+, `RETURNING` since PG17) is for multi-branch sync from a source table; for
  single-row upserts `ON CONFLICT` is simpler and race-safe.

## RETURNING

Get generated values without a second query: `INSERT ... RETURNING id, created_at`,
`UPDATE ... RETURNING *`, `DELETE ... RETURNING id`. PG18+ supports `RETURNING OLD.col, NEW.col`
to see both versions.

## CTEs and window functions

```sql
-- CTEs are inlined by the planner when referenced once (PG12+); force with MATERIALIZED if needed.
WITH recent AS (
    SELECT customer_id, sum(total_cents) AS spent
    FROM orders
    WHERE created_at >= now() - interval '30 days'
    GROUP BY customer_id
)
SELECT c.email, r.spent FROM recent r JOIN customers c ON c.id = r.customer_id
ORDER BY r.spent DESC LIMIT 10;

-- Latest order per customer (window function)
SELECT * FROM (
    SELECT o.*, row_number() OVER (PARTITION BY customer_id ORDER BY created_at DESC) AS rn
    FROM orders o
) t WHERE rn = 1;

-- Same, often faster with an index on (customer_id, created_at DESC)
SELECT DISTINCT ON (customer_id) * FROM orders ORDER BY customer_id, created_at DESC;

-- Running total
SELECT day, revenue, sum(revenue) OVER (ORDER BY day) AS cumulative FROM daily_revenue;

-- Recursive: tree of categories
WITH RECURSIVE tree AS (
    SELECT id, parent_id, name, 1 AS depth FROM categories WHERE parent_id IS NULL
    UNION ALL
    SELECT c.id, c.parent_id, c.name, t.depth + 1 FROM categories c JOIN tree t ON c.parent_id = t.id
)
SELECT * FROM tree;
```

## Keyset pagination

```sql
-- Bad for deep pages: scans and throws away 100000 rows
SELECT * FROM events ORDER BY created_at DESC, id DESC OFFSET 100000 LIMIT 50;

-- Good: index on (created_at DESC, id DESC); cursor = last row's (created_at, id)
SELECT * FROM events
WHERE (created_at, id) < ($1, $2)
ORDER BY created_at DESC, id DESC
LIMIT 50;
```

SQLAlchemy: `where(tuple_(Event.created_at, Event.id) < (c, i))`.

## LISTEN / NOTIFY

Lightweight pub/sub inside Postgres: cache invalidation, waking workers instead of polling.

```sql
NOTIFY jobs_ready, '42';               -- or SELECT pg_notify('jobs_ready', '42');
```

```python
import psycopg

async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
    await conn.execute("LISTEN jobs_ready")
    async for notify in conn.notifies():
        print(notify.channel, notify.payload)
```

Caveats: notifications are delivered only on commit and only to currently connected listeners
(no persistence, no replay); payload max ~8000 bytes; a dedicated connection per listener; does
not work through PgBouncer transaction mode. Keep the source of truth in a table; use NOTIFY only
as a wake-up signal.

## Row-level security (multi-tenant)

```sql
ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON documents
    USING (tenant_id = current_setting('app.tenant_id')::bigint);
```

The app sets `SET LOCAL app.tenant_id = '7'` (via `set_config('app.tenant_id', :t, true)`) at the
start of each transaction. Table owners and superusers bypass RLS unless `FORCE ROW LEVEL
SECURITY`; the app must connect as a non-owner role. Test the policy, do not just trust it.

## Operational defaults for app roles

```sql
ALTER ROLE app SET statement_timeout = '30s';
ALTER ROLE app SET idle_in_transaction_session_timeout = '60s';
ALTER ROLE app SET lock_timeout = '10s';
ALTER ROLE app SET timezone = 'UTC';
```

## Checklist

- [ ] No `timestamp` without tz for instants, no `varchar(255)` by habit, no `serial`, no `float` money.
- [ ] jsonb only for variable data; queried keys are columns or have expression indexes.
- [ ] Upserts use `ON CONFLICT` with an explicit conflict target.
- [ ] Generated values come back via `RETURNING`, not a second SELECT.
- [ ] Deep pagination is keyset-based.
- [ ] App role has statement, lock, and idle-in-transaction timeouts.

Sources:
- https://www.postgresql.org/docs/current/datatype.html
- https://www.postgresql.org/docs/current/datatype-datetime.html
- https://www.postgresql.org/docs/current/datatype-json.html
- https://www.postgresql.org/docs/current/functions-json.html
- https://www.postgresql.org/docs/current/functions-uuid.html
- https://www.postgresql.org/docs/current/ddl-generated-columns.html
- https://www.postgresql.org/docs/current/sql-insert.html
- https://www.postgresql.org/docs/current/queries-with.html
- https://www.postgresql.org/docs/current/tutorial-window.html
- https://www.postgresql.org/docs/current/sql-notify.html
- https://www.postgresql.org/docs/current/ddl-rowsecurity.html
- https://www.psycopg.org/psycopg3/docs/advanced/async.html
- https://docs.python.org/3/library/uuid.html
- https://wiki.postgresql.org/wiki/Don%27t_Do_This
