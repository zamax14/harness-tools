# Async tests (pytest-asyncio, anyio) and coverage

## 1. Choose one async plugin per project

| Situation | Use | Why |
|---|---|---|
| FastAPI / Starlette / httpx app | **anyio plugin** (`@pytest.mark.anyio`), ships with anyio which FastAPI already depends on | What the FastAPI docs use; no extra dependency; task groups and contextvars behave like production |
| Pure asyncio library, needs loop-scoped fixtures, already uses pytest-asyncio | **pytest-asyncio >= 1.0** | Mature asyncio-specific features (loop scopes, loop factories) |
| Both installed | Keep pytest-asyncio in default `strict` mode and mark anyio tests explicitly | `auto` mode in both plugins conflicts |

Never mix `asyncio_mode = "auto"` with the anyio plugin's auto mode.

## 2. anyio plugin

```python
# tests/conftest.py
import pytest

@pytest.fixture(scope="session")
def anyio_backend() -> str:
    # Default fixture is function-scoped and parametrized over asyncio+trio.
    # Session scope lets session-scoped async fixtures exist; pin asyncio.
    return "asyncio"
```

```python
# tests/test_users_api.py
import pytest
from httpx import ASGITransport, AsyncClient

from myapp.main import app

pytestmark = pytest.mark.anyio      # every async test in the module


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


async def test_get_root_returns_message(client: AsyncClient):
    resp = await client.get("/")
    assert resp.status_code == 200
    assert resp.json() == {"message": "ok"}
```

- Async fixtures work as plain `@pytest.fixture` under the anyio plugin when the test is
  anyio-marked.
- `ASGITransport` does **not** run lifespan events. If startup creates resources (DB pool,
  model), wrap the app with `asgi_lifespan.LifespanManager` or use `TestClient` as a context
  manager in sync tests.

```python
from asgi_lifespan import LifespanManager

@pytest.fixture
async def client():
    async with LifespanManager(app) as manager:
        async with AsyncClient(transport=ASGITransport(app=manager.app), base_url="http://test") as ac:
            yield ac
```

## 3. pytest-asyncio (>= 1.0)

1.0 (2025-05) removed the `event_loop` fixture. Loops are chosen by **loop scope**, separate from
fixture scope.

```toml
[tool.pytest]
asyncio_mode = "strict"                         # default; tests need @pytest.mark.asyncio
asyncio_default_fixture_loop_scope = "function" # set explicitly; silences the warning
asyncio_default_test_loop_scope = "function"
```

```python
import asyncio
import pytest
import pytest_asyncio


@pytest_asyncio.fixture(loop_scope="session", scope="session")
async def redis_pool():
    pool = await create_pool("redis://localhost")
    yield pool
    await pool.aclose()


@pytest.mark.asyncio(loop_scope="session")       # must share the fixture's loop
async def test_cache_roundtrip(redis_pool):
    await redis_pool.set("k", "v")
    assert await redis_pool.get("k") == "v"


@pytest.mark.asyncio
async def test_timeout_is_enforced():
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.01):
            await asyncio.sleep(1)
```

Migration from < 1.0:

| Old | New |
|---|---|
| Overriding `event_loop` fixture with `scope="session"` | `loop_scope="session"` on the fixture and on the tests that use it |
| `event_loop.run_until_complete(...)` in a sync test | Make the test async, or `asyncio.run(...)` |
| `asyncio.get_event_loop()` inside async code | `asyncio.get_running_loop()` |
| Custom loop policy via fixture | `pytest_asyncio_loop_factories` hook (the `event_loop_policy` fixture override is deprecated) |

Pitfalls:

- **"Task attached to a different loop" / "Future attached to a different loop"**: a resource
  created in one loop scope is used in another. Align `loop_scope` of fixture and test, or create
  the resource inside the test's loop.
