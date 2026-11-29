---
description: Python data engineering - pandas 3 vs polars 2 vs DuckDB 2 choice and idioms, Parquet I/O, validation with pandera/pydantic, idempotent incremental ETL/ELT and partitioning, Airflow 3 TaskFlow, geopandas (CRS, spatial joins), notebooks vs modules. Use when writing dataframe code, pipelines, DAGs, data checks or geo processing.
---

# Data engineering (Python)

Versions verified Nov 2026: pandas 3.1, polars 2.2, DuckDB 2.0.1 (LTS), pyarrow 26,
Airflow 3.4 (`airflow.sdk`), pandera 0.36, geopandas 1.2. All need Python >= 3.11.
Several have major-version breaks that old code and old training data miss. Check the version
notes in each reference before you copy older snippets.

## Core rules

- Vectorize. Never `iterrows`, `itertuples`-with-logic, `apply(axis=1)` or Python loops over rows
  for transformations. Use column expressions, `np.where`/`np.select`, `merge`, `groupby`, or SQL.
- Write chained transformations: `df.pipe(...).assign(...).query(...)` in pandas,
  `with_columns`/`filter`/`group_by` in polars. Don't use dozens of reassignments of `df`.
- Declare dtypes at the read boundary (`dtype=`/`schema=`/`schema_overrides=`), parse dates
  explicitly, and validate the schema before transforming. Inference changes when the data does.
- pandas 3: Copy-on-Write is always on. Assign with `df.loc[mask, "col"] = v`, never chained
  `df[mask]["col"] = v`, which silently does nothing. Drop defensive `.copy()`.
- polars: scan, don't read. Use `pl.scan_parquet(...)` + lazy expressions + `.collect()` (the
  streaming engine is the default in 2.x). Row order is not guaranteed after `group_by`/joins
  unless you sort or pass `maintain_order`.
- Use Parquet (zstd, with a typed schema) for anything that leaves the process. CSV is only for
  human interchange. Never use pickle as a storage format.
- Make every pipeline step idempotent. It rewrites a deterministic partition, keyed by the
  logical date or batch id, or upserts by key. A re-run must never duplicate rows.
- Load incrementally with a high-watermark or by partition, and support a full backfill
  through the same code path.
- Keep Airflow DAG files cheap to parse: no DB/API calls, no heavy imports and no
  `Variable.get` at top level. Use `data_interval_start`, never `datetime.now()`, inside tasks.
  XCom carries paths and ids, not data.
- geopandas: always know the CRS. Use `to_crs` (reproject) rather than `set_crs` (label only),
  and compute distances and areas in a projected CRS (`estimate_utm_crs()`), never in EPSG:4326
  degrees.
- Notebooks are for exploration. Logic that runs twice moves into a module with tests, and the
  notebook imports it.
- Pin the environment (`uv.lock`), seed randomness, and record input versions and row counts.

## Which engine

| Situation | Default | Why |
|---|---|---|
| Fits in memory, ecosystem needs (sklearn, statsmodels, plotting, geopandas) | pandas 3 + pyarrow | Library interop |
| New pipeline code, medium-large data, performance matters | polars (lazy) | Fast, multi-threaded, strict types, streaming |
| SQL-shaped work: joins/aggregations over files, larger-than-RAM, ad hoc queries on Parquet/CSV/S3 | DuckDB | Out-of-core SQL engine, zero-copy with Arrow/polars/pandas |
| Shared, concurrent, transactional data | Postgres/warehouse, not files | ACID, many writers |
| Spatial vector data | geopandas (or DuckDB `spatial` for big joins) | CRS-aware geometry ops |
| More than one machine needed | Spark/warehouse (BigQuery, Snowflake) | Only after DuckDB/polars on one big box fails |

Mixing engines is fine. DuckDB queries polars/pandas frames by variable name, and `.pl()`/`.df()`
convert results back through Arrow.

| Validation need | Tool |
|---|---|
| DataFrame columns, dtypes, ranges, uniqueness | pandera (`pandera.pandas` / `pandera.polars`) |
| Records at API/config/file boundaries (JSON, rows from an API) | pydantic v2 models |
| SQL-level invariants in the warehouse | constraints + DuckDB/SQL assertion queries (or dbt tests) |

## References

- `${CLAUDE_SKILL_DIR}/references/pandas.md` - pandas 3 idioms: CoW, `str` dtype, `pd.col`, Arrow backend, vectorization, groupby/merge, pitfalls and 2.x to 3.x migration.
- `${CLAUDE_SKILL_DIR}/references/polars.md` - polars 2 lazy API, expressions, joins, window functions, streaming, row-order and 1.x to 2.x breaking changes.
- `${CLAUDE_SKILL_DIR}/references/duckdb.md` - DuckDB 2.0 from Python: querying files and frames, relations vs execute, COPY/partitioned writes, 2.0 API changes.
- `${CLAUDE_SKILL_DIR}/references/parquet-and-io.md` - Parquet layout, compression, partitioning, schema evolution, CSV/Excel ingestion, cloud storage.
- `${CLAUDE_SKILL_DIR}/references/validation.md` - pandera models for pandas and polars, pydantic for records, where to validate, quarantine of bad rows.
- `${CLAUDE_SKILL_DIR}/references/etl-design.md` - idempotency, incremental loads, watermarks, upserts/merge, partition overwrite, backfills, data contracts.
- `${CLAUDE_SKILL_DIR}/references/airflow.md` - Airflow 3 TaskFlow, assets, dynamic task mapping, idempotent tasks, top-level code rules, testing DAGs.
- `${CLAUDE_SKILL_DIR}/references/geopandas.md` - CRS handling, reprojection, spatial joins, nearest joins, overlays, GeoParquet, performance.
- `${CLAUDE_SKILL_DIR}/references/notebooks-and-reproducibility.md` - notebooks vs modules, project layout, uv pinning, seeds, determinism, data versioning.
- `${CLAUDE_SKILL_DIR}/examples/daily_sales_dag.py` - complete Airflow 3 TaskFlow DAG with mapped extract and idempotent partition load.

## Related skills

- `testing` - pytest layout and fixtures used for pipeline tests.
- `software-architecture` - where pipelines sit in the system, and batch vs streaming boundaries.
- `errors-and-observability` - logging, metrics and alerting for jobs.
- `secure-coding` - credentials for warehouses and buckets, and SQL injection in built queries.
- `llm-apps` - RAG ingestion pipelines and embeddings over this data.
