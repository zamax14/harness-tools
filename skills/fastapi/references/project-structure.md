# Project structure

Goal: each layer has one reason to change. HTTP concerns stay in routers, business rules in
services, SQL in repositories (or services, while queries are trivial), shapes in schemas.

## Layers and what they may import

| Layer | Contains | May import | Must not import |
|---|---|---|---|
| `routers/` | path operations, status codes, response models, auth deps | services, schemas, deps | SQL statements beyond trivial `session.get` |
| `services/` | business rules, orchestration, transactions boundaries | repositories, models, domain errors | `fastapi`, `Request`, `HTTPException` |
| `repositories/` | `select()` / `insert()` statements, loading strategy | models, `AsyncSession` | schemas, FastAPI |
| `schemas.py` | Pydantic request/response models | pydantic | SQLAlchemy |
| `models.py` | SQLAlchemy declarative models | sqlalchemy | pydantic, FastAPI |
| `errors.py` | domain exceptions + handler registration | fastapi (handlers only) | services |

Start small: routers + `db.py` + `schemas.py` + `models.py`. Add `services/` when a route does
more than load-validate-save, and `repositories/` when the same query appears in two services.
Do not create empty layers "for later" - an interface with one implementation is noise.

## Recommended tree

```text
pyproject.toml          [tool.fastapi] entrypoint = "app.main:app"
uv.lock
Dockerfile
migrations/             alembic env.py + versions/
src/app/
  __init__.py
  main.py               create_app(), lifespan
  config.py             Settings, get_settings
  db.py                 make_engine, make_sessionmaker, get_session, SessionDep
  security.py           hashing, JWT, CurrentUser
  errors.py             AppError tree, problem-details handlers
  models.py             or models/ package: one module per aggregate
  schemas.py            or schemas/ package mirroring routers
  routers/
    __init__.py
    items.py
    users.py
  services/
    items.py
tests/
  conftest.py           client + db fixtures
  test_items.py
```

Use the `src/` layout: tests then import the installed package, not files that happen to be in
the working directory, so packaging mistakes fail in CI instead of production.

For large codebases with many domains, switch to feature packages
(`app/items/{router,service,schemas,models}.py`) instead of one folder per layer. Pick one style
per repo; do not mix.

## App factory

```python
# BAD: module-level side effects, impossible to configure per test
engine = create_async_engine(os.environ["DATABASE_URL"])  # runs on import
app = FastAPI()

@app.on_event("startup")  # removed pattern; use lifespan
async def startup() -> None: ...
```

```python
# GOOD: factory + lifespan; import has no I/O
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import get_settings
from app.db import make_engine, make_sessionmaker
from app.errors import register_error_handlers
from app.routers import items, users


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    engine = make_engine(str(get_settings().database_url))
    app.state.sessionmaker = make_sessionmaker(engine)
    yield
    await engine.dispose()


def create_app() -> FastAPI:
    app = FastAPI(title="Example API", version="1.0.0", lifespan=lifespan)
    register_error_handlers(app)
    app.include_router(items.router)
    app.include_router(users.router)
    return app


app = create_app()
```

`app = create_app()` at module level is what `fastapi run` / uvicorn import. Typing note:
annotate `@asynccontextmanager` functions as `-> AsyncGenerator[None]`; typeshed now flags
`AsyncIterator` there as deprecated under pyright strict.

## Routers

```python
router = APIRouter(prefix="/items", tags=["items"])

@router.get("/{item_id}")
async def get_item(item_id: int, service: ItemServiceDep) -> ItemRead:
    return await service.get(item_id)
```

- One router per resource; set `prefix` and `tags` on the router, not on every route.
- Router-wide auth: `APIRouter(dependencies=[Depends(require_user)])` for deps whose value you do
  not need; use a parameter (`user: CurrentUser`) when you do.
- Since 0.137 routers are stored as a tree, so routes added to a router after
  `include_router()` still appear. Do not iterate `router.routes` to patch routes.
- Versioning: `app.include_router(v1_router, prefix="/v1")`. Do not mount a second FastAPI app
  unless you need separate middleware or docs.

## Services

```python
# services/items.py - no FastAPI imports, so it is reusable from CLI jobs and workers
class ItemService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, item_id: int) -> Item:
        item = await self.session.get(Item, item_id)
        if item is None:
            raise NotFoundError(f"Item {item_id} not found")
        return item


def get_item_service(session: SessionDep) -> ItemService:
    return ItemService(session)


ItemServiceDep = Annotated[ItemService, Depends(get_item_service)]
```

Return ORM objects from services and let the router's return type convert them
(`ItemRead` with `from_attributes=True`), or convert explicitly with `ItemRead.model_validate`.
Pick one per project; explicit conversion keeps pyright strict happy when return types differ.

## pyproject essentials

```toml
[project]
requires-python = ">=3.13"
dependencies = ["fastapi[standard]>=0.165", "pydantic-settings>=2.16", "sqlalchemy[asyncio]>=2.1"]

[tool.fastapi]
entrypoint = "app.main:app"   # lets `fastapi dev` / `fastapi run` find the app with no args
```

`fastapi[standard]` brings uvicorn[standard], fastapi-cli, httpx, python-multipart,
email-validator, jinja2, pydantic-settings, pydantic-extra-types and the OpenTelemetry SDK
(exporter auto-config is opt-in since 0.143: `FASTAPI_OTEL_AUTO_CONFIGURE=true`). Use plain
`fastapi` only for libraries that embed FastAPI.

## Checklist

- [ ] Importing `app.main` performs no network or DB I/O.
- [ ] `services/` have no `fastapi` imports; routers have no raw SQL beyond `session.get`.
- [ ] Every router has `prefix` and `tags`.
- [ ] `[tool.fastapi] entrypoint` set; `fastapi dev` works with no arguments.
- [ ] `src/` layout; tests import `app`, not relative paths.

Sources:
- https://fastapi.tiangolo.com/tutorial/bigger-applications/
- https://fastapi.tiangolo.com/fastapi-cli/
- https://fastapi.tiangolo.com/advanced/events/
- https://fastapi.tiangolo.com/release-notes/
- https://docs.astral.sh/uv/concepts/projects/init/
