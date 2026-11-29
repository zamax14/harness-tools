# Data modeling

Design the schema around the facts the business records, not around screens or API payloads.
A good schema makes invalid states unrepresentable and the common queries obvious.

## Normalization: the working rules

You do not need to recite normal forms; apply these checks to every table.

| Form | Check | Smell that breaks it |
|---|---|---|
| 1NF | Every column holds one atomic value; no repeating groups | `tags text` with `"a,b,c"`, columns `phone1, phone2, phone3` |
| 2NF | Every non-key column depends on the whole key | In `order_items(order_id, product_id, product_name)`, `product_name` depends only on `product_id` |
| 3NF | No non-key column depends on another non-key column | `customers(zip, city)` where city is determined by zip |

Bad: repeating groups and a transitive dependency.

```sql
CREATE TABLE orders (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_email text,          -- duplicated per order, drifts when the customer changes it
    customer_name  text,
    product_ids    text,          -- "12,15,99": no FK, no index, no per-item quantity
    total          numeric
);
```

Good: each fact stored once, relationships enforced.

```sql
CREATE TABLE customers (
    id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email text NOT NULL UNIQUE,
    name  text NOT NULL
);

CREATE TABLE orders (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id bigint NOT NULL REFERENCES customers (id) ON DELETE RESTRICT,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_orders_customer_id ON orders (customer_id);

CREATE TABLE order_items (
    order_id         bigint  NOT NULL REFERENCES orders (id) ON DELETE CASCADE,
    product_id       bigint  NOT NULL REFERENCES products (id) ON DELETE RESTRICT,
    quantity         integer NOT NULL CHECK (quantity > 0),
    unit_price_cents bigint  NOT NULL CHECK (unit_price_cents >= 0),  -- price at purchase time
    PRIMARY KEY (order_id, product_id)
);
CREATE INDEX ix_order_items_product_id ON order_items (product_id);
```

Note `unit_price_cents` is not a 3NF violation: the price *at purchase time* is a distinct fact
from the product's current price. Historical snapshots are legitimate copies; caches are not.

## When to denormalize

Denormalize only when all three hold:

1. A specific, measured query is too slow after indexing (show the `EXPLAIN ANALYZE`).
2. The copy has one owner mechanism that keeps it correct.
3. You accept the write cost and the staleness window, and wrote it down.

Mechanisms, in order of preference:

| Mechanism | Staleness | Use for |
|---|---|---|
| Generated column (`GENERATED ALWAYS AS (...)`) | None | Derived values from the same row (`lower(email)`, `total = qty * price`) |
| Expression index | None | When you only need to *search* on the derived value |
| Trigger maintaining a counter/summary | None (same transaction) | `comments_count` on posts; beware hot-row contention |
| Materialized view + `REFRESH MATERIALIZED VIEW CONCURRENTLY` | Until refresh | Dashboards, reports; needs a unique index for CONCURRENTLY |
| Application double-write | Unbounded on bugs | Avoid; every code path must remember it |

Bad: counter updated by application code.

```python
post.comments_count += 1      # lost updates under concurrency; forgotten in the bulk-import path
session.add(Comment(post_id=post.id, body=body))
```

Good: atomic SQL increment in the same transaction (or a trigger).

```python
from sqlalchemy import update

await session.execute(
    update(Post).where(Post.id == post_id).values(comments_count=Post.comments_count + 1)
)
session.add(Comment(post_id=post_id, body=body))
```

## Keys

### Surrogate vs natural

Default to a surrogate PK and put a `UNIQUE` constraint on the natural key.
Natural keys change (emails, SKUs, national IDs get corrected) and cascading a PK change across
FKs is painful. Exception: pure junction tables use the composite of their FKs as the PK, and
code tables (`country_code char(2)`, ISO currencies) can use the stable code directly.

### bigint identity vs UUIDv7

| | `bigint GENERATED ALWAYS AS IDENTITY` | UUIDv7 |
|---|---|---|
| Size | 8 bytes | 16 bytes |
| Index locality | Sequential | Time-ordered, near-sequential |
| Generated where | Database only | Anywhere (client, offline, other services) |
| Enumerable/guessable | Yes (leaks volume) | No (but leaks creation time) |
| Merge across DBs | Collides | Safe |

- Never use UUIDv4 as the PK of a large, insert-heavy table: random keys scatter inserts across the
  B-tree, causing page splits, poor cache hit rate and WAL bloat. UUIDv7 fixes this.
- Postgres 18+ has `uuidv7()` natively; Python 3.14+ has `uuid.uuid7()`. On older Python use the
  `uuid-utils` package.
- Use `identity`, never `serial` (serial creates a loosely-owned sequence; identity is SQL-standard
  and `ALWAYS` blocks accidental manual inserts).

```python
import uuid
from sqlalchemy import text
from sqlalchemy.orm import Mapped, mapped_column

class Event(Base):
    __tablename__ = "events"
    # Client-side default so the ID is known before flush (useful for idempotency and logging).
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    # Or server-side on PG18+: server_default=text("uuidv7()")
```