- In strict mode, async fixtures need `@pytest_asyncio.fixture`; a plain `@pytest.fixture` on an
  `async def` yields a coroutine object, not the value.
- pytest-asyncio runs fixture setup/teardown in separate tasks, so contextvars set in a fixture
  are not visible in the test. If that matters (structlog contextvars, OTel context), use anyio.

## 4. Testing async behaviour correctly

```python
# Bad: real sleeps make the suite slow and flaky
async def test_debounce():
    d = Debouncer(delay=0.5)
    d.trigger(); d.trigger()
    await asyncio.sleep(0.6)
    assert d.calls == 1

# Good: inject the delay/clock; test the logic, not the wall clock
async def test_debounce_coalesces_triggers():
    d = Debouncer(delay=0)
    d.trigger(); d.trigger()
    await d.flush()
    assert d.calls == 1
```

- Use `asyncio.timeout()` (3.11+) / `anyio.fail_after()` in tests that might hang, so a deadlock
  fails in seconds instead of hitting the CI job timeout.
- Concurrency bugs: assert on *outcomes* (no duplicate rows, final balance), and run the
  concurrent section many times with `asyncio.gather` / `anyio.create_task_group`.
- Assert background tasks finished: await them or the task group; never assert after a bare
  `create_task` with no await.

## 5. Coverage

Default: `pytest-cov` (coverage.py under the hood) with **branch coverage**.

```toml
[dependency-groups]
dev = ["pytest-cov"]

[tool.coverage.run]
branch = true
source = ["myapp"]          # package name, not path, with src layout
parallel = true             # needed with xdist / subprocesses

[tool.coverage.report]
show_missing = true
skip_covered = true
fail_under = 85             # ratchet: raise as coverage grows, never lower
exclude_also = [
  "if TYPE_CHECKING:",
  "raise NotImplementedError",
  "@(abc\\.)?abstractmethod",
  "if __name__ == .__main__.:",
]
```

```bash
uv run pytest --cov --cov-report=term-missing           # local
uv run pytest -n auto --cov --cov-report=xml            # CI, feeds Codecov/Sonar
uv run pytest --cov --cov-report=html && open htmlcov/index.html
```

Rules:

- **Branch, not line, coverage.** Line coverage reports `if x: y()` as covered when only the true
  branch ran.
- **Gate the trend, not a vanity number.** `fail_under` as a ratchet, plus "diff coverage" on PRs
  (e.g. `diff-cover coverage.xml --fail-under=90`) so new code is tested.
- Exclude code by rule (`exclude_also`), not by scattering `# pragma: no cover`.
- Coverage of a line proves it ran, not that it was checked. Spot-check suspicious modules with
  mutation testing (`mutmut run` on one module) when a module is critical (money, auth).

## 6. TypeScript coverage (Vitest)

```ts
// vitest.config.ts
export default defineConfig({
  test: {
    coverage: {
      provider: "v8",                    // default; AST-based remapping, accuracy close to istanbul
      include: ["src/**/*.{ts,tsx}"],    // Vitest 4+ has no coverage.all: without include, untested files are invisible
      exclude: ["src/**/*.stories.tsx", "src/**/*.d.ts"],
      thresholds: { lines: 80, branches: 75 },
    },
  },
});
```

```bash
npx vitest run --coverage
```

Sources:
- https://anyio.readthedocs.io/en/stable/testing.html
- https://fastapi.tiangolo.com/advanced/async-tests/
- https://pytest-asyncio.readthedocs.io/en/latest/reference/configuration.html
- https://pytest-asyncio.readthedocs.io/en/stable/how-to-guides/migrate_from_0_21.html
- https://pytest-asyncio.readthedocs.io/en/v1.3.0/reference/changelog.html
- https://github.com/florimondmanca/asgi-lifespan
- https://coverage.readthedocs.io/en/latest/config.html
- https://pytest-cov.readthedocs.io/en/latest/
- https://vitest.dev/guide/coverage
