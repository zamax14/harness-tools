# pandas 3 idioms

Verified on pandas 3.1.1 with pyarrow 26 (Python >= 3.11). The snippets were executed. pandas 3.0 shipped in 2026 with
breaking changes. Code and answers written for 1.x/2.x are often wrong now.

## What changed in 3.x (know these before writing code)

| Change | Consequence |
|---|---|
| Copy-on-Write always on | Chained assignment `df[m]["c"] = v` silently does nothing. Use `df.loc[m, "c"] = v`. No `SettingWithCopyWarning`, and no need for defensive `.copy()`. |
| Default string dtype is `str` | Text columns infer as `str` (Arrow-backed if pyarrow is installed), not `object`. Code that checks `dtype == object` breaks. Missing value is `NaN`. Non-strings can't be assigned into it. |
| `pd.col("a")` expressions | Replace `lambda df: df["a"]` in `assign`, `loc` and `[]`. |
| Datetime resolution inferred | Parsed strings become `datetime64[us]`, not `[ns]`. `astype("int64")` gives microseconds. Use `.as_unit("ns")` first, or avoid int casts. 3.1 also defaults integer input to `us`. |
| `copy=` keyword deprecated | Remove it from `astype`, `rename`, `merge`, `reindex`. |
| pytz not required | Timezones are `zoneinfo`. Ambiguous or nonexistent local times raise. |
| Offset aliases | `M`, `Q`, `Y`, `BM` and friends are removed. Use `ME`, `QE`, `YE`, `BME` in `resample`/`date_range`. |
| `inplace=True` returns self | `inplace` is still discouraged. Prefer reassignment. |

Migration path: upgrade to 2.3, fix every `FutureWarning`/`DeprecationWarning`, then move to 3.x.

## Reading with explicit types

```python
import pandas as pd

orders = pd.read_csv(
    "orders.csv",
    dtype={"order_id": "string", "shop": "category", "qty": "Int32"},
    parse_dates=["placed_at"],
    date_format="%Y-%m-%d %H:%M:%S",
    dtype_backend="pyarrow",          # Arrow types end to end: nullable ints, real strings, fast parquet
    engine="pyarrow",                 # multithreaded CSV parsing
)
```

- `dtype_backend="pyarrow"` gives nullable types everywhere (`int64[pyarrow]`), so an integer
  column with nulls no longer turns into float. Use it for new pipelines. NumPy-backed types are
  fine when downstream libraries need NumPy.
- Use `category` for low-cardinality text such as codes, states or shops. It saves memory and
  speeds up groupby.
- Parse dates once at the boundary with an explicit `format`. Never leave dates as strings.
- `read_parquet` keeps the schema, so prefer Parquet between steps (see `parquet-and-io.md`).

## Method chaining

```python
# Bad: 8 reassignments, each a full intermediate, hard to read and reorder
df = pd.read_parquet("orders.parquet")
df = df[df["status"] != "cancelled"]
df["total"] = df["qty"] * df["unit_price"]
df["month"] = df["placed_at"].dt.to_period("M")
df = df.groupby(["shop", "month"]).sum()

# Good: one readable pipeline
monthly = (
    pd.read_parquet("orders.parquet", columns=["shop", "status", "qty", "unit_price", "placed_at"])
    .query("status != 'cancelled'")
    .assign(
        total=pd.col("qty") * pd.col("unit_price"),
        month=pd.col("placed_at").dt.strftime("%Y-%m"),      # pd.col supports .dt/.str accessors
    )
    .groupby(["shop", "month"], as_index=False, observed=True)
    .agg(revenue=("total", "sum"), orders=("total", "size"))
    .sort_values(["shop", "month"])
)
```

- Use `.pipe(func, *args)` to insert your own named steps. That keeps a chain testable step by
  step.
- Use named aggregation (`agg(new=("col", "func"))`) for flat, explicit output columns. Avoid
  dict-of-lists aggregations that create MultiIndex columns.
- Pass `as_index=False` (or `.reset_index()`) so results stay flat tables.
- Pass `observed=True` when grouping by categoricals. Otherwise you get rows for every unseen
  category combination.

## Vectorize instead of looping

```python
import numpy as np

# Bad: Python-speed loop, 100-1000x slower, dtype-lossy
for i, row in df.iterrows():
    df.loc[i, "tier"] = "gold" if row["spend"] > 1000 else ("silver" if row["spend"] > 100 else "bronze")

# Bad: apply(axis=1) is the same loop in disguise
df["tier"] = df.apply(lambda r: "gold" if r.spend > 1000 else "bronze", axis=1)

# Good: vectorized conditions
df["tier"] = np.select(
    [df["spend"] > 1000, df["spend"] > 100],
    ["gold", "silver"],
    default="bronze",
)

# Good: Series.case_when (pandas >= 2.2), keeps pandas dtypes
df["tier"] = pd.Series("bronze", index=df.index).case_when([
    (df["spend"] > 1000, "gold"),
    (df["spend"] > 100, "silver"),
])

# Binning
df["bucket"] = pd.cut(df["age"], bins=[0, 18, 35, 60, np.inf], labels=["<18", "18-34", "35-59", "60+"], right=False)
```

