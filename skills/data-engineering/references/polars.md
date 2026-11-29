# polars 2 idioms

Verified on polars 2.2.0 (Python >= 3.11). The snippets were executed. Polars 2.0 (Oct 2026) made
the streaming engine the default for lazy queries and removed many 1.x APIs. See the breaking
changes at the end.

## Mental model

- **Expressions** (`pl.col("x") * 2`) describe column computations. They run in parallel, are
  optimized, and never loop in Python.
- **Contexts** apply expressions: `select`, `with_columns`, `filter`, `group_by().agg()`.
- **Lazy** (`LazyFrame`) builds a query plan. The optimizer pushes filters and column selection
  into the scan, and `.collect()` executes it. Use lazy by default and eager only for small
  interactive frames.

```python
import polars as pl

monthly = (
    pl.scan_parquet("lake/orders/**/*.parquet", hive_partitioning=True)   # nothing read yet
    .filter(pl.col("status") != "cancelled")                               # pushed into the scan
    .with_columns(
        total=pl.col("qty") * pl.col("unit_price"),
        month=pl.col("placed_at").dt.truncate("1mo"),
    )
    .group_by("shop", "month")
    .agg(
        revenue=pl.col("total").sum(),
        orders=pl.len(),
        avg_ticket=pl.col("total").mean(),
    )
    .sort("shop", "month")          # streaming engine does not preserve order: sort explicitly
    .collect()
)
```

## Core idioms

| Task | polars |
|---|---|
| Add or replace columns | `df.with_columns(new=expr, other=expr2)` |
| Conditional value | `pl.when(c1).then(v1).when(c2).then(v2).otherwise(v3)` |
| Select by type/pattern | `import polars.selectors as cs`; `df.select(cs.numeric(), cs.starts_with("is_"))` |
| Per-group value on each row | `pl.col("total").sum().over("shop")` |
| Rank / lag within group | `pl.col("total").rank("dense").over("shop")`, `pl.col("x").shift(1).over("id", order_by="ts")` |
| Latest row per key | `df.sort("updated_at").unique("order_id", keep="last", maintain_order=True)` or `group_by("order_id").agg(pl.all().sort_by("updated_at").last())` |
| Wide to long | `df.unpivot(index="id", on=["a", "b"])` (`melt` was removed in 2.0) |
| Long to wide | `df.pivot(on="metric", index="id", values="value")` (eager) |
| Row number | `df.with_row_index("idx")` |
| String ops | `pl.col("s").str.to_lowercase().str.strip_chars()`, `.str.contains(r"^\d+$")` |
| Parse dates | `pl.col("d").str.to_date("%Y-%m-%d")` (casting String to Date raises in 2.x) |
| Null handling | `fill_null(0)`, `drop_nulls(["col"])`, `is_null()`. `NaN` is separate: `fill_nan` |
| Join | `a.join(b, on="k", how="left", validate="m:1", maintain_order="left")` |
| As-of join (time) | `trades.sort("ts").join_asof(quotes.sort("ts"), on="ts", by="symbol", strategy="backward")` (both sides sorted by `on`) |

```python
df = df.with_columns(
    tier=pl.when(pl.col("spend") > 1000).then(pl.lit("gold"))
          .when(pl.col("spend") > 100).then(pl.lit("silver"))
          .otherwise(pl.lit("bronze")),
    share_of_shop=pl.col("total") / pl.col("total").sum().over("shop"),
)
```

Wrap string constants in `pl.lit("gold")`. A bare string in `then()` is parsed as a column name.

## Anti-patterns

```python
# Bad: Python UDF per element; single-threaded, no optimization
df.with_columns(pl.col("price").map_elements(lambda p: p * 1.16, return_dtype=pl.Float64))
# Good
df.with_columns(pl.col("price") * 1.16)

# Bad: eager read of everything, then filter
pl.read_parquet("big/*.parquet").filter(pl.col("dt") == "2026-11-01")
# Good: predicate and projection pushdown
pl.scan_parquet("big/*.parquet").filter(pl.col("dt") == "2026-11-01").select("id", "amount").collect()

# Bad: loop of with_columns calls, one per column
for c in cols:
    df = df.with_columns(pl.col(c).fill_null(0))
# Good: one context, many expressions
df = df.with_columns(pl.col(cols).fill_null(0))

# Bad: converting to pandas mid-pipeline for one operation
# Good: find the expression (the API covers nearly everything), or do it in DuckDB SQL
```

`map_elements` and `map_batches` are last resorts. If you need one, prefer `map_batches` with a
vectorized NumPy function and always pass `return_dtype`.

## Schemas and types

```python
schema = {"order_id": pl.String, "shop": pl.Categorical, "qty": pl.Int32,
          "unit_price": pl.Decimal(12, 2), "placed_at": pl.Datetime("us", "UTC")}
lf = pl.scan_csv("orders.csv", schema=schema)            # 2.x: schema matched to header BY NAME
lf.collect_schema()                                      # cheap: resolves schema without reading data
```

