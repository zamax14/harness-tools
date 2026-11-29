# Data validation

Verified on pandera 0.36 (`pandera.pandas` and `pandera.polars`) and pydantic 2.12+. The pandera
snippets were executed.

## Where to validate

```text
source -> [validate on ingest] -> raw/clean -> transform -> [validate output contract] -> publish
```

- **On ingest (the boundary)**: check schema, types, required columns and obvious ranges. Fail
  fast, or quarantine bad rows.
- **On output (the contract)**: check what consumers rely on, such as unique keys, no nulls in
  keys, referential integrity, row-count sanity and freshness.
- Don't validate every intermediate step. Validate the boundaries plus the transforms whose
  logic is risky.

| Data shape | Tool |
|---|---|
| DataFrames (pandas/polars), column-level rules | pandera `DataFrameModel` |
| Individual records: API payloads, JSON lines, config, messages | pydantic v2 `BaseModel` |
| Tables already in DuckDB/Postgres | SQL assertion queries (return violating rows; expect zero) |

## pandera with pandas

```python
import pandas as pd
import pandera.pandas as pa                    # 0.24+: import the pandas backend explicitly
from pandera.typing import DataFrame, Series


class Orders(pa.DataFrameModel):
    order_id: Series[str] = pa.Field(unique=True, str_matches=r"^ord_[a-z0-9]{8}$")
    shop: Series[str] = pa.Field(isin=["gdl", "cdmx", "mty"])
    qty: Series[int] = pa.Field(ge=1, le=10_000)
    unit_price: Series[float] = pa.Field(ge=0)
    placed_at: Series[pd.Timestamp]
    coupon: Series[str] | None = pa.Field(nullable=True)     # optional column

    class Config:
        strict = True        # reject unexpected columns
        coerce = True        # cast to declared dtypes before checking

    @pa.dataframe_check
    def no_future_orders(cls, df: pd.DataFrame) -> Series[bool]:
        return df["placed_at"] <= pd.Timestamp.now(tz=None)


@pa.check_types(lazy=True)
def enrich(orders: DataFrame[Orders]) -> DataFrame[Orders]:
    return orders.assign(qty=orders["qty"].clip(upper=1000))
```

```python
try:
    Orders.validate(raw, lazy=True)          # lazy: collect ALL failures, not just the first
except pa.errors.SchemaErrors as exc:
    report = exc.failure_cases               # DataFrame: schema_context, column, check, failure_case, index
    log.error("orders failed validation", extra={"n": len(report)})
    report.to_parquet("quarantine/orders_failures.parquet")
    raise
```

- Always use `lazy=True` in pipelines. One run shows every problem, not one per re-run.
- `coerce=True` belongs at the ingest boundary. In internal steps, prefer `coerce=False`, so that
  a dtype change is a bug you see rather than one that gets silently cast.
- Use `strict=True` on outputs, so extra columns don't leak to consumers. Use `strict="filter"` to
  drop them instead.

## pandera with polars

```python
import polars as pl
import pandera.polars as pa


class Payments(pa.DataFrameModel):
    payment_id: str = pa.Field(unique=True)
    order_id: str
    amount: float = pa.Field(ge=0)
    currency: str = pa.Field(isin=["MXN", "USD"])

    class Config:
        strict = True


Payments.validate(pl.DataFrame({...}), lazy=True)       # eager frame: schema AND data checks
```

LazyFrame gotcha: `Payments.validate(lazy_frame)` runs only schema-level checks (columns and
dtypes) by default. It does not check values, because that would force a collect. To check
values, validate a collected `DataFrame`, or set the environment variable
`PANDERA_VALIDATION_DEPTH=SCHEMA_AND_DATA`.

## Quarantine instead of failing everything

