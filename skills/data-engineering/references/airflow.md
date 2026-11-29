# Airflow 3 essentials

Verified against Airflow 3.4.0 docs and `apache-airflow-task-sdk` 1.4 (Python >= 3.11).
`examples/daily_sales_dag.py` was parse-checked against the SDK.

Airflow 3 moved authoring to `airflow.sdk`, renamed Datasets to Assets, and stopped tasks
from accessing the metadata DB directly (they go through the Task Execution API). Code written for
2.x often still imports from `airflow.decorators`, `airflow.models` or `airflow.datasets`.

## Imports (Airflow 3)

```python
from airflow.sdk import DAG, Asset, Variable, Connection, dag, task, task_group, get_current_context, chain
```

| 2.x | 3.x |
|---|---|
| `from airflow.decorators import dag, task` | `from airflow.sdk import dag, task` |
| `from airflow.models import DAG, Variable` | `from airflow.sdk import DAG, Variable` |
| `from airflow.datasets import Dataset` | `from airflow.sdk import Asset` (Dataset removed) |
| `schedule_interval="@daily"` | `schedule="@daily"` |
| `execution_date` | `logical_date` / `data_interval_start` |
| Tasks querying the metadata DB via ORM sessions | Not allowed; use the SDK (`Variable.get`, `Connection`, XCom) or the REST API |
| `airflow dags backfill` | `airflow backfill create --dag-id ... --from-date ... --to-date ...` |

Ruff's `AIR3xx` rules flag removed and moved 2.x APIs: `ruff check --select AIR .`

## TaskFlow DAG skeleton

```python
import pendulum
from airflow.sdk import dag, task


@dag(
    schedule="@daily",
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 3, "retry_delay": pendulum.duration(minutes=5)},
    tags=["orders"],
)
def orders_daily():
    @task
    def extract(data_interval_start=None) -> str:          # context injected by parameter name
        day = data_interval_start.date().isoformat()
        path = f"s3://lake/raw/orders/dt={day}/part-0.parquet"
        write_day(day, path)                                # overwrite deterministic path -> idempotent
        return path                                         # small XCom: a path, not data

    @task
    def transform(raw_path: str, data_interval_start=None) -> str:
        import polars as pl                                 # heavy import inside the task
        day = data_interval_start.date().isoformat()
        out = f"s3://lake/clean/orders/dt={day}/part-0.parquet"
        pl.scan_parquet(raw_path).unique("order_id").sink_parquet(out)
        return out

    @task
    def publish(clean_path: str) -> None:
        refresh_mart(clean_path)

    publish(transform(extract()))


orders_daily()
```

- Calling tasks like functions wires the dependencies and passes return values through XCom.
- `@task(multiple_outputs=True)` splits a returned dict into separate XCom keys.
- Context values (`data_interval_start`, `logical_date`, `ds`, `ti`, `params`) are injected by
  naming them as parameters with a default of `None`. You can also call `get_current_context()`.
- Set `max_active_runs`, `retries` and timeouts (`execution_timeout=pendulum.duration(hours=1)`)
  explicitly. Defaults are rarely right for production.

## Rules that prevent most Airflow incidents

### 1. Top-level code must be cheap

The DAG processor re-imports every DAG file continuously. Anything at module level runs on every
parse.

```python
# Bad: runs on every parse, every few seconds
import tensorflow as tf                                   # slow import
customers = requests.get("https://api/customers").json()  # network call at parse time
threshold = Variable.get("threshold")                     # DB/API hit at parse time
engine = create_engine(DB_URL)                            # connection at parse time

# Good
@task
def score():
    import tensorflow as tf                               # imported only when the task runs
    threshold = Variable.get("threshold")
    ...

# Templated fields are resolved at runtime, not parse time:
BashOperator(task_id="x", bash_command="run.sh", env={"THRESHOLD": "{{ var.value.threshold }}"})
```

Check: `time python dags/my_dag.py` should finish in well under a second or two.

### 2. Tasks are idempotent and deterministic

- Each task processes exactly the run's interval (`data_interval_start` to `data_interval_end`)
  and overwrites or upserts its output. A retry or re-run must not duplicate anything.
- Never use `datetime.now()` / `pendulum.now()` for business logic inside tasks. A re-run next
  week would process the wrong day.
- Read "the partition for `ds`", never "the latest file".
- Use UPSERT/MERGE or partition overwrite, never a bare `INSERT` (see `etl-design.md`).

### 3. XCom is for metadata

Pass paths, ids, counts and small dicts. Write data to object storage or a DB and pass the
location. Large XComs bloat the metadata DB and slow everything. A custom XCom backend that writes
objects is possible, but explicit paths are clearer.

### 4. Airflow orchestrates; it does not compute

Heavy work runs in the task's process (polars/DuckDB on a big worker), in containers
(`KubernetesPodOperator`, `DockerOperator`), or in external engines (warehouse SQL, Spark).
Don't build a 50 GB pandas frame on a small Celery worker.

### 5. Keep business logic out of the DAG file