- polars is strict. Mismatched types raise instead of being coerced silently, which is a
  feature. Cast explicitly with `.cast(pl.Int64, strict=True)`.
- Use `pl.Enum([...])` for a fixed, known set of categories. It is faster and safer than
  `Categorical`. Casting a value outside the enum raises, which makes it a free validation
  check. In 2.x `is_in()`, labels outside the enum are treated as absent rather than raising.
- Use `Decimal` for money in pipelines that must reconcile exactly. Float sums drift.
- Datetimes carry a unit and a timezone. Comparing naive and tz-aware values raises in 2.x
  `is_in`, so normalize at ingest (`.dt.replace_time_zone("UTC")`).

## Execution engines and memory

- In 2.x, `collect()` uses the streaming engine by default. It processes in batches and handles
  larger-than-RAM data for most operations.
- To force in-memory execution: `collect(engine="in-memory")`, `pl.Config.set_engine_affinity("in-memory")`
  or `POLARS_ENGINE_AFFINITY=in-memory`. Use it when debugging an engine difference.
- `lf.sink_parquet("out.parquet")` streams results to disk without materializing them. Use it for
  big outputs.
- `lf.explain()` shows the optimized plan. Check that filters appear inside the scan.
- `pl.collect_all([lf1, lf2])` runs several queries with shared work done once.

## Row order (silent change in 2.x)

The streaming default does not guarantee row order for `group_by`, joins, `unpivot` or
`unique`. Code that relied on 1.x ordering can produce differently ordered output with no error.

```python
lf.group_by("k", maintain_order=True).agg(...)       # or .sort("k") afterwards
left.join(right, on="k", how="left", maintain_order="left")
```

Tests that compare frames should sort first, or use
`polars.testing.assert_frame_equal(a, b, check_row_order=False)`.

## Reading and writing

```python
pl.scan_parquet("s3://bucket/orders/**/*.parquet", hive_partitioning=True,
                storage_options={"aws_region": "us-east-1"})
pl.scan_csv("data/*.csv", schema_overrides={"zip": pl.String})
pl.read_excel("report.xlsx", sheet_name="Data")          # needs fastexcel
df.write_parquet("out.parquet", compression="zstd", statistics=True)
lf.sink_parquet(pl.PartitionBy("lake/orders", key="dt"))  # partitioned streaming write
```

## Interop

```python
pdf = df.to_pandas(use_pyarrow_extension_array=True)      # zero-copy-ish via Arrow
df = pl.from_pandas(pdf)
tbl = df.to_arrow(); df = pl.from_arrow(tbl)
import duckdb; duckdb.sql("SELECT shop, sum(total) FROM df GROUP BY ALL").pl()   # SQL on a polars frame
```

## Testing

```python
from polars.testing import assert_frame_equal

def add_total(lf: pl.LazyFrame) -> pl.LazyFrame:
    return lf.with_columns(total=pl.col("qty") * pl.col("unit_price"))

def test_add_total():
    got = add_total(pl.LazyFrame({"qty": [2], "unit_price": [1.5]})).collect()
    assert_frame_equal(got, pl.DataFrame({"qty": [2], "unit_price": [1.5], "total": [3.0]}))
```

Write transforms as `LazyFrame -> LazyFrame` functions. Compose them with `.pipe(f)` and test
them on tiny frames.

## 1.x to 2.x breaking changes (most common in old code)

| 1.x | 2.x |
|---|---|
| `df.melt(id_vars=, value_vars=)` | `df.unpivot(index=, on=)` |
| `with_row_count()` | `with_row_index()` (column `"index"`) |
| `group_by(...).count()` | `group_by(...).len()` / `pl.len()` |
| `join(how="outer")` | `join(how="full")` |
| `join(join_nulls=True)` | `join(nulls_equal=True)` |
| `pivot(columns=...)` | `pivot(on=...)` |
| `str.concat("-")` | `str.join("-")` (default delimiter `""`) |
| `pl.col("s").cast(pl.Date)` | `pl.col("s").str.to_date(fmt)` |
| `read_csv_batched()` | `scan_csv().collect_batches()` |
| `LazyFrame.fetch()` / `.profile()` | `head(n).collect()` / removed |
| `pl.concat(how="horizontal")` padded | Requires equal heights; `how="horizontal_extend"` pads |
| `explode()` turns empty lists into null rows | Empty lists produce zero rows; `empty_as_null=True` for old behavior |
| `read_parquet(allow_missing_columns=)` | `missing_columns=` |
| `cut()` / `qcut()` | Deprecated: `bin_intervals()` / `bin_quantiles()` (left-closed, labels required) |
| Int + UInt64 gives Float64 | Gives `Int128` |

Upgrade path: go to the last 1.x release, fix the deprecation warnings, then upgrade and re-run
tests with sorted comparisons.

Sources:
- https://docs.pola.rs/releases/upgrade/2/
- https://docs.pola.rs/user-guide/concepts/lazy-api/
- https://docs.pola.rs/user-guide/expressions/
- https://docs.pola.rs/api/python/stable/reference/
- https://pypi.org/project/polars/
