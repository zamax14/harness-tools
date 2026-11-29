"""Airflow 3.x TaskFlow DAG: idempotent, partitioned daily ELT with no heavy top-level code.

- One run = one logical date partition (data_interval_start), so re-runs and backfills overwrite
  exactly that partition and nothing else.
- Only small values (paths, counts) go through XCom; data lives in object storage.
- Heavy imports (polars, duckdb) happen inside tasks, not at parse time.

Local check:  python daily_sales_dag.py   (must import fast and without errors)
Full run:     airflow dags test daily_sales 2026-11-01
"""

import pendulum
from airflow.sdk import Asset, dag, task

RAW_ROOT = "s3://lake/raw/sales"            # ponytail: constants; move to Variables only if they differ per env
CLEAN = Asset("s3://lake/clean/sales")      # downstream DAGs can use schedule=[CLEAN]


@dag(
    schedule="@daily",
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    catchup=False,                     # set True (or use `airflow backfill`) to process history
    max_active_runs=4,
    default_args={"retries": 3, "retry_delay": pendulum.duration(minutes=5)},
    tags=["sales", "elt"],
)
def daily_sales():
    @task
    def list_shops() -> list[str]:
        return ["gdl", "cdmx", "mty"]  # small config list; in real code read from a table

    @task(max_active_tis_per_dagrun=8)
    def extract(shop: str, data_interval_start=None) -> str:
        """Pull one shop's day of orders to raw/, overwriting the partition (idempotent)."""
        import polars as pl

        day = data_interval_start.date().isoformat()          # never datetime.now()
        path = f"{RAW_ROOT}/dt={day}/shop={shop}/part-0.parquet"
        df = fetch_orders(shop, day)                           # your API/DB client
        pl.DataFrame(df).write_parquet(path)
        return path

    @task(outlets=[CLEAN])
    def load(paths: list[str], data_interval_start=None) -> int:
        """Rebuild the clean partition for the day from all raw files of that day."""
        import duckdb

        day = data_interval_start.date().isoformat()
        con = duckdb.connect()                                 # S3 needs httpfs + a CREATE SECRET
        con.execute(
            f"""
            COPY (
              SELECT DISTINCT ON (order_id) *
              FROM read_parquet(?)
              ORDER BY order_id, updated_at DESC
            ) TO '{CLEAN.uri}/dt={day}/part-0.parquet' (FORMAT parquet)
            """,
            [paths],                                           # bound parameter, not string-built SQL
        )
        return len(paths)

    load(extract.expand(shop=list_shops()))


def fetch_orders(shop: str, day: str) -> list[dict]:
    raise NotImplementedError("replace with your source client")


daily_sales()

if __name__ == "__main__":
    print("parsed OK")
