# pytest in depth: config, layout, fixtures, parametrize, built-ins, markers

Versions: pytest 9.x (9.0 released 2025-11, requires Python >= 3.10; 9.2 current late 2026).
Native TOML config (`[tool.pytest]`) needs pytest >= 9.0; older projects use
`[tool.pytest.ini_options]`. Never both in one file.

## 1. Configuration

```toml
# pyproject.toml (pytest >= 9.0)
[dependency-groups]
dev = ["pytest>=9", "pytest-cov", "pytest-xdist", "pytest-randomly"]

[tool.pytest]
minversion = "9.0"
testpaths = ["tests"]
addopts = ["-ra", "--import-mode=importlib", "-m", "not slow"]
strict = true            # = strict_config + strict_markers + strict_parametrization_ids + strict_xfail
markers = [
  "slow: takes > 1 s; run in the nightly job",
  "integration: needs docker services",
]
filterwarnings = [
  "error",                                     # warnings become failures
  "ignore::DeprecationWarning:some_third_party.*",
]
```

Why each line:

- `strict = true`: unknown markers, unknown config keys and unexpectedly-passing xfails fail the
  run instead of being silently ignored. Only enable it with a locked pytest version (uv.lock),
  since future strictness options switch on automatically.
- `--import-mode=importlib`: the mode pytest recommends for new projects; no `sys.path` mangling,
  test files can share basenames, no `__init__.py` needed in `tests/`.
- `filterwarnings = ["error"]`: deprecations surface in CI before the next major upgrade breaks
  you. Add narrow `ignore` entries for third-party noise.
- `-m "not slow"`: fast default; CI runs `pytest -m slow` separately.

For pytest < 9 use the same keys under `[tool.pytest.ini_options]`, with `addopts` as a single
string and without `strict` (set `--strict-markers` in `addopts` and `xfail_strict = true`).

## 2. Layout

```text
pyproject.toml
src/myapp/            # src layout: tests import the installed package, not the cwd
tests/
  conftest.py         # fixtures shared by every test (db engine, app client, settings)
  unit/
    conftest.py       # unit-only fixtures (fakes)
    test_pricing.py
  integration/
    conftest.py       # docker / testcontainers fixtures, marks everything integration
    test_orders_api.py
  data/               # small fixture files (csv, json, parquet) checked in
```

- `conftest.py` fixtures are visible to tests in that directory and below. Put a fixture at the
  lowest level that covers all its users.
- Never import from `conftest.py`; pytest injects fixtures by name. Shared *helpers* (builders,
  assertions) go in a normal module, e.g. `tests/factories.py`, imported explicitly.
- Mark a whole directory in its `conftest.py`:

```python
# tests/integration/conftest.py
import pytest

def pytest_collection_modifyitems(config, items):
    for item in items:
        if "integration" in str(item.path):
            item.add_marker(pytest.mark.integration)
```

## 3. Fixtures

```python
import pytest
from collections.abc import Iterator

@pytest.fixture
def settings() -> Settings:                # function scope (default): fresh per test
    return Settings(env="test", db_url="sqlite://")

@pytest.fixture(scope="session")
def engine(settings_session) -> Iterator[Engine]:
    eng = create_engine(settings_session.db_url)
    yield eng                              # code after yield is teardown, runs even on failure
    eng.dispose()
```

Rules:

- **Default to function scope.** Widen scope (`module`, `session`) only for expensive, immutable
  resources (engines, containers, loaded models). A wider-scoped mutable fixture leaks state
  between tests.
- A fixture can only depend on fixtures of equal or wider scope (`ScopeMismatch` otherwise).
- **Use `yield` for teardown**, not `request.addfinalizer`, unless you register teardowns
  conditionally.
- **Avoid `autouse=True`** except for true global hygiene (resetting a registry, blocking network).
  Autouse fixtures are invisible at the call site and make tests hard to read.
- **Factory fixtures** when a test needs several instances with different fields:

