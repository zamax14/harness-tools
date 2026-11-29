# SQLite and DuckDB: local apps and analytics

Two embedded databases, opposite strengths:

| | SQLite | DuckDB (2.x) |
|---|---|---|
| Workload | OLTP: many small reads/writes, point lookups | OLAP: scans, aggregations, joins over millions of rows |
| Storage | Row-oriented | Columnar, vectorized |
| Concurrency | Many readers, one writer at a time (WAL) | One process writes; reads Parquet/CSV in place |
| Typical use | CLI/desktop app state, small web apps, caches, tests of simple SQL | Notebooks, ETL, querying Parquet/CSV/Postgres, replacing pandas for big data |
| Avoid for | Multi-process heavy writes, network access | Concurrent transactional app backends |

## SQLite

### Connection settings (apply every connection)

SQLite defaults are conservative and some are surprising: foreign keys are **off** by default,
and the default journal mode makes readers and writers block each other.

```python
import sqlite3

def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=5.0, autocommit=False)  # Python 3.12+: autocommit param
    conn.execute("PRAGMA journal_mode = WAL")      # persistent; readers do not block the writer
    conn.execute("PRAGMA foreign_keys = ON")       # per connection; OFF by default
    conn.execute("PRAGMA busy_timeout = 5000")     # wait for locks instead of failing (ms)
    conn.execute("PRAGMA synchronous = NORMAL")    # safe with WAL, much faster than FULL
    return conn
```

SQLAlchemy: apply the per-connection pragmas in a `connect` event.

```python
from sqlalchemy import create_engine, event

engine = create_engine("sqlite:///app.db")

@event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_conn, _record):
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode = WAL")
    cur.execute("PRAGMA foreign_keys = ON")
    cur.execute("PRAGMA busy_timeout = 5000")
    cur.execute("PRAGMA synchronous = NORMAL")
    cur.close()
```

Async: `sqlite+aiosqlite:///app.db` (it runs sqlite3 in a thread). The same pragmas apply.

### STRICT tables

Without `STRICT`, SQLite accepts any value in any column ("type affinity"): `'abc'` in an INTEGER
column is stored silently. `STRICT` (SQLite 3.37+) rejects it.

```sql
CREATE TABLE tasks (
    id         INTEGER PRIMARY KEY,           -- alias for rowid
    title      TEXT    NOT NULL,
    done       INTEGER NOT NULL DEFAULT 0 CHECK (done IN (0, 1)),
    created_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
) STRICT;

INSERT INTO tasks (title, done) VALUES ('x', 'abc');
-- Error: cannot store TEXT value in INTEGER column tasks.done
```

STRICT allows only `INT, INTEGER, REAL, TEXT, BLOB, ANY`. Values that losslessly convert (the
integer `2` into a TEXT column) are still coerced.

### SQLite semantics to remember

- No native datetime, boolean, or decimal types. Store instants as ISO-8601 UTC text or Unix epoch
  integers, booleans as 0/1, money as integer cents.
- `ALTER TABLE` is limited (no drop constraint, limited alter column). Alembic needs
  "batch mode" (`render_as_batch=True` in `env.py`) to recreate tables.
- One writer at a time: keep write transactions short; long writes cause `database is locked`
  errors even with `busy_timeout`.
- Use `BEGIN IMMEDIATE` for read-then-write transactions to take the write lock up front and avoid
  upgrade deadlocks (`SQLITE_BUSY` on commit).
- Do not put the database file on a network filesystem (NFS/SMB): locking is unreliable.
- Backups: `conn.backup(dest_conn)` or `VACUUM INTO 'backup.db'`; never copy the file while open
  (the `-wal` file holds recent commits).
- `INSERT ... ON CONFLICT ... DO UPDATE` and `RETURNING` (3.35+) work like Postgres.

### When SQLite is enough

Single-server apps with modest write rates (hundreds of writes per second is fine with WAL),
desktop/CLI tools, per-user data, read-heavy sites, embedded caches. Move to Postgres when you need
multiple app servers writing, rich types (jsonb indexing, timestamptz, arrays), row-level locking,
or features like `LISTEN/NOTIFY` and roles.

Do not use SQLite to test code that targets Postgres: dialect differences (types, `ON CONFLICT`
targets, case sensitivity of `LIKE`, constraint enforcement, timezone handling) hide real bugs.

## DuckDB 2.x

DuckDB 2.0 (LTS, Oct 2026) requires Python 3.11+ and does not support free-threaded CPython builds.

### Querying files directly

```python
import duckdb

con = duckdb.connect()            # in-memory; duckdb.connect("analytics.duckdb") to persist

# Parquet / CSV / JSON, local or s3:// (httpfs extension), with globs
top = con.sql("""
    SELECT country, count(*) AS n, avg(amount) AS avg_amount
    FROM read_parquet('data/events/*.parquet', hive_partitioning = true)
    WHERE event_date >= DATE '2026-01-01'
    GROUP BY country
    ORDER BY n DESC
    LIMIT 10
""")
print(top)                         # pretty table
df = top.pl()                      # polars DataFrame
pdf = top.df()                     # pandas DataFrame

con.execute("COPY (SELECT * FROM 'raw.csv') TO 'clean.parquet' (FORMAT parquet, COMPRESSION zstd)")
```

