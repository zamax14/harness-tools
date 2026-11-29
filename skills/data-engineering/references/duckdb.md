# DuckDB from Python (2.0)

Verified on DuckDB 2.0.1 (LTS, supported until at least Oct 2027), Python >= 3.11. The snippets
were executed. DuckDB 2.0 changed the Python API and the storage format. See "2.0 changes" before
copying older code.

## When DuckDB

- SQL-shaped work over files: joins, aggregations and window functions over Parquet, CSV or JSON,
  locally or on S3/GCS. No load step is needed.
- Data larger than RAM. It spills to disk, so set `memory_limit`.
- A local analytical database file (`.duckdb`) for one writer process.
- Glue between engines. It queries pandas, polars and Arrow objects by variable name with zero
  copy.

Not for: many concurrent writers or OLTP. Use Postgres there and attach it if you need analytics
over it.

## Connections

```python
import duckdb

con = duckdb.connect("warehouse.duckdb")        # file DB; duckdb.connect() for in-memory
con.execute("SET memory_limit = '8GB'")
con.execute("SET threads = 8")
con.execute("SET temp_directory = '/tmp/duckdb_spill'")
```

- Use one explicit connection per process or job, and pass it around. Avoid the global
  `duckdb.sql()` default connection in library code.
- Threads: give each thread its own `con.cursor()`. In 2.0, a connection that is busy in another
  thread raises `ResourceInUseException` instead of waiting.
- One process writes to a file DB at a time. Readers in other processes need `read_only=True`.

## Querying files

```python
con.sql("DESCRIBE SELECT * FROM 'lake/orders/*.parquet'")       # schema without reading data
con.sql("SUMMARIZE SELECT * FROM 'lake/orders/*.parquet'")      # quick profile: min/max/nulls/approx unique

monthly = con.sql("""
    SELECT shop, date_trunc('month', placed_at) AS month, sum(qty * unit_price) AS revenue
    FROM read_parquet('lake/orders/**/*.parquet', hive_partitioning = true)
    WHERE dt >= DATE '2026-01-01'               -- partition pruning on hive column
    GROUP BY ALL
    ORDER BY ALL
""").pl()                                        # .df() for pandas, .to_arrow_table() for Arrow

raw = con.sql("""
    SELECT * FROM read_csv('in/*.csv',
        header = true,
        columns = {'order_id': 'VARCHAR', 'zip': 'VARCHAR', 'qty': 'INTEGER', 'placed_at': 'TIMESTAMP'},
        filename = true)                         -- adds source file column for lineage
""")
```

- Give CSV column types explicitly with `columns = {...}` or `types = {...}` for production.
  Sniffing is for exploration only.
- Useful SQL extensions: `GROUP BY ALL`, `ORDER BY ALL`, `SELECT * EXCLUDE (col)`,
  `SELECT * REPLACE (expr AS col)`, `QUALIFY`, `FROM tbl` without `SELECT`, `PIVOT`/`UNPIVOT`,
  `ASOF JOIN`, `COLUMNS('regex')`.

```sql
-- Latest version of each row (dedupe), no subquery needed
SELECT * FROM 'orders.parquet'
QUALIFY row_number() OVER (PARTITION BY order_id ORDER BY updated_at DESC) = 1;
```

## Querying DataFrames

```python
import polars as pl
orders = pl.read_parquet("orders.parquet")
top = con.sql("SELECT shop, sum(total) AS revenue FROM orders GROUP BY ALL").pl()   # replacement scan by variable name
con.register("orders_view", orders)              # explicit name: clearer in library code
```

Use `register` in functions, where the variable name is not obvious or is shadowed.

## Relations vs execute (2.0 semantics)

| You want | Use |
|---|---|
| A query result as a DataFrame or Arrow | `con.sql(q).pl()` / `.df()` / `.to_arrow_table()` / `.to_arrow_reader(batch_size=...)` |
| DDL/DML (`CREATE`, `INSERT`, `COPY`, `SET`) | `con.execute(q, params)` |
| Parameterized query returning rows | `con.execute(q, params).fetchall()` |
| Compose queries in Python | Relation API: `con.sql("FROM t").filter("x > 1").project("a, b").order("a")` |
| Reuse an expensive result several times | `rel.materialize()`, or `CREATE TEMP TABLE ... AS` |

- Relations are lazy and keep no result. Each `.pl()` or print reruns the query.
- `con.execute(...)` leaves an open result. Fetch it fully, or call `con.complete()` or
  `con.abort()`, before running other work on the same connection, or you get a
  `ResourceInUseException`. `fetchone()` does not finish it.
- Parameters: use `?` positional (`con.execute(q, [a, b])`) or `$name` (`con.execute(q, {"name": v})`).
  Never f-string user values into SQL. You can bind a list of file paths:
  `read_parquet(?)` with `[paths]`.

## Writing

```python
# Single file
con.execute("COPY (SELECT * FROM clean) TO 'out/orders.parquet' (FORMAT parquet, COMPRESSION zstd)")

# Hive-partitioned dataset
con.execute("""
    COPY (SELECT *, CAST(placed_at AS DATE) AS dt FROM clean)
    TO 'lake/orders' (FORMAT parquet, PARTITION_BY (dt), OVERWRITE_OR_IGNORE, COMPRESSION zstd)
""")

# Idempotent rewrite of one partition: write exactly that partition's path.
# COPY's target can't be a bound parameter; `day` must be a validated date object, never raw input.
day = date.fromisoformat(day_str).isoformat()
con.execute(f"COPY (SELECT * FROM clean WHERE dt = ?) TO 'lake/orders/dt={day}/part-0.parquet' (FORMAT parquet)", [day])
```