```python
@pytest.fixture
def make_user(db_session):
    created = []
    def _make(**overrides) -> User:
        user = User(**({"email": f"u{len(created)}@ex.com", "name": "Ann"} | overrides))
        db_session.add(user)
        db_session.flush()
        created.append(user)
        return user
    return _make

def test_admin_can_list_users(make_user, client):
    admin = make_user(role="admin")
    make_user()
    ...
```

- **Parametrized fixtures** run every dependent test once per param:

```python
@pytest.fixture(params=["sqlite", "postgres"], ids=["sqlite", "pg"])
def db_url(request, pg_container) -> str:
    return "sqlite://" if request.param == "sqlite" else pg_container.get_connection_url()
```

- `@pytest.mark.usefixtures("seed_data")` when the test needs the side effect but not the value.
- Inspect resolution: `pytest --fixtures-per-test tests/test_x.py`, `pytest --setup-show`.

## 4. Parametrize

```python
import pytest

@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("10", 10),
        ("  7 ", 7),
        ("0", 0),
        pytest.param("-1", None, id="negative-rejected"),
        pytest.param("1e3", 1000, marks=pytest.mark.xfail(reason="sci notation not supported")),
    ],
)
def test_parse_quantity(raw: str, expected: int | None):
    assert parse_quantity(raw) == expected
```

- Pass names as a tuple, not a comma string, so linters and refactors see them.
- Give `id=` to non-obvious cases; CI output then reads `test_parse_quantity[negative-rejected]`.
  Under `strict_parametrization_ids` duplicate ids are an error.
- Stacking decorators produces the cartesian product; use it for orthogonal dimensions only.
- `indirect=["db_url"]` routes the param through a fixture of the same name (expensive setup per
  case).
- Parametrize the *inputs and expected outputs*. If cases need different arrange code, write
  separate tests.

### Subtests (pytest >= 9.0)

Use `subtests` only when cases are discovered at runtime (rows of a file, items from an API).
Known-up-front cases belong in `parametrize` (selectable, works with `--lf`).

```python
import pytest

def test_every_fixture_file_parses(subtests: pytest.Subtests):
    for path in sorted(DATA_DIR.glob("*.json")):
        with subtests.test(msg=path.name):
            assert parse(path.read_text()) is not None
```

## 5. Built-in fixtures you should reach for

### tmp_path / tmp_path_factory

```python
def test_export_writes_csv(tmp_path):
    out = tmp_path / "report.csv"
    export_report(rows=[{"a": 1}], path=out)
    assert out.read_text() == "a\n1\n"

@pytest.fixture(scope="session")
def big_parquet(tmp_path_factory):
    p = tmp_path_factory.mktemp("data") / "big.parquet"
    make_big_frame().write_parquet(p)
    return p
```

Never write to the repo, `/tmp` literals or `~`. `tmp_path` is unique per test and cleaned up
(last 3 runs kept for debugging).

### monkeypatch

Reverted automatically after the test.

```python
def test_reads_api_key_from_env(monkeypatch):
    monkeypatch.setenv("APP_API_KEY", "test-key")
    monkeypatch.delenv("APP_PROXY", raising=False)
    assert Settings().api_key.get_secret_value() == "test-key"

def test_cli_runs_in_project_dir(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    ...

def test_uses_fixed_clock(monkeypatch):
    monkeypatch.setattr("myapp.billing.now", lambda: datetime(2026, 1, 31, tzinfo=UTC))
    ...
```

- Patch where the name is **looked up**, not where it is defined: if `billing.py` does
  `from datetime import datetime`, patch `myapp.billing.datetime`, not `datetime.datetime`.
- Prefer injecting the dependency (a `clock` parameter) over monkeypatching a module global.
  Monkeypatch is for env vars, cwd and legacy code you cannot change yet.
- Settings objects cached with `@lru_cache` must be cleared (`get_settings.cache_clear()`) after
  changing env, or the test sees the stale value.