- `read_csv('file.csv')` auto-detects delimiter, header, and types; pass `columns={...}` or
  `types={...}` when detection guesses wrong.
- Parquet gets projection and filter pushdown: select only needed columns; partition by common
  filters.

### polars / pandas / Arrow interop

DuckDB can scan in-scope DataFrames by variable name (replacement scans), zero-copy via Arrow.

```python
import polars as pl

orders = pl.read_parquet("orders.parquet")
result = con.sql("SELECT customer_id, sum(total) AS spent FROM orders GROUP BY 1").pl()
```

Prefer explicit registration in library code: `con.register("orders", orders)`.

### 2.0 API changes that break 1.x code (verified on duckdb 2.0.1)

| 1.x | 2.0 |
|---|---|
| `con.execute(q).pl()` / `.arrow()` / `.fetch_arrow_table()` | `con.sql(q).pl()`, `con.sql(q).to_arrow_table()` |
| `rel.fetchone()`, `rel.fetchmany()`, `rel.execute()` | Removed. Use `con.execute(q).fetchone()`, `rel.limit(1).fetchall()`, `rel.iter_rows()`, `rel.materialize()` |
| `con.sql("CREATE TABLE ...")` returned `None` | Returns a relation; use `con.execute()` for DDL/DML |
| Several threads sharing one connection waited | Raises `ResourceInUseException`; give each thread `con.cursor()` |
| Starting a query while a result is partially read worked | Raises until the result is consumed or `con.complete()`/`con.abort()` |
| Failed `execute()` in a transaction left it usable | Any failure aborts the transaction; `rollback()` required |
| Plain string in expression API meant a column | Means a value: use `col("x")` / `lit("x")` |
| Files from 2.0 open in 1.5 | Not by default; `config={"storage_compatibility_version": "v1.5.0"}` |

A relation is a lazy query: every fetch re-runs it. Materialize once if you reuse results.

### Parameters

```python
con.execute("SELECT * FROM orders WHERE total > ? AND country = ?", [100, "MX"]).fetchall()
con.sql("SELECT * FROM orders WHERE total > $min", params={"min": 100}).pl()
```

Never interpolate values into the SQL string (see safe-queries.md). File paths from user input are
also an injection vector (`read_csv('/etc/passwd')`); validate them and consider
`SET enable_external_access = false` for untrusted queries.

### Attaching Postgres and SQLite

```sql
INSTALL postgres; LOAD postgres;
ATTACH 'dbname=app host=localhost user=readonly' AS pg (TYPE postgres, READ_ONLY);
SELECT * FROM pg.public.orders WHERE created_at > now() - INTERVAL 7 DAY;

-- Export a Postgres table to Parquet for analytics
COPY pg.public.orders TO 'orders.parquet' (FORMAT parquet);

ATTACH 'app.db' AS lite (TYPE sqlite);
```

Use a read-only role for attached production databases; large scans still load the source DB.

### DuckDB pitfalls

- Not a concurrent OLTP database: one read-write process per database file. Multiple processes can
  open it `read_only=True`.
- Aggregates may return `DECIMAL`/`HUGEINT` (e.g. `sum` over integers); cast if consumers expect
  float/int.
- Memory: set `SET memory_limit = '4GB'` and `SET temp_directory = '...'` for large joins on small
  machines; DuckDB spills to disk.
- Pin the version in `pyproject.toml`; storage format and Python API changed in 2.0.

## Checklist

- [ ] SQLite connections set WAL, `foreign_keys=ON`, `busy_timeout`; tables are `STRICT`.
- [ ] SQLite not used to test Postgres-specific code.
- [ ] DuckDB code uses 2.0 APIs (`con.sql(...).pl()`, no `rel.fetchone()`), one cursor per thread.
- [ ] All values passed as parameters; user-supplied file paths validated.
- [ ] Analytics data stored as partitioned Parquet with zstd compression.

Sources:
- https://www.sqlite.org/pragma.html
- https://www.sqlite.org/wal.html
- https://www.sqlite.org/stricttables.html
- https://www.sqlite.org/lang_transaction.html
- https://www.sqlite.org/whentouse.html
- https://docs.python.org/3/library/sqlite3.html
- https://docs.sqlalchemy.org/en/21/dialects/sqlite.html
- https://duckdb.org/docs/2.0/clients/python/migration
- https://duckdb.org/docs/2.0/operations_manual/migration
- https://duckdb.org/2026/10/21/announcing-duckdb-200
- https://duckdb.org/docs/stable/data/parquet/overview
- https://duckdb.org/docs/stable/guides/python/polars
- https://duckdb.org/docs/stable/core_extensions/postgres
