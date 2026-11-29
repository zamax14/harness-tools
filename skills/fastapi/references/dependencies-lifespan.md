# Dependencies and lifespan

`Depends` is FastAPI's DI container: per-request values (session, current user, pagination
params) come from dependencies; process-wide resources (engines, HTTP clients, model weights)
come from `lifespan` and live on `app.state`.

## Annotated aliases

```python
# BAD: default-value form; repeated everywhere, and calling the function directly passes a Depends object
async def read_items(session: AsyncSession = Depends(get_session)): ...

# GOOD: declare once, reuse everywhere
SessionDep = Annotated[AsyncSession, Depends(get_session)]
CurrentUser = Annotated[User, Depends(get_current_user)]

async def read_items(session: SessionDep, user: CurrentUser) -> list[ItemRead]: ...
```

Also use `Annotated` for params: `limit: Annotated[int, Query(ge=1, le=100)] = 20`. Extra schema
keys go in `json_schema_extra={...}`; arbitrary kwargs to `Query`/`Path`/`Body` raise `TypeError`
since 0.155.

## Caching within a request

The same dependency used twice in one request runs once (`use_cache=True`, default). Both
`get_current_user` and `get_current_active_user` depending on `get_session` share one session.
Use `Depends(fn, use_cache=False)` only when you need a fresh value each time.

## Class and parametrized dependencies

```python
from dataclasses import dataclass

@dataclass
class Pagination:
    limit: Annotated[int, Query(ge=1, le=100)] = 20
    after: str | None = None

PageDep = Annotated[Pagination, Depends()]   # Depends() with no arg uses the annotated class
```

```python
class RequireRole:
    def __init__(self, role: str) -> None:
        self.role = role

    def __call__(self, user: CurrentUser) -> User:
        if self.role not in user.roles:
            raise ForbiddenError(f"requires role {self.role}")
        return user

AdminUser = Annotated[User, Depends(RequireRole("admin"))]
```

For several query parameters, also consider a Pydantic query model:
`params: Annotated[ListParams, Query()]` (0.115+). With `extra="forbid"` on that model, unknown
query keys are rejected - including keys declared by other params in the same location (0.160).

## Dependencies with `yield`

```python
async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessionmaker() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise            # always re-raise; swallowing hides the error from FastAPI
```

- Code after `yield` runs after the response is sent by default (`scope="request"`). An exception
  raised there cannot change the response; the client already got 200.
- `Depends(get_session, scope="function")` closes the dependency when the path function returns,
  before the response is sent. Use it when the response must reflect the commit result or when
  you stream a response and do not want to hold a DB connection for the whole stream.
- A `scope="request"` dependency cannot depend on a `scope="function"` one; the reverse is fine.
- Use exactly one `yield`. If you catch, re-raise (or raise a new `HTTPException`/domain error).

```python
# Commit must succeed before 201 is sent: flush early in the handler, or use function scope
SessionTxDep = Annotated[AsyncSession, Depends(get_session, scope="function")]
```

The skeleton in `examples/` keeps request scope but calls `await session.flush()` in handlers
that need constraint errors, which surfaces `IntegrityError` inside the handler.

## Limiting concurrency (0.163+)

```python
SessionDep = Annotated[AsyncSession, Depends(get_session, max_concurrency=10)]
```

- At most N requests hold a session at once; others wait without blocking a worker thread.
- The limit is per `Depends()` object: reuse the alias to share it. A new
  `Depends(get_session, max_concurrency=10)` per route gives each route its own limit.
- Per worker process and per event loop. 4 workers x 10 = 40 sessions; size it below the
  pool (`pool_size + max_overflow`) and the DB's `max_connections`.
- Put the limit where the resource is created. A request that needs a second session while
  holding the first can deadlock under a tight limit.

## Router- and app-level dependencies

```python
router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)])
app = FastAPI(dependencies=[Depends(verify_api_version)])
```

Use these for side-effect checks (auth guards, rate limits). Values are discarded; when the route
needs the user object, take it as a parameter instead (the cache prevents a second run).

## Lifespan

```python
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager

import httpx


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    settings = get_settings()
    async with AsyncExitStack() as stack:
        engine = make_engine(str(settings.database_url))
        stack.push_async_callback(engine.dispose)
        app.state.sessionmaker = make_sessionmaker(engine)
        app.state.http = await stack.enter_async_context(
            httpx.AsyncClient(timeout=httpx.Timeout(10.0), base_url=settings.payments_url)
        )
        yield
    # everything closes in reverse order, even if a later step failed


app = FastAPI(lifespan=lifespan)


def get_http(request: Request) -> httpx.AsyncClient:
    return request.app.state.http

HttpDep = Annotated[httpx.AsyncClient, Depends(get_http)]
```

Rules:
- `@app.on_event("startup"/"shutdown")` is legacy; FastAPI keeps a compatibility shim but do not
  write it. Mixing `on_event` with `lifespan` means the handlers do not run.
- Startup failures should crash the process (raise) so the orchestrator restarts it, rather
  than serving 500s with a half-initialized app.
- Do not run migrations in lifespan with multiple workers: N workers race on `alembic upgrade`.
  Run migrations as a separate deploy step / init container.
- Lifespan runs once per worker process. `--workers 4` means 4 engines and 4 pools.
- Alternative to `app.state`: lifespan can `yield {"http": client}`; values appear in
  `request.state`. Pick one style per app; `app.state` is easier to type with a helper dependency.
- Mounted sub-apps' lifespans do not run; put resources in the main app's lifespan.

## Typed access to state

`app.state` is untyped. Wrap each resource in a small dependency (as `get_http` above) so
handlers get a typed `Annotated` alias and tests can override it with `dependency_overrides`
instead of monkeypatching `app.state`.

## Pitfalls

- Dependency function declared `def` with blocking I/O: runs in threadpool, fine. Declared
  `async def` with blocking I/O: blocks the loop for everyone.
- Using `Request` in services: services become untestable outside HTTP. Pass plain values.
- Global module-level `session = SessionLocal()`: shared across requests and tasks; corrupts
  state under concurrency.
- Background task reusing the request's session or ORM objects: since 0.106 yield-dependency
  exit code may run before background tasks finish, so the session can already be closed. Pass
  ids to the task and open a new session inside it.

## Checklist

- [ ] Every repeated dependency has an `Annotated` alias.
- [ ] Every `yield` dependency re-raises in `except`.
- [ ] Engines/clients created in lifespan and closed after `yield`; none at import time.
- [ ] `max_concurrency` (if used) shared via one alias and sized below the pool.
- [ ] No migrations in lifespan for multi-worker deployments.

Sources:
- https://fastapi.tiangolo.com/tutorial/dependencies/
- https://fastapi.tiangolo.com/tutorial/dependencies/dependencies-with-yield/
- https://fastapi.tiangolo.com/tutorial/dependencies/classes-as-dependencies/
- https://fastapi.tiangolo.com/advanced/advanced-dependencies/
- https://fastapi.tiangolo.com/advanced/events/
- https://fastapi.tiangolo.com/tutorial/query-param-models/
- https://starlette.dev/lifespan/
