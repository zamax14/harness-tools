# Constraints: put invariants in the database

Application validation is for good error messages. Database constraints are for correctness.
Only the database sees every writer (other services, scripts, migrations, psql sessions) and
every concurrent transaction.

## Why app-only checks fail

Bad: check-then-insert race.

```python
# Two requests run this at the same time; both see "no user", both insert.
existing = await session.scalar(select(User).where(User.email == email))
if existing:
    raise EmailTaken()
session.add(User(email=email))
await session.commit()
```

Good: let the unique constraint decide, translate the error.

```python
from sqlalchemy.exc import IntegrityError

session.add(User(email=email))
try:
    await session.commit()
except IntegrityError as exc:
    await session.rollback()
    # psycopg 3 exposes the SQLSTATE and constraint name on the original exception.
    if getattr(exc.orig, "sqlstate", None) == "23505":
        raise EmailTaken() from exc
    raise
```

Or, when a duplicate is not an error, `INSERT ... ON CONFLICT DO NOTHING` (see postgres.md).

SQLSTATE codes worth mapping: `23505` unique_violation, `23503` foreign_key_violation,
`23502` not_null_violation, `23514` check_violation, `23P01` exclusion_violation.

## NOT NULL

Default every column to `NOT NULL`. A nullable column must have a documented meaning for NULL
("not yet shipped"), not "we did not think about it". NULL breaks `=` comparisons
(`NULL = NULL` is NULL), `NOT IN` with a NULL in the list returns no rows, and aggregates skip it.

```sql
-- Bad: returns zero rows if any banned_user_id is NULL
SELECT * FROM users WHERE id NOT IN (SELECT banned_user_id FROM bans);
-- Good
SELECT * FROM users u WHERE NOT EXISTS (SELECT 1 FROM bans b WHERE b.banned_user_id = u.id);
```

In SQLAlchemy 2.x, nullability follows the annotation: `Mapped[str]` is NOT NULL,
`Mapped[str | None]` is nullable. Do not override it with `nullable=` unless you mean it.

## CHECK

Use CHECK for row-local rules: ranges, enumerations, cross-column consistency.

```sql
ALTER TABLE bookings ADD CONSTRAINT ck_bookings_dates CHECK (ends_at > starts_at);
ALTER TABLE products ADD CONSTRAINT ck_products_price CHECK (price_cents >= 0);
ALTER TABLE payments ADD CONSTRAINT ck_payments_one_target
    CHECK (num_nonnulls(order_id, invoice_id) = 1);
ALTER TABLE users ADD CONSTRAINT ck_users_email_lower CHECK (email = lower(email));
```

Limits: CHECK cannot query other rows or tables. Do not fake that with a function inside CHECK;
use a FK, an exclusion constraint, or a trigger.

## UNIQUE

```sql
-- Plain
ALTER TABLE users ADD CONSTRAINT uq_users_email UNIQUE (email);

-- Case-insensitive uniqueness: unique expression index (constraints cannot hold expressions)
CREATE UNIQUE INDEX uq_users_email_lower ON users (lower(email));

-- Partial: unique among active rows only (soft delete, "one default address per user")
CREATE UNIQUE INDEX uq_addresses_default ON addresses (user_id) WHERE is_default;

-- NULLs: by default NULLs are distinct, so (tenant_id, NULL) can repeat.
-- PG15+: treat NULLs as equal.
ALTER TABLE settings ADD CONSTRAINT uq_settings_scope
    UNIQUE NULLS NOT DISTINCT (tenant_id, user_id, key);
```

Pitfall: `UNIQUE (a, b)` with nullable `b` silently allows duplicates when `b` is NULL. Either
make `b` NOT NULL, use `NULLS NOT DISTINCT`, or add a partial index `WHERE b IS NULL` on `(a)`.

SQLAlchemy:

```python
from sqlalchemy import Index, UniqueConstraint, func, text

class Address(Base):
    __tablename__ = "addresses"
    __table_args__ = (
        Index("uq_addresses_default", "user_id", unique=True,
              postgresql_where=text("is_default")),
    )

class Setting(Base):
    __tablename__ = "settings"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", "key", postgresql_nulls_not_distinct=True),
    )

# Expression indexes reference mapped columns, so declare them after the class body.
Index("uq_settings_key_lower", Setting.tenant_id, func.lower(Setting.key), unique=True)
```

## Foreign keys

Always declare them. Always choose `ON DELETE` deliberately:

