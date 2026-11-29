# Testing FastAPI apps and databases

Stack assumed: FastAPI, pydantic v2, SQLAlchemy 2.0 (`select()` style, `Session`/`AsyncSession`),
alembic, Postgres, httpx. Complete wiring: `${CLAUDE_SKILL_DIR}/examples/conftest_fastapi_db.py`.

## 1. Clients: which one

| Test style | Client | Notes |
|---|---|---|
| Sync tests (most route tests) | `fastapi.testclient.TestClient` | Runs the app in a worker thread; `with TestClient(app) as c:` runs lifespan startup/shutdown |
| Async tests (async fixtures, async DB session shared with the app) | `httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")` | No lifespan; add `asgi_lifespan.LifespanManager` if needed |
| Real server (websockets edge cases, middleware relying on a real socket, Playwright E2E) | `uvicorn` in a subprocess / Playwright `webServer` | Slowest; E2E only |

```python
from fastapi.testclient import TestClient

def test_health(client: TestClient):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
```

Rules:

- Build the app with a factory (`create_app(settings)`) so tests construct it with test settings
  instead of importing a module-level app configured from the real environment.
- Recent Starlette releases emit `StarletteDeprecationWarning: Using httpx with
  starlette.testclient is deprecated; install httpx2 instead` (httpx2 is the Pydantic-maintained
  fork of httpx 0.28.1, same API, Python >= 3.11). Add `httpx2` to the dev group rather than
  ignoring the warning; with `filterwarnings = ["error"]` it otherwise fails the run.
- Use `with TestClient(app) as client:` whenever the app has a lifespan; without the context
  manager startup never runs and resources are missing.
- Assert status code **and** body. For errors, assert the error shape your API promises (e.g.
  RFC 9457 problem details; see the `errors-and-observability` skill).

## 2. Dependency overrides

Replace dependencies (DB session, current user, external clients, settings) through
`app.dependency_overrides`, keyed by the original dependency callable.

```python
import pytest
from fastapi.testclient import TestClient

from myapp.deps import get_current_user, get_rates_client
from myapp.main import create_app


@pytest.fixture
def app(test_settings):
    app = create_app(test_settings)
    yield app
    app.dependency_overrides.clear()          # never leak overrides into the next test


@pytest.fixture
def as_user(app):
    def _as(user: User) -> None:
        app.dependency_overrides[get_current_user] = lambda: user
    return _as


def test_non_admin_cannot_delete_project(app, client, as_user, make_user):
    as_user(make_user(role="member"))
    resp = client.delete("/projects/1")
    assert resp.status_code == 403
```

- Override the **auth dependency**, not the JWT library: tests choose the user directly. Keep one
  separate test suite that exercises the real token validation (expired, wrong audience, bad
  signature) end to end.
- Overrides with `yield` dependencies work the same; teardown runs after the response.
- Never override a dependency in module scope at import time; it bleeds into every test.

## 3. Real database, isolated per test

Default: **real Postgres in a container, schema migrated once per session, each test wrapped in
a transaction that is rolled back.** Fast (no truncation, no re-create) and exact (real
constraints, real dialect).

### Session-scoped container + migrations

```python
import pytest
from sqlalchemy import create_engine
from testcontainers.postgres import PostgresContainer


@pytest.fixture(scope="session")
def pg_url():
    with PostgresContainer("postgres:17-alpine", driver="psycopg") as pg:
        yield pg.get_connection_url()        # postgresql+psycopg://test:test@host:port/test


@pytest.fixture(scope="session")
def engine(pg_url):
    from alembic import command
    from alembic.config import Config

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")             # tests run against the real migration history
    eng = create_engine(pg_url)
    yield eng
    eng.dispose()
```

- Migrate with alembic, not `Base.metadata.create_all()`, so tests catch broken migrations.
- In CI without Docker-in-Docker, use a `services: postgres` container and read the URL from an
  env var; keep the fixture interface identical.
- With pytest-xdist, create one database per worker (`f"test_{worker_id}"`) from the session
  fixture.

### Per-test transaction rollback (SQLAlchemy 2.0)

```python
from collections.abc import Iterator
from sqlalchemy.orm import Session


@pytest.fixture
def db_session(engine) -> Iterator[Session]:
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()                     # undo everything the test and the app did
        connection.close()


@pytest.fixture
def client(app, db_session):
    app.dependency_overrides[get_session] = lambda: db_session
    with TestClient(app) as c:
        yield c
```

