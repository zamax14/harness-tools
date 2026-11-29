# Async correctness

One blocking call inside an `async def` handler freezes the whole worker: every other request on
that event loop waits. This is the most common FastAPI production bug.

## def vs async def

| Handler body does | Declare as | Why |
|---|---|---|
| Only `await`s async libraries | `async def` | runs on the loop, no thread overhead |
| Calls sync libraries (requests, boto3, sync SQLAlchemy, pandas I/O) | `def` | FastAPI runs it in the AnyIO threadpool (default 40 threads) |
| Mix of both | `async def` + `await anyio.to_thread.run_sync(fn, ...)` for the sync part | keeps the loop free |
| Heavy CPU (> ~10 ms: image resize, ML inference, big JSON transforms) | offload to a process pool or a worker queue | threads do not help CPU-bound Python (GIL) |

The same rules apply to dependencies: a `def` dependency runs in the threadpool, an `async def`
one on the loop.

## Blocking calls to grep for in async code

```python
# BAD inside async def                      # GOOD
time.sleep(1)                               await anyio.sleep(1)
requests.get(url)                           await http.get(url)          # shared httpx.AsyncClient
open(path).read()  (large files)            await anyio.Path(path).read_text()
session.execute(...)  (sync Session)        await session.execute(...)   # AsyncSession
subprocess.run([...])                       await anyio.run_process([...])
bcrypt/argon2 hash in loop                  await anyio.to_thread.run_sync(hasher.hash, pw)
pandas.read_csv(big)                        await anyio.to_thread.run_sync(pd.read_csv, path)
```

Ruff's `ASYNC` rules (enabled by default in Ruff 0.16+, `ASYNC2xx`) flag many of these:
`ASYNC210` (blocking HTTP), `ASYNC230` (blocking `open`), `ASYNC251` (`time.sleep`). Keep them on.

Password hashing deserves a note: argon2 takes ~50 ms CPU by design. In an `async def` login
endpoint, run it through `anyio.to_thread.run_sync`, or make the login handler `def`.

## Running sync code from async

```python
import anyio
from fastapi.concurrency import run_in_threadpool  # thin wrapper over anyio.to_thread.run_sync


@router.post("/reports")
async def build_report(body: ReportIn, session: SessionDep) -> ReportOut:
    rows = (await session.scalars(select(Sale).where(Sale.day == body.day))).all()
    pdf = await anyio.to_thread.run_sync(render_pdf, rows)   # sync library, off the loop
    return ReportOut(size=len(pdf))
```

- Pass a callable plus args, not a called result: `run_sync(render_pdf, rows)`, not
  `run_sync(render_pdf(rows))`.
- Threadpool size is 40 by default (AnyIO limiter). Long blocking calls exhaust it and stall all
  `def` handlers. Raise it in lifespan if needed:
  `anyio.to_thread.current_default_thread_limiter().total_tokens = 100`.
- CPU-bound work: `ProcessPoolExecutor` created in lifespan +
  `await asyncio.get_running_loop().run_in_executor(pool, fn, arg)`, or a job queue if it takes
  seconds.

## Outgoing HTTP: one shared httpx.AsyncClient

```python
# BAD: new client per request -> new TCP+TLS handshake every call, no pooling
@router.get("/rates")
async def rates() -> Rates:
    async with httpx.AsyncClient() as client:
        r = await client.get("https://api.example.com/rates")
    return Rates.model_validate(r.json())

# GOOD: client from lifespan, timeouts explicit, status checked
@router.get("/rates")
async def rates(http: HttpDep) -> Rates:
    r = await http.get("/rates", timeout=5.0)
    r.raise_for_status()
    return Rates.model_validate_json(r.content)
```

- httpx default timeout is 5 s; always set it consciously per client
  (`httpx.Timeout(10.0, connect=3.0)`).
- Map upstream failures to a domain error (502/504 problem details), do not leak
  `httpx.HTTPStatusError` as a 500.
- Use `httpx.Limits(max_connections=..., max_keepalive_connections=...)` to cap fan-out.

## Concurrency inside a request

