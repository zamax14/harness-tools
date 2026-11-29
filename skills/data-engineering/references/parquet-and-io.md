# Parquet and I/O

## Format choice

| Use | Format |
|---|---|
| Between pipeline steps, lake storage, anything typed | Parquet (zstd) |
| Fast local scratch between processes, same machine | Arrow IPC / Feather |
| Human interchange, external partners | CSV (UTF-8, explicit schema documented) |
| Spatial vector data | GeoParquet (see `geopandas.md`); GeoPackage for GIS users |
| Analytical DB for one app | DuckDB file |
| Never | pickle (insecure, Python-version fragile), Excel as an intermediate |

## Writing Parquet well

```python
import polars as pl
df.write_parquet("orders.parquet", compression="zstd", compression_level=3, statistics=True,
                 row_group_size=128_000)

import pandas as pd
pdf.to_parquet("orders.parquet", engine="pyarrow", compression="zstd", index=False)
```

- Compression: `zstd` is the default choice, with good ratio and fast decode. `snappy` is fine
  when a reader needs it. Don't write uncompressed.
- Row groups: about 100k-1M rows or 64-512 MB. Readers skip row groups by min/max statistics, so
  sorting by the main filter column (date, tenant) before writing makes skipping effective.
- File size: aim for 100 MB to 1 GB per file. Thousands of tiny files (the "small files problem")
  kill scan performance and S3 costs. Compact them periodically.
- `index=False` in pandas, unless the index carries meaning. Then make it a column.
- Types: write real types such as `timestamp[us, UTC]`, `decimal(12,2)`, `int32` and
  dictionary-encoded strings. Strings holding dates or numbers defeat statistics and validation.
- Timestamps: store UTC with an explicit timezone. Note that pandas 3 defaults to `us`
  resolution, which round-trips cleanly through Parquet.

## Reading only what you need

```python
pl.scan_parquet("lake/orders/**/*.parquet", hive_partitioning=True) \
  .filter(pl.col("dt") >= pl.date(2026, 11, 1)) \
  .select("order_id", "shop", "total") \
  .collect()

pd.read_parquet("orders.parquet", columns=["order_id", "total"], filters=[("shop", "==", "gdl")])
```

```sql
SELECT order_id, total FROM read_parquet('lake/orders/**/*.parquet', hive_partitioning = true)
WHERE dt >= DATE '2026-11-01';
```

Projection pushdown (columns) and predicate pushdown (row groups, partitions) are the whole point
of Parquet. Always use the scan, filter, select, collect pattern.

## Partitioning (hive style)

```text
lake/orders/dt=2026-11-01/part-0.parquet
lake/orders/dt=2026-11-02/part-0.parquet
```

- Partition by the column you filter on most and that has low cardinality, usually a date (day
  or month) and sometimes a tenant or region. Aim for partitions of at least about 100 MB.
- Don't partition by high-cardinality columns (user_id, order_id). That gives millions of tiny
  files.
- The partition value lives in the path. Keep it as a typed column when you read
  (`hive_partitioning=True`), and don't duplicate it with a different value inside the file.
- Deterministic partition paths plus overwrite-per-partition gives idempotent pipelines (see
  `etl-design.md`).
- Table formats (Delta Lake, Apache Iceberg, DuckLake) add ACID commits, schema evolution, time
  travel and safe concurrent writes on top of Parquet. Use one when several writers touch the
  same table, or when you need atomic multi-file commits. Plain hive Parquet is fine for one
  writer per partition.

## Schema evolution

- Adding a nullable column is safe. Readers fill nulls for older files (polars needs
  `missing_columns="insert"` when scanning mixed files; DuckDB uses `union_by_name = true`).
- Renaming or retyping a column is a breaking change. Write a new column or a new dataset
  version, migrate readers, then drop the old one.
- Pin the expected schema in code and validate it on read (`validation.md`), so drift fails
  loudly at the boundary.