```python
def split_valid(df: pd.DataFrame, model: type[pa.DataFrameModel]) -> tuple[pd.DataFrame, pd.DataFrame]:
    try:
        return model.validate(df, lazy=True), df.iloc[0:0]
    except pa.errors.SchemaErrors as exc:
        bad_idx = exc.failure_cases["index"].dropna().unique()
        if len(bad_idx) == 0:                          # schema-level failure (missing column, wrong dtype): stop
            raise
        bad = df.loc[df.index.isin(bad_idx)]
        good = model.validate(df.loc[~df.index.isin(bad_idx)], lazy=True)
        return good, bad
```

- Quarantine row-level problems (one bad price) and fail on structural problems (missing
  column, dtype change). Structural problems mean the source changed.
- Alert when the quarantine rate exceeds a threshold, for example 1%. A silent quarantine
  hides outages.
- Store quarantined rows with the reason, run id and source file, so they can be fixed and
  replayed.

## pydantic v2 for records

```python
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator


class OrderIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)

    order_id: Annotated[str, Field(pattern=r"^ord_[a-z0-9]{8}$")]
    shop: Literal["gdl", "cdmx", "mty"]
    total: Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
    placed_at: datetime

    @field_validator("placed_at")
    @classmethod
    def must_be_aware(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("placed_at must include a timezone")
        return v


orders = TypeAdapter(list[OrderIn])
try:
    batch = orders.validate_json(payload_bytes)          # fast path: parse + validate in Rust
except ValidationError as e:
    log.warning("bad payload", extra={"errors": e.errors(include_url=False)})
    raise
```

- Use `extra="forbid"` at external boundaries, so unknown fields signal a contract change.
- Validate JSON with `model_validate_json` / `TypeAdapter.validate_json`. It is faster than
  `json.loads` followed by `model_validate`.
- Validate per record for streams and APIs. For millions of rows, load into a DataFrame and use
  pandera. Per-row pydantic in a loop is slow.
- Don't use pydantic v1 APIs (`parse_obj`, `.dict()`, `class Config`, `@validator`). Use
  `model_validate`, `model_dump`, `model_config` and `@field_validator`.

## SQL assertions (DuckDB / warehouse)

```python
CHECKS = {
    "duplicate_order_ids": "SELECT order_id FROM orders GROUP BY order_id HAVING count(*) > 1",
    "orphan_payments": "SELECT p.payment_id FROM payments p ANTI JOIN orders o USING (order_id)",
    "negative_totals": "SELECT order_id FROM orders WHERE total < 0",
    "stale_data": "SELECT max(placed_at) FROM orders HAVING max(placed_at) < now() - INTERVAL 2 DAY",
}
failures = {name: con.sql(q).fetchall()[:5] for name, q in CHECKS.items()}
failures = {k: v for k, v in failures.items() if v}
assert not failures, f"data checks failed: {failures}"
```

Each check returns the violating rows, and zero rows means pass. This is the same model dbt
tests use.

## What to check (contract checklist)

- [ ] Required columns are present with exact dtypes. No unexpected columns on outputs.
- [ ] Primary key is unique and not null.
- [ ] Foreign keys resolve (anti-join returns zero rows).
- [ ] Enumerations are within the allowed set.
- [ ] Numeric ranges are physically possible (qty >= 1, price >= 0, lat in [-90, 90]).
- [ ] Dates are within the expected window. No future dates, nothing before the system existed.
- [ ] Row count is within ±X% of the trailing average, which catches silent partial loads.
- [ ] Freshness: the latest timestamp is within the SLA.
- [ ] Null rate per column is under a threshold.

Sources:
- https://pandera.readthedocs.io/en/stable/dataframe_models.html
- https://pandera.readthedocs.io/en/stable/polars.html
- https://pandera.readthedocs.io/en/stable/lazy_validation.html
- https://docs.pydantic.dev/latest/concepts/models/
- https://docs.pydantic.dev/latest/concepts/type_adapter/
- https://docs.pydantic.dev/latest/migration/
- https://pypi.org/project/pandera/