```python
# BAD: sequential awaits for independent calls
user = await users.get(uid)
orders = await orders_api.list(uid)

# GOOD: structured concurrency; one failure cancels the others
async with asyncio.TaskGroup() as tg:
    user_t = tg.create_task(users_api.get(uid))
    orders_t = tg.create_task(orders_api.list(uid))
user, orders = user_t.result(), orders_t.result()
```

- Never run concurrent queries on the same `AsyncSession` (one connection, not concurrency-safe):
  use separate sessions or keep DB calls sequential.
- Bound timeouts: `async with asyncio.timeout(3): ...` (3.11+) around slow upstreams.
- Do not `asyncio.create_task(...)` and forget it in a handler: the task may be garbage
  collected, exceptions are lost, and shutdown does not wait. Use `BackgroundTasks` or a queue.

## Async SQLAlchemy wiring

```python
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

engine = create_async_engine(
    "postgresql+psycopg://app:pw@db/app",  # psycopg 3 async; or postgresql+asyncpg://
    pool_size=10, max_overflow=5, pool_pre_ping=True, pool_recycle=1800,
)
sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
```

- Install `sqlalchemy[asyncio]`: SQLAlchemy 2.1 no longer installs `greenlet` by default and the
  async extension fails without it.
- `expire_on_commit=False`: after commit, attributes stay loaded. With the default `True`,
  touching `item.name` after commit triggers a lazy refresh, which in async raises
  `MissingGreenlet` ("greenlet_spawn has not been called").
- Never trigger lazy loads in async code. Load relationships with `selectinload()`/`joinedload()`
  in the query, or set `lazy="raise"` on relationships so mistakes fail loudly in tests. Details
  in the `databases` skill.
- `await session.refresh(obj)` after `flush()` to read server defaults (`created_at`).
- `AsyncAttrs` mixin (`await obj.awaitable_attrs.children`) exists for rare lazy access; prefer
  eager loading.
- Pool sizing per process: total connections = workers x (pool_size + max_overflow). Keep it
  under Postgres `max_connections` (minus admin headroom), or put PgBouncer in front.
- PgBouncer in transaction mode with asyncpg: disable prepared statement caching
  (`connect_args={"prepared_statement_cache_size": 0}` for asyncpg; with psycopg use
  `prepare_threshold=None`).
- Sync code that must use the DB (alembic env, scripts): use a sync engine with
  `postgresql+psycopg://` - same driver, no extra dependency.

## Streaming and long requests

- Streaming responses keep the request (and `scope="request"` dependencies, including the DB
  session) open until the stream ends. Load data first, close the session
  (`Depends(..., scope="function")`), then stream.
- SSE endpoints hold a connection per client; that counts against worker concurrency, not the
  threadpool, as long as the generator is async.

## Detecting blocking in development

```bash
PYTHONASYNCIODEBUG=1 uv run fastapi dev      # logs callbacks that block the loop > 100 ms
```

`loop.slow_callback_duration` controls the threshold. Python 3.14+ also offers
`python -m asyncio ps <pid>` / `pstree <pid>` to inspect running tasks of a live process.

## Checklist

- [ ] No `requests`, `time.sleep`, sync DB sessions, or `subprocess.run` inside `async def`.
- [ ] Ruff `ASYNC` rules enabled and clean.
- [ ] One `httpx.AsyncClient` per process, created in lifespan, timeouts set.
- [ ] `async_sessionmaker(..., expire_on_commit=False)`; no lazy loads in async paths.
- [ ] No fire-and-forget `create_task` in handlers.
- [ ] CPU-heavy work offloaded to processes or a queue.

Sources:
- https://fastapi.tiangolo.com/async/
- https://anyio.readthedocs.io/en/stable/threads.html
- https://www.python-httpx.org/async/
- https://www.python-httpx.org/advanced/timeouts/
- https://docs.sqlalchemy.org/en/21/orm/extensions/asyncio.html
- https://docs.sqlalchemy.org/en/21/changelog/migration_21.html
- https://docs.python.org/3/library/asyncio-dev.html
- https://docs.astral.sh/ruff/rules/#flake8-async-async