`join_transaction_mode="create_savepoint"` lets application code call `session.commit()` and
`session.rollback()` freely: they act on a SAVEPOINT, and the outer transaction still rolls
everything back. This is the recipe SQLAlchemy uses in its own CI.

### Async variant

```python
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


@pytest.fixture(scope="session")
async def async_engine(pg_url_async):           # postgresql+asyncpg://... or +psycopg
    eng = create_async_engine(pg_url_async)
    yield eng
    await eng.dispose()


@pytest.fixture
async def db_session(async_engine):
    async with async_engine.connect() as conn:
        outer = await conn.begin()
        session = AsyncSession(bind=conn, join_transaction_mode="create_savepoint",
                               expire_on_commit=False)
        try:
            yield session
        finally:
            await session.close()
            await outer.rollback()
```

The async engine fixture, the session and the test must share one event loop: with anyio use a
session-scoped `anyio_backend`; with pytest-asyncio set `loop_scope="session"` on all of them.

### When rollback isolation is not enough

- Code that opens its **own** connections or sessions (background tasks, separate engine,
  `run_in_threadpool` with a new session) escapes the transaction. Make it accept the session via
  DI, or fall back to truncating tables after the test:

```python
@pytest.fixture
def clean_db(engine):
    yield
    with engine.begin() as conn:
        conn.exec_driver_sql("TRUNCATE users, orders RESTART IDENTITY CASCADE")
```

- Tests of commit visibility across connections, `LISTEN/NOTIFY`, advisory locks or isolation
  levels need truncate-style cleanup and real commits.

## 4. Test data

```python
@pytest.fixture
def make_user(db_session):
    def _make(**kw) -> User:
        user = User(**({"email": f"{uuid4().hex[:8]}@ex.com", "role": "member"} | kw))
        db_session.add(user)
        db_session.flush()               # assigns PK, enforces constraints, no commit
        return user
    return _make
```

- Unique values per call (uuid suffix) so tests never collide on unique constraints.
- `flush()`, not `commit()`, in factories.
- factory-boy (`SQLAlchemyModelFactory` with `sqlalchemy_session_persistence="flush"`) pays off
  once you have many models with relations; plain functions are fine before that.
- Never share seeded rows across tests through session-scoped data that tests mutate.

## 5. Migrations

- One test runs `upgrade head` then `downgrade base` then `upgrade head` on an empty DB to catch
  non-reversible or order-dependent migrations.
- `pytest-alembic` provides ready-made checks (`test_single_head_revision`,
  `test_upgrade`, `test_model_definitions_match_ddl`) that detect models drifting from migrations.

## 6. Data code (pandas / polars / duckdb)

- DuckDB: `duckdb.connect()` (in-memory) per test; load fixture frames with
  `con.register("t", df)` or `CREATE TABLE ... AS SELECT * FROM df`.
- Compare frames with `polars.testing.assert_frame_equal(left, right, check_row_order=False)` or
  `pandas.testing.assert_frame_equal(..., check_dtype=True)`. Always check dtypes; silent
  int->float casts are a classic bug.
- Keep fixture data tiny (3-10 rows) and checked in under `tests/data/`; generate big data in a
  session fixture with a fixed seed.

## 7. Checklist

- [ ] App built from a factory with test settings; no real secrets or URLs in tests.
- [ ] Overrides cleared after each test.
- [ ] Real Postgres (container or CI service), migrated via alembic.
- [ ] Each test isolated by rollback (or truncate when it must commit across connections).
- [ ] Auth tested once for real, overridden elsewhere.
- [ ] Error responses assert the documented shape and status.
- [ ] External HTTP intercepted at the transport (`httpx.MockTransport` / respx).

Sources:
- https://pydantic.dev/docs/httpx2/get-started/migration/
- https://fastapi.tiangolo.com/tutorial/testing/
- https://fastapi.tiangolo.com/advanced/testing-dependencies/
- https://fastapi.tiangolo.com/advanced/async-tests/
- https://fastapi.tiangolo.com/advanced/testing-events/
- https://docs.sqlalchemy.org/en/20/orm/session_transaction.html#joining-a-session-into-an-external-transaction-such-as-for-test-suites
- https://testcontainers-python.readthedocs.io/en/latest/modules/postgres/README.html
- https://pytest-alembic.readthedocs.io/en/latest/
- https://factoryboy.readthedocs.io/en/stable/orms.html#sqlalchemy
- https://docs.pola.rs/api/python/stable/reference/testing.html
