# ETL/ELT design

## Principles

1. **Idempotent**: running a step twice for the same input gives the same output. No duplicates
   and no double counting.
2. **Deterministic inputs**: a run is parameterized by a logical date or batch id, never by
   "now".
3. **Incremental by default, full rebuild possible**: the same code path handles one partition
   or a backfill of 1,000.
4. **Immutable raw layer**: land the source data as-is (append-only, partitioned by ingest date)
   so you can always reprocess.
5. **Small, single-purpose steps** with validated boundaries. Each step reads from storage and
   writes to storage. Don't pass data in memory between orchestrated tasks.
6. **Observable**: every run records its parameters, input and output row counts, duration and
   validation results.

## ETL vs ELT

| ELT (load raw, transform in the engine) | ETL (transform before loading) |
|---|---|
| Default with a capable engine (DuckDB, warehouse) | The target can't transform (an API, an operational DB) |
| Raw data is kept, so reprocessing is easy | PII must be removed before it lands |
| Transformations in SQL, versioned (dbt/SQL files) | Heavy non-SQL logic (ML features, geo ops) |

## Layers

```text
raw/      source copy, append-only, partitioned by ingest date; never edited
clean/    typed, deduplicated, validated; one row per entity version
marts/    business tables (aggregates, joins) consumed by BI/apps
```

## Idempotency patterns

| Pattern | Use when | Implementation |
|---|---|---|
| Partition overwrite | Output naturally partitions by the run's date | Write `dt={day}/part-0.parquet` deterministically; delete the partition dir first if file count can vary |
| Upsert/MERGE by key | Entity tables updated across days | `MERGE INTO ... ON key WHEN MATCHED AND newer THEN UPDATE ...` |
| Delete-then-insert in a transaction | DB table, partition-like slice | `BEGIN; DELETE WHERE dt = ?; INSERT ...; COMMIT;` |
| Staging + atomic swap | Full rebuilds of a table | Build `orders_new`, then rename/swap in one transaction |
| Dedupe on read | Append-only event logs with retries | `QUALIFY row_number() OVER (PARTITION BY event_id ORDER BY ingested_at DESC) = 1` |

```python
# Bad: appends every run, so a retry duplicates the day
con.execute("INSERT INTO daily_sales SELECT * FROM staging")

# Good: replace exactly the run's slice, atomically
con.execute("BEGIN")
con.execute("DELETE FROM daily_sales WHERE dt = ?", [day])
con.execute("INSERT INTO daily_sales SELECT * FROM staging WHERE dt = ?", [day])
con.execute("COMMIT")
```

Side effects outside storage, such as sending emails or calling APIs, need their own idempotency
key, for example a "sent" ledger table keyed by `(run_date, recipient)`.

## Incremental loading

### By partition (preferred when the source is partitioned or time-stamped)

Each run processes `[data_interval_start, data_interval_end)`. A backfill is just running
earlier intervals, and the orchestrator supplies the dates.

```python
def extract_window(start: datetime, end: datetime) -> pl.LazyFrame:
    return pl.scan_parquet(SRC).filter(pl.col("updated_at").is_between(start, end, closed="left"))
```

Half-open intervals `[start, end)` avoid both double counting and gaps at boundaries.

### By high-watermark (source without partitions, e.g. an OLTP table)

```python
def incremental_extract(con, src_query: str, state_table: str, source: str) -> pl.DataFrame:
    wm = con.execute(f"SELECT max_updated_at FROM {state_table} WHERE source = ?", [source]).fetchall()
    since = wm[0][0] if wm else datetime(1970, 1, 1, tzinfo=UTC)
    lookback = since - timedelta(minutes=10)          # late-arriving / clock-skew safety
    rows = read_source(src_query, since=lookback)     # WHERE updated_at >= :since
    # load with MERGE (idempotent, so re-reading the lookback window is harmless)
    # then advance the watermark to max(updated_at) of what was loaded, in the same transaction
    return rows
```

Rules:
- Advance the watermark only after the load commits, and to the max value actually loaded, not
  to "now".
- Re-read a small lookback window and rely on the idempotent MERGE to absorb the overlap. This
  catches late commits and clock skew.
- Watermark columns must be monotonic and indexed in the source (`updated_at` maintained by a
  trigger, or a sequence). `created_at` misses updates.
- Deletes are invisible to watermarks. Use soft-delete flags, CDC (logical replication, Debezium)
  or a periodic full reconciliation.

## Late and out-of-order data

- Partition by event time for analytics, and reprocess the last N partitions on every run (a
  sliding window) when data can arrive late.
- Or partition by ingest time in raw, and let downstream steps dedupe by event id and recompute
  the affected event-time partitions.

## Backfills

- Backfills use the same code as the daily run. A separate script for history will drift.
- Run oldest to newest when steps depend on previous state, and cap parallelism so the source
  isn't overloaded.
- Airflow: `airflow backfill create --dag-id X --from-date ... --to-date ...` (Airflow 3), or
  `catchup=True` for new DAGs that should process history.

## Data contracts and schema changes

- Write down each output's contract: schema, key, grain ("one row per order per day"), freshness
  SLA and owner. Enforce it with output validation (`validation.md`).
- Make additive changes (new nullable column) in place. For breaking changes, publish a new
  version (`orders_v2`), migrate consumers, then retire the old one.
- Fail ingestion loudly when the source schema changes unexpectedly. Don't guess.

## Run metadata

```python
@dataclass
class RunReport:
    pipeline: str
    run_id: str
    logical_date: date
    rows_in: int
    rows_out: int
    rows_quarantined: int
    started_at: datetime
    finished_at: datetime
    status: Literal["success", "failed"]
```

Persist a report per run, in a table or as structured logs. Alert on failed status, rows_out
being 0 or outside ±X% of the trailing median, quarantine rate above threshold, and freshness
SLA misses.

## Performance rules of thumb

- Push filters and column selection down to the source or the scan. Don't move data you will
  drop.
- Join on typed keys of the same dtype. Pre-aggregate before joining when the grain allows it.
- Do set-based work in the engine (SQL/polars). Avoid Python row loops and per-row API calls.
  Batch API calls and respect rate limits.
- Measure before you scale out. A single machine with DuckDB or polars handles hundreds of GB.

## Checklist for a new pipeline

- [ ] Parameterized by logical date or batch id. No `now()` in the transformation logic.
- [ ] Each step is idempotent (partition overwrite, MERGE or delete+insert in a transaction).
- [ ] Raw landing is immutable. Clean and marts can be rebuilt from raw.
- [ ] Incremental logic uses half-open windows or a watermark with lookback and a committed
      advance.
- [ ] Validation on ingest and on output. Bad rows are quarantined, schema drift fails.
- [ ] Backfill tested through the normal code path.
- [ ] Run report and alerts on volume, freshness and failures.
- [ ] Credentials come from the environment or a secret manager. Built SQL uses bound parameters.

Sources:
- https://airflow.apache.org/docs/apache-airflow/stable/best-practices.html
- https://duckdb.org/docs/stable/sql/statements/merge_into
- https://duckdb.org/docs/stable/data/partitioning/hive_partitioning
- https://docs.getdbt.com/docs/build/incremental-models
- https://airflow.apache.org/docs/apache-airflow/stable/core-concepts/backfill.html
