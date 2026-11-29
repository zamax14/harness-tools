# Safe query building

SQL injection is still a top vulnerability because string-built SQL keeps sneaking in through
"just this one dynamic filter". The rule: values are always bound parameters; identifiers come
only from an allowlist; SQL text is never assembled from user input.

## Values: always bind

Bad: f-string, `%`, `.format()`, or concatenation with any external value.

```python
email = request.query_params["email"]
await session.execute(text(f"SELECT * FROM users WHERE email = '{email}'"))
# email = "x' OR '1'='1" -> returns every user
cur.execute("SELECT * FROM users WHERE id = %s" % user_id)   # still string formatting
```

Good: let the driver send values separately from the SQL.

```python
from sqlalchemy import select, text

# ORM / Core: parameters are automatic
user = await session.scalar(select(User).where(User.email == email))

# Raw SQL: named bind parameters
row = (await session.execute(
    text("SELECT id, email FROM users WHERE email = :email"), {"email": email}
)).one_or_none()

# psycopg 3 directly: %s / %(name)s placeholders + params argument (not the % operator)
await cur.execute("SELECT * FROM users WHERE email = %s", (email,))
await cur.execute("SELECT * FROM users WHERE email = %(email)s", {"email": email})

# sqlite3 / duckdb
conn.execute("SELECT * FROM users WHERE email = ?", (email,))
```

Typed binds for `text()` when the driver needs the type (JSON, arrays, dates):

```python
from sqlalchemy import bindparam
from sqlalchemy.dialects.postgresql import JSONB

stmt = text("UPDATE docs SET meta = :meta WHERE id = :id").bindparams(
    bindparam("meta", type_=JSONB), bindparam("id")
)
await session.execute(stmt, {"meta": {"a": 1}, "id": 5})
```

## IN lists

```python
ids = [3, 7, 11]

# ORM / Core
rows = await session.scalars(select(User).where(User.id.in_(ids)))

# text(): expanding bind parameter renders (:ids_1, :ids_2, ...)
stmt = text("SELECT * FROM users WHERE id IN :ids").bindparams(bindparam("ids", expanding=True))
rows = await session.execute(stmt, {"ids": ids})

# psycopg / Postgres: one array parameter, stable SQL text (better for plan caching)
await cur.execute("SELECT * FROM users WHERE id = ANY(%s)", (ids,))
```

Bad: `f"WHERE id IN ({','.join(map(str, ids))})"` - injection if the list is not strictly ints,
and an empty list produces invalid SQL. `in_([])` in SQLAlchemy is handled correctly (always
false).

## LIKE / ILIKE: escape wildcards

Binding prevents injection but `%` and `_` in user input still act as wildcards (a search for `%`
matches everything and can force slow scans).

```python
def like_escape(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

stmt = select(Product).where(Product.name.ilike(f"%{like_escape(q)}%", escape="\\"))
```

The f-string here builds a *bound value*, not SQL text; that is fine. SQLAlchemy also offers
`Product.name.icontains(q, autoescape=True)`, which does the escaping for you.

## Identifiers: allowlist, then quote

Placeholders cannot stand in for table/column names or `ASC`/`DESC`. Never pass user input
through as an identifier. Map it from an allowlist of known columns.

Bad:

```python
sort = request.query_params["sort"]            # "name; DROP TABLE users--"
text(f"SELECT * FROM users ORDER BY {sort}")
```

Good (SQLAlchemy): map strings to column objects.

```python
SORTABLE = {"name": User.name, "created_at": User.created_at, "email": User.email}

def sorted_users(sort: str, desc: bool):
    column = SORTABLE.get(sort)
    if column is None:
        raise ValueError(f"unsupported sort field: {sort!r}")
    return select(User).order_by(column.desc() if desc else column.asc(), User.id)
```

Good (psycopg, dynamic SQL you must build as text): compose with `psycopg.sql`.

```python
from psycopg import sql

ALLOWED_TABLES = {"orders", "invoices"}

def count_rows(table: str) -> sql.Composed:
    if table not in ALLOWED_TABLES:
        raise ValueError(table)
    return sql.SQL("SELECT count(*) FROM {} WHERE tenant_id = %s").format(sql.Identifier(table))

await cur.execute(count_rows("orders"), (tenant_id,))
```

`sql.Identifier` quotes correctly (`"weird""name"`), `sql.Literal` renders a quoted literal (rarely
needed; prefer placeholders). For SQLAlchemy-level identifiers (e.g. reflected or computed names),
`table(name)` / `column(name)` constructs and `quoted_name(name, quote=True)` handle quoting; still
allowlist the source.

## Dynamic filters: compose expressions, not strings

Bad:

```python
where = "1=1"
if status: where += f" AND status = '{status}'"
if min_total: where += f" AND total >= {min_total}"
```

