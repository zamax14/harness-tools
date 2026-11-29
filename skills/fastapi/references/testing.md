# Testing FastAPI apps

Default: pytest 9 + AnyIO's pytest plugin (ships with anyio, no pytest-asyncio needed) +
`httpx.AsyncClient(transport=ASGITransport(app=app))`, dependencies swapped with
`app.dependency_overrides`. Tests call the app in process; no server, no ports.

## pytest config (pytest 9 native TOML)

```toml
[tool.pytest]
strict = true            # strict markers, strict config, strict xfail: typos fail instead of passing
addopts = ["-ra"]
testpaths = ["tests"]
```

`[tool.pytest]` (native TOML types, lists for `addopts`) is supported since pytest 9.0; the
older `[tool.pytest.ini_options]` uses strings. Use one, not both.

If the project already uses pytest-asyncio (1.x), set `asyncio_mode = "auto"` and drop the
`anyio` markers; do not mix both plugins on the same tests.

## Client fixture with overrides

```python
# tests/conftest.py
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.db import get_session, make_sessionmaker
from app.main import app
from app.models import Base


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"          # otherwise anyio also runs every test under trio


@pytest.fixture
async def client(tmp_path: Path) -> AsyncIterator[AsyncClient]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/test.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessionmaker = make_sessionmaker(engine)

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with sessionmaker() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_session] = override_session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()     # leaking overrides makes later tests pass for the wrong reason
    await engine.dispose()


@pytest.mark.anyio
async def test_create(client: AsyncClient) -> None:
    r = await client.post("/items", json={"name": "Widget", "price_cents": 1999})
    assert r.status_code == 201, r.text
```

Key facts:
- The override key is the original function object (`get_session`), not the `Annotated` alias.
- `ASGITransport` does not run lifespan. Either override everything lifespan would provide (as
  above) or wrap the app: `async with LifespanManager(app) as manager:` (package `asgi-lifespan`)
  and pass `manager.app` to `ASGITransport`.
- Sync alternative: `with TestClient(app) as client:` runs lifespan; without `with` it does not.
  `TestClient` works for sync tests, but you cannot `await` DB fixtures in the same test.

## Overriding auth and settings

```python
def fake_user() -> User:
    return User(id=1, email="a@example.com", is_active=True, roles=["admin"])

app.dependency_overrides[get_current_user] = fake_user
app.dependency_overrides[get_settings] = lambda: Settings(database_url=..., jwt_secret="x" * 32)
```

Override `get_current_user` for most tests; keep a few end-to-end tests that log in through
`/auth/token` so the real security path is covered.

## Database isolation

| Strategy | Speed | Fidelity | Use |
|---|---|---|---|
| SQLite file per test (above) | fast | low: no JSONB, different constraint/locking semantics | skeletons, pure CRUD |
| Real Postgres, transaction rolled back per test | fast | high | default for apps using Postgres features |
| Real Postgres, truncate tables per test | slower | high | code that commits in background tasks or multiple sessions |

Postgres per-test rollback (SQLAlchemy 2.x "join external transaction"):

```python
@pytest.fixture(scope="session")
async def engine() -> AsyncIterator[AsyncEngine]:
    eng = create_async_engine(TEST_DATABASE_URL)       # e.g. from testcontainers or CI service
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)  # or run alembic upgrade head
    yield eng
    await eng.dispose()


@pytest.fixture
async def session(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    async with engine.connect() as conn:
        trans = await conn.begin()
        # app code may call commit(); it only releases a SAVEPOINT inside our outer transaction
        s = AsyncSession(bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint")
        try:
            yield s
        finally:
            await s.close()
            await trans.rollback()


@pytest.fixture
async def client(session: AsyncSession) -> AsyncIterator[AsyncClient]:
    async def override() -> AsyncIterator[AsyncSession]:
        yield session
    app.dependency_overrides[get_session] = override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()
```

- Session-scoped async fixtures need a session-scoped `anyio_backend` fixture too
  (`@pytest.fixture(scope="session")`), or the event loop differs between fixtures.
- Run migrations (`alembic upgrade head`) once per session in CI instead of `create_all` to
  test the migrations themselves.
- testcontainers (`testcontainers[postgres]`) gives a throwaway Postgres locally; in CI use a
  service container.

## What to test

- Contract: status code, response JSON shape, `content-type` (problem+json for errors).
- Validation edges: missing fields, `extra="forbid"`, boundary values (`ge`/`le`), explicit `null`.
- Auth: 401 without token (and `WWW-Authenticate` header), 403 for wrong scope/role, 404 for other
  users' resources.
- Conflicts: unique violation returns 409 and leaves the DB consistent.
- Pagination: cursor walks all rows exactly once, `next_cursor` is `None` on the last page.
- Services directly (no HTTP) for business rules; HTTP tests for wiring and contracts.
- OpenAPI snapshot: `client.get("/openapi.json")` compared to a committed file catches accidental
  contract changes.

## Patterns to avoid

```python
# BAD: real network in tests
r = requests.get("http://localhost:8000/items")

# BAD: monkeypatching module globals instead of dependencies
monkeypatch.setattr("app.db.engine", fake_engine)

# BAD: assertion without context
assert r.status_code == 200
# GOOD: shows the body when it fails
assert r.status_code == 200, r.text
```

- Mock outgoing HTTP with `httpx.MockTransport` injected via a dependency override of the shared
  client, or `respx`. Never call real third-party APIs.
- Freeze time with `time-machine` when testing token expiry, rather than sleeping.
- Do not share mutable app state between tests; clear `dependency_overrides` and
  `get_settings.cache_clear()` in fixtures.

## Checklist

- [ ] `[tool.pytest]` with `strict = true`.
- [ ] `anyio_backend` fixture returns `"asyncio"`; async tests marked `@pytest.mark.anyio`.
- [ ] Overrides set in fixtures and cleared after each test.
- [ ] Lifespan either overridden or run via `LifespanManager` / `with TestClient(app)`.
- [ ] Postgres-backed tests for Postgres features; per-test rollback isolation.
- [ ] Error-path tests assert problem details and headers.

Sources:
- https://fastapi.tiangolo.com/tutorial/testing/
- https://fastapi.tiangolo.com/advanced/async-tests/
- https://fastapi.tiangolo.com/advanced/testing-dependencies/
- https://fastapi.tiangolo.com/advanced/testing-events/
- https://anyio.readthedocs.io/en/stable/testing.html
- https://docs.pytest.org/en/stable/reference/customize.html
- https://docs.sqlalchemy.org/en/21/orm/session_transaction.html#joining-a-session-into-an-external-transaction-such-as-for-test-suites
- https://www.python-httpx.org/advanced/transports/