| COPY option | Effect |
|---|---|
| (none) on an existing dir | Error |
| `OVERWRITE_OR_IGNORE` | Writes into existing dirs; same-named files are replaced, others are kept (stale files can linger) |
| `OVERWRITE` | Deletes the whole target directory first. Dangerous with a shared root |

For partition-level idempotency, write each partition to a deterministic file name (see above),
or delete that partition's directory first. Don't rely on `OVERWRITE` against a root holding
other partitions.

Relation writers: `rel.write_parquet(path)`. In 2.0, `overwrite=False` raises if the file exists,
and omitting the argument replaces it.

## Tables, upserts, MERGE

```python
con.execute("""CREATE TABLE IF NOT EXISTS orders (
    order_id BIGINT PRIMARY KEY, shop VARCHAR, total DECIMAL(12,2), updated_at TIMESTAMP)""")

con.execute("INSERT OR REPLACE INTO orders SELECT * FROM staging")   # upsert on PK

con.execute("""
    MERGE INTO orders AS t
    USING staging AS s ON t.order_id = s.order_id
    WHEN MATCHED AND s.updated_at > t.updated_at THEN UPDATE SET total = s.total, updated_at = s.updated_at
    WHEN NOT MATCHED THEN INSERT VALUES (s.order_id, s.shop, s.total, s.updated_at)
""")
```

Deduplicate the source first (`QUALIFY row_number() ... = 1`). In 2.0, MERGE errors if one target
row matches several source rows for update or delete.

## Cloud storage and other databases

```sql
INSTALL httpfs; LOAD httpfs;                                -- autoloaded on s3:// in most builds
CREATE SECRET (TYPE s3, PROVIDER credential_chain);         -- env/instance credentials, no keys in SQL
SELECT count(*) FROM 's3://bucket/lake/orders/**/*.parquet';

INSTALL postgres; LOAD postgres;
ATTACH 'dbname=app host=db user=ro' AS pg (TYPE postgres, READ_ONLY);
SELECT * FROM pg.public.customers LIMIT 10;
```

In 2.0, credentials in URL query params (`s3://...?s3_access_key_id=`) are disabled. Use secrets.

## Spatial and vectors (extensions)

- `INSTALL spatial; LOAD spatial;` gives `ST_Read`, `ST_Intersects`, `ST_Transform` and the
  `GEOMETRY` type. Use it for big spatial joins that geopandas struggles with (see `geopandas.md`).
- `INSTALL vss; LOAD vss;` gives HNSW vector indexes for small embedding search (see `llm-apps`).

## 2.0 changes that break older code

| 1.x | 2.0 |
|---|---|
| `con.execute(q).fetch_arrow_table()` / `.arrow()` / `.pl()` | `con.sql(q).to_arrow_table()` / `.to_arrow_reader()` / `.pl()` |
| `rel.fetchone()`, `rel.fetchmany()`, `rel.execute()` | `con.execute(q).fetchone()`, `rel.iter_rows()`, `rel.materialize()` |
| `con.sql("CREATE ...")` returned None | Use `con.execute` for DDL/DML |
| Open results replaced silently | Finish with fetch or `con.complete()` / `con.abort()` |
| Shared connection across threads waits | Raises; use `con.cursor()` per thread |
| Lambdas `x -> x + 1` | `lambda x: x + 1` (single arrow removed in 2.1) |
| Error inside a transaction allowed continuing | Any error aborts the transaction |
| `1 // 0` gives NULL | Raises; use `TRY(1 // 0)` |
| `'abc' ~ 'b'` full match (false) | Partial match (true) |
| Untyped `NULL AS x` became INTEGER | Stays type NULL; cast `NULL::VARCHAR` |
| Relation `update(set={"a": "x"})`, string meant a column | Use `col("x")` / `lit("x")` |
| Arrow batch size 1,000,000 | 131,072 default |
| 2.0 DB files readable by 1.x | Not readable; set `storage_compatibility_version` if 1.x readers remain |

Parquet files are unaffected by the storage-format change. Only `.duckdb` database files are.

## Pitfalls

- Sniffed CSV types change from day to day. Declare them.
- Building SQL with f-strings from user or config values is an injection risk. Bind parameters
  instead (paths included).
- Leaving `execute()` results open on a shared connection.
- Using one `.duckdb` file as a multi-writer database.
- Running `OVERWRITE` against a lake root, which deletes every partition.
- Calling `.pl()` repeatedly on a heavy relation recomputes it each time. Materialize it once.

Sources:
- https://duckdb.org/2026/10/21/announcing-duckdb-200
- https://duckdb.org/docs/2.0/operations_manual/migration.html
- https://duckdb.org/docs/2.0/clients/python/migration.html
- https://duckdb.org/docs/stable/sql/statements/copy
- https://duckdb.org/docs/stable/sql/statements/merge_into
- https://duckdb.org/docs/stable/configuration/secrets_manager
- https://pypi.org/project/duckdb/