Good: build a list of SQLAlchemy expressions; each value stays a bound parameter.

```python
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Select, select

@dataclass(frozen=True)
class OrderFilter:
    status: str | None = None
    min_total: int | None = None
    created_after: datetime | None = None
    customer_ids: list[int] | None = None

def filtered_orders(f: OrderFilter) -> Select[Order]:   # 2.1 typing; 2.0: Select[tuple[Order]]
    conditions = []
    if f.status is not None:
        conditions.append(Order.status == f.status)
    if f.min_total is not None:
        conditions.append(Order.total_cents >= f.min_total)
    if f.created_after is not None:
        conditions.append(Order.created_at > f.created_after)
    if f.customer_ids:
        conditions.append(Order.customer_id.in_(f.customer_ids))
    return select(Order).where(*conditions).order_by(Order.created_at.desc())  # zero conditions is fine
```

Validate the filter object at the API boundary (pydantic) so types are enforced
before they reach SQL.

## Things that look safe but are not

| Pattern | Problem |
|---|---|
| `text(f"... LIMIT {limit}")` with `limit: int` from pydantic | Safe only if the type is truly enforced; bind it anyway (`LIMIT :limit`) |
| `stmt.compile(compile_kwargs={"literal_binds": True})` executed | Renders values into SQL; for debugging output only |
| `session.execute(text(user_supplied_sql))` "for admins" | Arbitrary SQL execution; give admins a read-only role and a separate tool |
| `ORDER BY` / column names from the request | Need an allowlist; placeholders cannot bind identifiers |
| JSON path from user input in `->` / `#>` operators | Bind the path as a parameter (`col[key]` in SQLAlchemy binds it) |
| `COPY ... FROM '/path'` / DuckDB `read_csv(user_path)` | File-system access; validate paths or disable external access |
| Second-order injection: value stored, later concatenated into SQL elsewhere | Same rule everywhere, including stored procedures (`EXECUTE format('%I', ...)` with `%I`/`%L`) |

In PL/pgSQL dynamic SQL use `format()` with `%I` (identifier) and `%L` (literal), or
`EXECUTE ... USING` for values:

```sql
EXECUTE format('SELECT count(*) FROM %I WHERE tenant_id = $1', tbl) INTO n USING p_tenant;
```

## Least privilege

Injection impact is bounded by the role the app connects as.

```sql
CREATE ROLE app_rw LOGIN PASSWORD '...';
GRANT CONNECT ON DATABASE app TO app_rw;
GRANT USAGE ON SCHEMA public TO app_rw;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO app_rw;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO app_rw;
ALTER DEFAULT PRIVILEGES FOR ROLE migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app_rw;

CREATE ROLE app_ro LOGIN PASSWORD '...';   -- analytics, reporting, LLM/agent tools
GRANT SELECT ON ALL TABLES IN SCHEMA public TO app_ro;
ALTER ROLE app_ro SET default_transaction_read_only = on;
```

- The app role does not own tables and cannot run DDL; migrations run as a separate `migrator` role.
- Never connect the app as a superuser or the database owner (owners also bypass RLS).
- Tools that let an LLM or user run SQL get the read-only role, a `statement_timeout`, and row
  limits.
- Secrets come from the environment/secret manager, never from code or committed config.

## Checklist

- [ ] No f-strings, `%`, `.format()`, or `+` building SQL text with external data (grep for
      `text(f"`, `execute(f"`, `% (` near SQL).
- [ ] Identifiers (tables, columns, sort keys) come from an allowlist mapping.
- [ ] `LIKE` inputs are escaped (`autoescape=True` or explicit `escape=`).
- [ ] IN lists use `in_()`, expanding binds, or `= ANY(array)`.
- [ ] `literal_binds` used only for printing.
- [ ] App role has DML only; read-only role for reporting/agents; migrations use a separate role.

Sources:
- https://docs.sqlalchemy.org/en/21/core/sqlelement.html#sqlalchemy.sql.expression.text
- https://docs.sqlalchemy.org/en/21/core/sqlelement.html#sqlalchemy.sql.expression.bindparam
- https://docs.sqlalchemy.org/en/21/core/sqlelement.html#sqlalchemy.sql.expression.ColumnOperators.icontains
- https://www.psycopg.org/psycopg3/docs/basic/params.html
- https://www.psycopg.org/psycopg3/docs/api/sql.html
- https://www.postgresql.org/docs/current/plpgsql-statements.html#PLPGSQL-STATEMENTS-EXECUTING-DYN
- https://www.postgresql.org/docs/current/sql-grant.html
- https://www.postgresql.org/docs/current/ddl-priv.html
- https://cheatsheetseries.owasp.org/cheatsheets/SQL_Injection_Prevention_Cheat_Sheet.html