### capsys / caplog

```python
def test_cli_prints_summary(capsys):
    main(["--dry-run"])
    out, err = capsys.readouterr()
    assert "3 files would be deleted" in out
    assert err == ""

def test_retry_logs_warning(caplog):
    with caplog.at_level(logging.WARNING, logger="myapp.http"):
        fetch_with_retry(flaky_client)
    assert [r.message for r in caplog.records] == ["retrying after 503 (attempt 1/3)"]
```

`caplog` sees stdlib `logging` records. For structlog, configure it to route through stdlib in
tests or use `structlog.testing.capture_logs()`.

### Others

- `pytest.raises(Exc, match=r"...")`, `pytest.warns(DeprecationWarning)`.
- `pytest.approx` for floats and nested structures of floats.
- `request.node`, `request.config.getoption(...)` for custom CLI flags (define in
  `pytest_addoption` in the root `conftest.py`).
- `pytest.importorskip("torch")` for optional heavy deps.

## 6. Markers, skip and xfail

```python
@pytest.mark.skipif(sys.platform == "win32", reason="uses fork()")
def test_worker_pool(): ...

@pytest.mark.xfail(reason="upstream bug in polars 1.x join_asof", strict=True)
def test_asof_join_with_nulls(): ...

@pytest.mark.slow
def test_full_backfill(): ...
```

- Register every custom marker in config; `strict` makes typos (`@pytest.mark.slwo`) errors.
- `xfail` must be strict: an unexpectedly passing xfail means the bug is fixed and the marker
  should be removed.
- Never `skip` a failing test to get CI green without a linked issue in the reason string.
- Select: `pytest -m "integration and not slow"`.

## 7. Parallel and random order

```bash
uv run pytest -n auto                 # pytest-xdist, one worker per CPU
uv run pytest -n auto --dist loadscope   # keep module/class fixtures on one worker
uv run pytest -p no:randomly          # disable pytest-randomly when bisecting
uv run pytest --randomly-seed=1234    # reproduce an order (seed printed in the header)
uv run pytest --randomly-seed=last    # rerun with the previous seed
```

- Session-scoped fixtures run **once per xdist worker**. Use `worker_id` to give each worker its
  own database/schema name.
- pytest-randomly also reseeds `random`, Faker and numpy per test, reproducible via the printed
  seed.

## 8. Pitfalls

| Pitfall | Fix |
|---|---|
| `assert func` instead of `assert func()` passes always | Lint with ruff `PT` rules (flake8-pytest-style) and `B` |
| `pytest.raises(Exception)` catches the wrong error | Raise and catch a specific domain exception, add `match=` |
| Mutable default fixture data mutated by one test | Function-scoped fixture returning a fresh object |
| Tests pass alone, fail together | Shared global/state; replay with `--randomly-seed`, bisect with detect-test-pollution |
| `print` debugging hidden | `pytest -s` or `-rP`; better: `--pdb`, `breakpoint()` |
| Slow collection | Narrow `testpaths`, avoid heavy imports at module top (import inside fixture) |

Enable ruff rules `PT` (pytest style) in `pyproject.toml`: `[tool.ruff.lint] extend-select = ["PT"]`.

Sources:
- https://docs.pytest.org/en/stable/reference/customize.html
- https://docs.pytest.org/en/stable/changelog.html
- https://docs.pytest.org/en/stable/explanation/goodpractices.html
- https://docs.pytest.org/en/stable/how-to/fixtures.html
- https://docs.pytest.org/en/stable/how-to/parametrize.html
- https://docs.pytest.org/en/stable/how-to/subtests.html
- https://docs.pytest.org/en/stable/how-to/monkeypatch.html
- https://docs.pytest.org/en/stable/how-to/tmp_path.html
- https://pytest-xdist.readthedocs.io/en/stable/
- https://docs.astral.sh/ruff/rules/#flake8-pytest-style-pt