```text
dags/orders_daily.py          # wiring only: schedule, tasks calling functions
src/pipelines/orders.py       # pure functions: extract_day(day) -> path, transform(path) -> path
tests/test_orders.py          # unit tests of src/ without Airflow
```

The DAG file imports from your package. You can test the logic without a scheduler, and run it
locally from a CLI.

## Dynamic task mapping

```python
@task
def list_shops() -> list[str]:
    return ["gdl", "cdmx", "mty"]

@task(max_active_tis_per_dag=8)
def extract(shop: str, data_interval_start=None) -> str: ...

@task
def load(paths) -> int:          # `paths` is a lazy sequence of mapped results
    paths = list(paths)
    ...

load(extract.expand(shop=list_shops()))
# fixed + mapped args: copy.partial(bucket="lake").expand(table=["orders", "payments"])
```

- `expand()` takes keyword arguments only. `expand_kwargs()` maps over a list of dicts.
- `[core] max_map_length` (default 1024) caps the number of mapped instances. Batch larger
  fan-outs, for example map over 50 chunks of ids rather than 50,000 ids.
- Cap concurrency with `max_active_tis_per_dag` / `max_active_tis_per_dagrun` to protect
  sources.

## Assets (data-aware scheduling)

```python
from airflow.sdk import Asset, dag, task

CLEAN_ORDERS = Asset("s3://lake/clean/orders")

@dag(schedule="@daily", start_date=..., catchup=False)
def producer():
    @task(outlets=[CLEAN_ORDERS])          # marks the asset updated when the task succeeds
    def build(): ...
    build()

@dag(schedule=[CLEAN_ORDERS], start_date=..., catchup=False)   # runs after each update
def consumer():
    ...
```

Use assets for cross-DAG dependencies instead of sensors polling for files or
`ExternalTaskSensor`. Conditional schedules are allowed: `schedule=(asset_a & asset_b) | asset_c`.

## Connections, variables, secrets

- Store credentials in Connections, backed by a secrets backend in production (Vault, AWS
  Secrets Manager, GCP Secret Manager). Never put them in DAG code or Variables.
- Use hooks or providers (`PostgresHook(postgres_conn_id="warehouse")`, the S3 hook) or
  `Connection.get("id")` inside tasks.
- Variables are for small config. Read them inside tasks or templates, never at top level.

## Sensors and waiting

- Prefer assets or `deferrable=True` sensors. A deferrable sensor frees the worker slot while it
  waits, and the triggerer polls.
- Always set `timeout` and `mode`/`deferrable` on sensors, so a missing file doesn't block a
  worker forever.

## Testing

```python
# tests/test_dags.py: every DAG imports cleanly and quickly
from airflow.dag_processing.dagbag import DagBag      # 3.x location (was airflow.models)

def test_no_import_errors():
    bag = DagBag(dag_folder="dags", include_examples=False)
    assert not bag.import_errors, bag.import_errors

def test_orders_daily_structure():
    dag = DagBag(dag_folder="dags", include_examples=False).get_dag("orders_daily")
    assert {t.task_id for t in dag.tasks} == {"extract", "transform", "publish"}
    assert dag.max_active_runs == 1
```

- Unit test the business functions in `src/` with plain pytest. That's where most tests belong.
- `dag.test()` or `airflow dags test <dag_id> <logical_date>` runs a whole DAG in one process for
  integration testing. It needs a metadata DB (`airflow db migrate` on SQLite is fine locally).
- Operators: `op.execute(context={})` for a direct unit test. `TaskInstance.run()` was removed in
  3.2.
- Lint in CI with `ruff check --select AIR` and a DagBag import test.

## Backfills

```bash
airflow backfill create --dag-id orders_daily --from-date 2026-01-01 --to-date 2026-03-31 \
  --reprocess-behavior failed --max-active-runs 4
```

`--reprocess-behavior none|failed|completed` controls whether existing runs are redone.
Backfills only work safely if tasks are idempotent and parameterized by the interval.

## Pitfalls

- Heavy imports, network or DB calls at module level give slow parsing and a hammered
  scheduler.
- `datetime.now()` in tasks makes runs non-reproducible.
- Passing DataFrames through XCom.
- `INSERT` without dedupe means retries duplicate rows.
- One giant DAG with hundreds of tasks. Split by domain and connect with assets.
- `catchup=True` with an old `start_date` on a new DAG silently queues hundreds of runs.
- Using 2.x imports (`airflow.decorators`, `Dataset`) on 3.x.

Sources:
- https://airflow.apache.org/docs/apache-airflow/stable/best-practices.html
- https://airflow.apache.org/docs/apache-airflow/stable/tutorial/taskflow.html
- https://airflow.apache.org/docs/apache-airflow/stable/authoring-and-scheduling/dynamic-task-mapping.html
- https://airflow.apache.org/docs/apache-airflow/stable/authoring-and-scheduling/asset-scheduling.html
- https://airflow.apache.org/docs/apache-airflow/stable/core-concepts/backfill.html
- https://airflow.apache.org/docs/apache-airflow/stable/installation/upgrading_to_airflow3.html
- https://docs.astral.sh/ruff/rules/#airflow-air
