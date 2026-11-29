# Notebooks vs modules, and reproducibility

## When to use which

| Notebook (Jupyter / marimo) | Module (`src/<pkg>/`) |
|---|---|
| Exploration, EDA, one-off questions | Logic that runs more than once |
| Plots and narrative reports for humans | Anything scheduled (Airflow, cron, CI) |
| Prototyping a transform on a sample | The final transform, with tests |
| Teaching and demos | Code imported by other code |

Rule of thumb: once a cell is copied into a second notebook, or someone asks to "run it every
Monday", move it into a module with a test. The notebook then imports it.

## Project layout

```text
project/
  pyproject.toml          # deps + tool config (ruff, pytest)
  uv.lock                 # committed: exact resolved versions
  src/project/
    io.py                 # readers/writers with explicit schemas
    transforms.py         # pure DataFrame -> DataFrame functions
    schemas.py            # pandera/pydantic models
    cli.py                # entry point: python -m project.cli run --date 2026-11-01
  notebooks/
    01-explore-orders.ipynb
  tests/
    test_transforms.py
  data/                   # gitignored; raw/clean/marts locally
```

```python
# notebooks/01-explore-orders.ipynb, first cell
%load_ext autoreload
%autoreload 2
from project.io import read_orders
from project.transforms import add_totals, monthly_revenue
```

- Install the package in editable mode (`uv sync` does this for a project with
  `[build-system]`), so notebooks import from `src/` without `sys.path` hacks.
- `autoreload` picks up module edits without restarting the kernel.

## Notebook hygiene

- **Restart and run all before sharing or committing.** Hidden state from out-of-order execution
  is the top cause of "works on my machine" notebooks.
- Number notebooks (`01-`, `02-`) and give each one a single question.
- Put parameters in the first cell (dates, paths, sample size). Don't scatter literals through
  the notebook.
- Strip outputs before committing (`nbstripout`, or `jupyter nbconvert --clear-output`), unless the
  outputs are the deliverable. Outputs bloat diffs and can leak data or PII.
- Don't put credentials in notebooks. Read from env vars or a secret manager.
- Consider **marimo** for new notebooks. It stores notebooks as plain `.py` files (clean diffs),
  uses reactive execution (no hidden state) and can run them as scripts or apps.
- Use `jupytext` to pair `.ipynb` with `.py` if you stay on Jupyter and want reviewable diffs.
- To run a notebook as a parameterized report, use papermill or `marimo run` / `marimo export`.
  Never run production pipelines from notebooks.

## Environment pinning with uv

```toml
# pyproject.toml
[project]
name = "project"
requires-python = ">=3.12"
dependencies = [
  "polars>=2.2,<3",
  "duckdb>=2.0.1,<3",
  "pandas>=3.1,<4",
  "pyarrow>=26",
  "pandera[polars]>=0.36",
]

[dependency-groups]
dev = ["pytest>=8", "ruff", "jupyterlab", "nbstripout"]
```

```bash
uv sync                    # creates .venv from uv.lock exactly
uv lock --upgrade-package polars   # deliberate, reviewed upgrade of one dep
uv run pytest
uv run python -m project.cli run --date 2026-11-01
```

- Commit `uv.lock`. It makes every machine and CI run identical versions.
- Put major-version upper bounds on fast-moving data libraries (polars, duckdb, pandas). Each of
  them broke APIs or semantics in a 2026 major release.
- Pin the Python version (`.python-version`, `requires-python`).
- For system libraries (GDAL/PROJ for geo, CUDA), use pinned container images. Wheels for
  pyogrio/pyproj bundle GDAL/PROJ, which usually avoids system installs.

## Determinism

```python
import numpy as np
import random

SEED = 20261129
rng = np.random.default_rng(SEED)           # pass rng explicitly; avoid np.random.seed globals
random.seed(SEED)

sample = df.sample(n=10_000, seed=SEED)     # polars
sample = pdf.sample(n=10_000, random_state=SEED)   # pandas
# torch: torch.manual_seed(SEED); torch.use_deterministic_algorithms(True) when exactness matters
```

Sources of nondeterminism to control:
- Random sampling, splits and model init: seed them and pass the `rng` or seed explicitly.
- Row order: polars 2 streaming, DuckDB and parallel engines don't preserve order. Sort before
  writing outputs that people diff, and before `head()` or `first()` semantics.
- `now()` in the logic: parameterize by run date (see `etl-design.md`).
- Floating-point aggregation order in parallel engines: compare with a tolerance, and use
  `Decimal` for money.
- Set or dict iteration feeding output order: sort explicitly.
- Unpinned dependencies: covered by the lockfile.

## Data versioning and lineage

- Keep the raw layer immutable and partitioned by ingest date. You can then recreate any output
  from raw plus code at a git commit.
- Record lineage per run: git commit SHA, input paths or partitions, row counts, and the parameters
  used. Write them to the run report or the Parquet file metadata.
- For datasets you need to snapshot (ML training sets), use a table format with time travel
  (Delta, Iceberg, DuckLake), or DVC/lakeFS for file-level versioning. Don't commit data to git
  beyond tiny test fixtures.
- Small, hand-built test fixtures belong in `tests/fixtures/` (a few rows, CSV or Parquet) and
  cover edge cases: nulls, duplicates, empty input, unicode, timezone boundaries.

## Moving a notebook to a pipeline (checklist)

- [ ] Extract each logical step into a pure function in `src/` (`DataFrame -> DataFrame`).
- [ ] Replace inline literals with parameters (date, paths) and a CLI or task entry point.
- [ ] Add explicit read schemas and pandera validation at the input and output.
- [ ] Write tests with tiny fixtures, including edge cases.
- [ ] Make outputs idempotent (partition overwrite or upsert).
- [ ] Remove plotting and `display()` calls from the pipeline path.
- [ ] Lock the environment (`uv.lock`) and run it from a clean checkout in CI.
- [ ] Keep the notebook for exploration, importing the new functions.

Sources:
- https://docs.astral.sh/uv/concepts/projects/sync/
- https://docs.astral.sh/uv/concepts/projects/dependencies/
- https://docs.marimo.io/
- https://jupytext.readthedocs.io/
- https://github.com/kynan/nbstripout
- https://ipython.readthedocs.io/en/stable/config/extensions/autoreload.html
- https://numpy.org/doc/stable/reference/random/generator.html