Hybrid pattern: `bigint` internal PK for joins plus a `public_id uuid UNIQUE` exposed in URLs.
Use it when join performance matters and you must not leak sequential IDs.

## Naming conventions

- Tables: plural snake_case nouns (`users`, `order_items`). Pick one convention and never mix.
- Columns: snake_case; FKs `<singular>_id` (`customer_id`); booleans `is_`/`has_`; instants `_at`
  (`created_at`); dates `_on` or `_date`; money `_cents` (integer) or `numeric(12,2)` with currency.
- Never name columns with reserved words (`user`, `order`, `group`, `desc`), avoid quoting forever.
- Constraint and index names follow a fixed pattern (see constraints.md `naming_convention`):
  `pk_<table>`, `fk_<table>_<col>_<reftable>`, `uq_<table>_<col>`, `ck_<table>_<name>`,
  `ix_<table>_<col>`. Deterministic names make alembic diffs and `DROP CONSTRAINT` reliable.

## Standard columns

```sql
created_at timestamptz NOT NULL DEFAULT now(),
updated_at timestamptz NOT NULL DEFAULT now()   -- maintain with a trigger or ORM onupdate
```

`onupdate=func.now()` in SQLAlchemy only fires for ORM/Core updates issued through SQLAlchemy;
a trigger covers every writer. Choose the trigger if anything else writes to the table.

## Soft delete: trade-offs

`deleted_at timestamptz NULL` looks cheap but taxes every query forever:

- Every query must add `WHERE deleted_at IS NULL`; one forgotten filter leaks deleted data.
- `UNIQUE (email)` now blocks re-registration; you need a partial unique index.
- FKs still point at "deleted" rows; `ON DELETE CASCADE` never fires.
- Tables grow without bound; GDPR erasure still requires a real delete.

Default: hard delete, and copy the row to an `<table>_history`/audit table (trigger or app) if you
need recovery or audit. If you must soft delete:

```sql
ALTER TABLE users ADD COLUMN deleted_at timestamptz;
CREATE UNIQUE INDEX uq_users_email_active ON users (email) WHERE deleted_at IS NULL;
CREATE VIEW active_users AS SELECT * FROM users WHERE deleted_at IS NULL;
```

and make the app read from the view (or a global ORM criteria via `with_loader_criteria`).

## Enumerations

| Option | Add value | Remove/rename value | Notes |
|---|---|---|---|
| `text` + `CHECK (status IN (...))` | Migration replacing the CHECK | Same | Simple, portable; default |
| Lookup table + FK | `INSERT` | `UPDATE`/`DELETE` (FK guards usage) | Values carry metadata (label, sort order); editable without migrations |
| Postgres `ENUM` type | `ALTER TYPE ... ADD VALUE` | Cannot drop a value; rebuild the type | Compact (4 bytes); ordering by declaration |

```sql
-- Default
status text NOT NULL DEFAULT 'pending'
    CONSTRAINT ck_orders_status CHECK (status IN ('pending', 'paid', 'shipped', 'cancelled'))
```

In SQLAlchemy, `Enum(MyEnum, native_enum=False, create_constraint=True, length=20)` produces
the `varchar + CHECK` form; `native_enum=True` (the PG default) creates a PG `ENUM` type, which
alembic autogenerate handles poorly when values change.

## Money, quantities, and floats

- Money: `bigint` cents (or minor units) plus a `currency char(3)` column, or `numeric(19,4)`.
  Never `float`/`double precision`/`real`: binary floats cannot represent 0.10 exactly.
- Python side: `int` cents or `decimal.Decimal`, never `float`.

## Many-to-many and polymorphism

- Many-to-many: a junction table with a composite PK `(a_id, b_id)` and an index on `(b_id)`
  (the PK index already serves lookups by `a_id`). Add payload columns (role, created_at) freely.
- Avoid "polymorphic FK" (`target_type text, target_id bigint`): no FK possible. Prefer one nullable
  FK per target with `CHECK (num_nonnulls(post_id, photo_id) = 1)`, or one junction table per target.

## Modeling checklist

- [ ] Each table has a PK; natural keys have a `UNIQUE` constraint.
- [ ] No comma-separated lists or numbered column groups.
- [ ] Every FK has an explicit `ON DELETE` and an index on the referencing column.
- [ ] Every column that must have a value is `NOT NULL`; nullable columns have a meaning for NULL.
- [ ] Instants are `timestamptz`; money is integer minor units or `numeric`.
- [ ] Enumerations use CHECK or a lookup table unless PG `ENUM` is justified.
- [ ] Every denormalized value names its sync mechanism.
- [ ] Constraint and index names follow the project naming convention.

Sources:
- https://www.postgresql.org/docs/current/ddl-constraints.html
- https://www.postgresql.org/docs/current/ddl-generated-columns.html
- https://www.postgresql.org/docs/current/functions-uuid.html
- https://www.postgresql.org/docs/current/sql-createtable.html
- https://docs.python.org/3/library/uuid.html
- https://docs.sqlalchemy.org/en/21/core/type_basics.html
- https://wiki.postgresql.org/wiki/Don%27t_Do_This