| Instead of | Use |
|---|---|
| `iterrows` / `apply(axis=1)` | Column arithmetic, `np.where`, `np.select`, `case_when` |
| Loop calling `str` methods | `.str` accessor (`.str.extract`, `.str.contains(regex=...)`) |
| Loop building a list of dicts, then `DataFrame` | Build columns or concat once at the end |
| `pd.concat` inside a loop | Collect frames in a list, one `pd.concat(frames)` at the end |
| Lookup in a loop | `merge` or `map(dict_or_series)` |
| Rolling logic in a loop | `.rolling()`, `.expanding()`, `.shift()`, `groupby().transform()` |

`apply` is acceptable for column-wise (axis=0) reductions with no vectorized equivalent, or
for calling an expensive external function per group. Know that it is a loop.

## Joins: validate and check

```python
merged = orders.merge(
    customers,
    on="customer_id",
    how="left",
    validate="many_to_one",   # raises if customers has duplicate keys (silent row explosion otherwise)
    indicator=True,           # adds _merge: left_only / both
)
unmatched = merged.loc[merged["_merge"] == "left_only"]
assert len(merged) == len(orders), "left join changed row count"
```

- Always pass `validate=` on joins in pipelines. Duplicate keys on the "one" side cause the
  most common silent data bug.
- Make join keys the same dtype on both sides. Joining `str` to `int64` matches nothing, and
  `category` to `str` is slow.

## Groupby patterns

```python
# Per-group value broadcast back to rows (no merge needed)
df["share_of_shop"] = df["total"] / df.groupby("shop")["total"].transform("sum")

# Top N per group
top3 = df.sort_values("total", ascending=False).groupby("shop").head(3)

# Latest row per key (dedupe by recency)
latest = df.sort_values("updated_at").drop_duplicates("order_id", keep="last")

# Time-based resample per group
daily = df.set_index("placed_at").groupby("shop")["total"].resample("D").sum().reset_index()
```

## Missing data

- `isna()`/`notna()` work for every dtype. Never compare `== np.nan`.
- With nullable or Arrow types, missing is `pd.NA`, and comparisons with NA give NA (three-valued
  logic). `df[mask]` where the mask has NA raises, so use `mask.fillna(False)`.
- Fill deliberately with `fillna({"qty": 0, "note": ""})`. Don't use a blanket `fillna(0)` across
  mixed columns.

## Performance and memory

- Read only the columns you need (`columns=` in `read_parquet`, `usecols=` in `read_csv`).
- Downcast where the data allows: `category` for text codes, `Int32`/`float32` when the range
  permits.
- Check memory with `df.memory_usage(deep=True).sum() / 1e6` (MB).
- If the data is larger than about a third of RAM, or the work is a heavy join or aggregation,
  push it into DuckDB or polars and bring back only the result.
- `df.to_numpy()` copies for mixed dtypes. Avoid it in hot paths unless needed.

## Testing pandas code

```python
import pandas.testing as pdt

def add_totals(df: pd.DataFrame) -> pd.DataFrame:
    return df.assign(total=pd.col("qty") * pd.col("unit_price"))

def test_add_totals():
    got = add_totals(pd.DataFrame({"qty": [2], "unit_price": [1.5]}))
    pdt.assert_frame_equal(got, pd.DataFrame({"qty": [2], "unit_price": [1.5], "total": [3.0]}))
```

Write transformations as pure functions (`DataFrame -> DataFrame`). Test them on tiny
hand-built frames that include nulls, duplicates, empty input and wrong types.

## Pitfalls

- Chained assignment silently no-ops in 3.x. Grep for `][` followed by `=`.
- `dtype == object` checks for strings are wrong in 3.x. Use `pd.api.types.is_string_dtype`.
- `astype("int64")` on datetimes is now in microseconds, not nanoseconds.
- Merging without `validate=` lets duplicate keys explode the row count.
- `groupby` on categoricals without `observed=True` produces a Cartesian product of categories.
- `inplace=True` everywhere breaks chaining and gives no performance gain.
- `read_csv` with no dtypes means ZIP codes lose leading zeros and ids become floats.
- Arrow-backed timestamps (`timestamp[s][pyarrow]`) lack some NumPy-only accessors, for example
  `.dt.to_period()` raises `AttributeError`. Use `.dt.strftime`/`.dt.floor`, or
  `.astype("datetime64[us]")` first.
- `df.append` and `Series.append` are gone. Use `pd.concat`.

Sources:
- https://pandas.pydata.org/docs/whatsnew/v3.0.0.html
- https://pandas.pydata.org/docs/user_guide/copy_on_write.html
- https://pandas.pydata.org/docs/user_guide/pyarrow.html
- https://pandas.pydata.org/docs/user_guide/merging.html
- https://pandas.pydata.org/docs/reference/api/pandas.Series.case_when.html
- https://pypi.org/project/pandas/