| Action | Meaning | Use for |
|---|---|---|
| `RESTRICT` / `NO ACTION` (default) | Refuse to delete a referenced parent | Business entities (customers with orders) |
| `CASCADE` | Delete children with the parent | Owned parts (order_items of an order, a user's sessions) |
| `SET NULL` | Clear the reference | Optional links (`assigned_to` when the employee leaves) |
| `SET DEFAULT` | Reset to default | Rare |

- Postgres does not index the referencing column. Without an index, deleting a parent scans the
  child table and locks hard. Index every FK column (or make it the leading column of an index).
- `NO ACTION` can be deferred; `RESTRICT` cannot. Prefer `NO ACTION` if you may defer.
- In SQLAlchemy, `ondelete="CASCADE"` on `ForeignKey` is the DB rule. `cascade="all, delete-orphan"`
  on `relationship` is the ORM rule. For DB-level cascade also set `passive_deletes=True` so the ORM
  does not load children just to delete them.

```python
class OrderItem(Base):
    __tablename__ = "order_items"
    order_id: Mapped[int] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), primary_key=True
    )

class Order(Base):
    __tablename__ = "orders"
    items: Mapped[list["OrderItem"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, lazy="raise"
    )
```

## Deferrable constraints

By default constraints are checked per statement. `DEFERRABLE INITIALLY DEFERRED` checks at commit,
which you need for cyclic FKs or reordering unique positions in one transaction.

```sql
ALTER TABLE playlist_items ADD CONSTRAINT uq_playlist_position
    UNIQUE (playlist_id, position) DEFERRABLE INITIALLY IMMEDIATE;

BEGIN;
SET CONSTRAINTS uq_playlist_position DEFERRED;
UPDATE playlist_items SET position = position + 1 WHERE playlist_id = 7;  -- temporary dupes OK
COMMIT;  -- checked here
```

Deferrable unique constraints cannot be used as `ON CONFLICT` arbiters. Use them only where needed.

## Exclusion constraints and temporal keys

"No two bookings for the same room overlap" cannot be a UNIQUE or CHECK. Use EXCLUDE:

```sql
CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE room_bookings (
    id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    room_id bigint NOT NULL REFERENCES rooms (id),
    during  tstzrange NOT NULL,
    CONSTRAINT ex_room_bookings_overlap
        EXCLUDE USING gist (room_id WITH =, during WITH &&)
);
```

PG18+ also supports temporal keys: `UNIQUE (room_id, during WITHOUT OVERLAPS)`, which is enforced
the same way (needs `btree_gist` for non-range columns).

## Constraints on existing big tables

Adding a constraint validates every row under a strong lock. On live tables:

```sql
ALTER TABLE orders ADD CONSTRAINT ck_orders_total CHECK (total_cents >= 0) NOT VALID;  -- fast
ALTER TABLE orders VALIDATE CONSTRAINT ck_orders_total;  -- scans, but allows reads and writes

-- NOT NULL on a big table: add a validated CHECK first, then SET NOT NULL uses it (no rescan).
ALTER TABLE orders ADD CONSTRAINT ck_orders_customer_nn CHECK (customer_id IS NOT NULL) NOT VALID;
ALTER TABLE orders VALIDATE CONSTRAINT ck_orders_customer_nn;
ALTER TABLE orders ALTER COLUMN customer_id SET NOT NULL;
ALTER TABLE orders DROP CONSTRAINT ck_orders_customer_nn;

-- UNIQUE on a big table: build the index concurrently, then attach it.
CREATE UNIQUE INDEX CONCURRENTLY uq_users_email ON users (email);
ALTER TABLE users ADD CONSTRAINT uq_users_email UNIQUE USING INDEX uq_users_email;
```

See migrations.md for running these from alembic.

## SQLAlchemy naming_convention (required for alembic)

Without it, constraints get server-generated names (`users_email_key`) that differ between
databases, so alembic cannot drop or diff them reliably, and unnamed CHECK constraints fail to drop.

```python
from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
```

- `ck` needs a name on each CHECK: `CheckConstraint("price_cents >= 0", name="price_nonneg")`
  renders `ck_products_price_nonneg`.
- Set the convention before the first migration. Adding it later means renaming existing
  constraints in a migration.
- Postgres truncates identifiers at 63 bytes; keep table/column names short enough that generated
  names stay unique.

## Checklist

- [ ] Every invariant that can be a constraint is one (NOT NULL, CHECK, UNIQUE, FK, EXCLUDE).
- [ ] Nullable columns inside UNIQUE are handled (NOT NULL, `NULLS NOT DISTINCT`, or partial index).
- [ ] Every FK has an explicit `ON DELETE` and an index on the referencing column.
- [ ] `IntegrityError` is translated by SQLSTATE/constraint name, not by string-matching messages.
- [ ] New constraints on big tables use `NOT VALID` + `VALIDATE` or `CONCURRENTLY` + `USING INDEX`.
- [ ] `MetaData(naming_convention=...)` is set and every CHECK has a name.

Sources:
- https://www.postgresql.org/docs/current/ddl-constraints.html
- https://www.postgresql.org/docs/current/sql-createtable.html
- https://www.postgresql.org/docs/current/sql-altertable.html
- https://www.postgresql.org/docs/current/errcodes-appendix.html
- https://docs.sqlalchemy.org/en/21/core/constraints.html
- https://docs.sqlalchemy.org/en/21/orm/cascades.html
- https://alembic.sqlalchemy.org/en/latest/naming.html