```python
EXPECTED = {"order_id": pl.String, "shop": pl.String, "total": pl.Decimal(12, 2), "dt": pl.Date}
got = dict(pl.scan_parquet(path).collect_schema())
missing = EXPECTED.keys() - got.keys()
wrong = {k: (got[k], v) for k, v in EXPECTED.items() if k in got and got[k] != v}
assert not missing and not wrong, f"schema drift: missing={missing} wrong={wrong}"
```

## CSV ingestion (the messy boundary)

```python
raw = pl.scan_csv(
    "in/orders_*.csv",
    schema_overrides={"zip": pl.String, "order_id": pl.String},   # keep leading zeros
    null_values=["", "NA", "N/A", "-"],
    encoding="utf8",
    include_file_paths="source_file",     # lineage
    try_parse_dates=False,                # parse explicitly below
).with_columns(placed_at=pl.col("placed_at").str.to_datetime("%d/%m/%Y %H:%M", strict=True))
```

- Declare the types of id-like columns as strings: ZIP codes, phone numbers, ids, codes.
  Inference turns `"00123"` into `123`.
- Know the encoding. Files from Excel in Latin America and Spain are often `cp1252`/`latin-1`.
  Decode explicitly and re-encode to UTF-8 once.
- Know the separator and the decimal mark. `;` with `,` decimals is common in es-MX and es-ES
  exports. In pandas use `sep=";", decimal=","`.
- Parse dates with an explicit format and `strict=True`. A day-first versus month-first mix-up is
  silent otherwise.
- Write a cleaned Parquet copy right after ingest. Downstream steps should never touch the CSV.

## Excel

```python
pl.read_excel("report.xlsx", sheet_name="Datos", engine="calamine")   # fast; needs fastexcel
pd.read_excel("report.xlsx", sheet_name="Datos", dtype={"clave": "string"}, engine="calamine")
```

Treat Excel as untrusted input. Merged cells, header rows not on row 1, formulas and formatted
numbers are all common. Pin `header=`/`skiprows=`, validate, and convert to Parquet.

## Cloud object storage

```python
pl.scan_parquet("s3://bucket/lake/orders/**/*.parquet", storage_options={"aws_region": "us-east-1"})
pd.read_parquet("s3://bucket/x.parquet")          # via fsspec/s3fs
```

```sql
CREATE SECRET (TYPE s3, PROVIDER credential_chain);
SELECT count(*) FROM 's3://bucket/lake/orders/**/*.parquet';
```

- Take credentials from the environment, instance role or credential chain. Never put them in
  code, notebooks or URLs.
- Writes to object storage are not atomic across files. Write to a temp prefix, then
  rename/commit, or use a table format, so readers never see half-written partitions.
- Listing millions of objects is slow and costly. Partition pruning by path avoids it.

## Atomic local writes

```python
import os, tempfile
from pathlib import Path

def atomic_write_parquet(df, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    os.close(fd)
    df.write_parquet(tmp)
    os.replace(tmp, path)        # atomic rename on the same filesystem
```

## Pitfalls

- Thousands of KB-sized files from per-row or per-minute writes. Batch them and compact.
- Partitioning by a high-cardinality key.
- Unsorted data, so row-group statistics never prune anything.
- Mixing timezone-naive and UTC timestamps across files of one dataset.
- Inferring CSV types, which loses leading zeros or turns ids into floats.
- Writing in place over the file a reader is scanning. Use temp then rename.

Sources:
- https://parquet.apache.org/docs/file-format/
- https://arrow.apache.org/docs/python/generated/pyarrow.parquet.write_table.html
- https://docs.pola.rs/user-guide/io/parquet/
- https://docs.pola.rs/user-guide/io/cloud-storage/
- https://duckdb.org/docs/stable/data/parquet/overview
- https://duckdb.org/docs/stable/data/partitioning/hive_partitioning
- https://pandas.pydata.org/docs/user_guide/io.html#parquet
