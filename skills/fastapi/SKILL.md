---
description: FastAPI + Pydantic v2 + async SQLAlchemy 2.x services - layout, settings, Depends/lifespan, async correctness, problem-details errors, OAuth2/JWT auth, pagination, OpenAPI, testing with dependency_overrides, Docker/uv deployment. Use when building, reviewing or debugging a FastAPI app or endpoint.
---

# FastAPI

Baseline (verified Nov 2026): FastAPI 0.165 (Python >= 3.11), Starlette 1.x, Pydantic 2.14,
pydantic-settings 2.16, SQLAlchemy 2.1 (`sqlalchemy[asyncio]` extra is required for async),
alembic 1.20, PyJWT 2.15, pwdlib 0.4, pytest 9. A runnable skeleton lives in
`${CLAUDE_SKILL_DIR}/examples/` (copy it, then `uv sync && uv run pytest`).

## Core rules

- Use `Annotated[T, Depends(fn)]` and name it once (`SessionDep`, `CurrentUser`). Never the
  `x: T = Depends(fn)` default form - it breaks plain calls and repeats itself per route.
- Declare the return type (`-> ItemRead`) instead of returning dicts. It filters output (no leaked
  `hashed_password`), documents the schema, and since 0.130 serializes in Rust via Pydantic.
- Separate schemas: `XCreate` / `XUpdate` (input, `extra="forbid"`) and `XRead`
  (`from_attributes=True`). Never accept or return ORM models directly.
- Settings come from one `BaseSettings` subclass behind `@lru_cache get_settings()`. Never call
  `os.environ` in handlers; secrets are `SecretStr`.
- Create clients, engines and pools in `lifespan`, store them on `app.state`, close them after
  `yield`. Never at import time (tests and workers then share sockets) and never per request.
- `async def` handlers must never block: no `requests`, `time.sleep`, sync DB drivers, or large
  CPU work. Use `httpx.AsyncClient`, async drivers, or `anyio.to_thread.run_sync`. If a handler
  only calls sync code, write it as plain `def` (FastAPI runs it in the threadpool).
- One `AsyncSession` per request via a `yield` dependency that commits on success and rolls back
  on error; `async_sessionmaker(engine, expire_on_commit=False)`. Never share a session across
  tasks or requests.
- `await session.flush()` inside the handler when you need constraint errors (409) or generated
  ids; a failure at the commit after `yield` happens too late to change the response cleanly.
- Raise domain exceptions (`NotFoundError`, `ConflictError`) from services; map them to
  RFC 9457 `application/problem+json` in one place with exception handlers. Do not raise
  `HTTPException` from repositories or services.
- Keep the defaults that protect you: `strict_content_type` (0.132+) and set `max_body_size`
  on the app (0.164+); never `CORSMiddleware(allow_origins=["*"], allow_credentials=True)`.
- Hash passwords with `pwdlib` (`PasswordHash.recommended()`, argon2) and sign JWTs with PyJWT;
  `passlib` and `python-jose` are unmaintained. Always pass `algorithms=[...]` to `jwt.decode`.
- Tests override dependencies (`app.dependency_overrides[get_session] = ...`) and call the app in
  process (`httpx.AsyncClient(transport=ASGITransport(app=app))`). Clear overrides after each test.
- Production: `fastapi run` (uvicorn) with one process per container; `--workers N` only on a
  plain VM. Gunicorn is no longer needed for worker management.

## Removed or changed APIs (do not generate the old form)

| Old | Now |
|---|---|
| `@app.on_event("startup")` | `FastAPI(lifespan=...)` async context manager |
| `pydantic.v1`, `class Config`, `.dict()`, `orm_mode` | `model_config = ConfigDict(...)`, `.model_dump()`, `from_attributes=True` (v1 dropped in 0.128) |
| `Query(custom=...)` extra kwargs | `Query(json_schema_extra={...})` (removed 0.155) |
| `FastAPI(root_path=...)` | `fastapi run --root-path /api` (deprecated 0.146) |
| `ORJSONResponse` / `UJSONResponse` | default response with a declared return type (deprecated 0.131) |
| iterating/mutating `router.routes` | treat as internal; it is a tree since 0.137 |
| sending `null` to get a body default | omit the field; explicit `null` is validated as `None` (0.151) |

## Decisions

| Need | Default | Deviate when |
|---|---|---|
| Work after response, seconds, loss OK | `BackgroundTasks` | must survive restarts or retry: queue (arq, Celery, SAQ, Dramatiq) |
| Pagination | keyset (`after` cursor) | small admin tables needing page numbers: limit/offset |
| Push to client | SSE `response_class=EventSourceResponse` | bidirectional: WebSocket |
| Streaming many records | `yield` items with `-> AsyncIterable[Item]` (JSON Lines) | file download: `StreamingResponse` |
| Postgres async driver | `postgresql+psycopg://` (one driver for app and alembic) | hot path benchmarks favor asyncpg |
| Auth | OAuth2 password + short JWT for first-party | third-party login/SSO: external IdP (OIDC), verify its JWTs |
| Validation errors | problem details with `errors` list | public API already contracted to FastAPI's default shape |
| Limit DB concurrency | `Depends(get_session, max_concurrency=N)` on the shared alias | pool sizing alone suffices |

## Layout (default)

```text
src/app/
  main.py          create_app(), lifespan, middleware, include_router
  config.py        Settings + get_settings()
  db.py            engine/sessionmaker factories, get_session, SessionDep
  models.py        SQLAlchemy models (split into package when > ~300 lines)
  schemas.py       Pydantic request/response models
  errors.py        domain exceptions + problem-details handlers
  security.py      password hashing, JWT, CurrentUser dependency
  routers/<x>.py   HTTP only: parse, call service, return schema
  services/<x>.py  business rules; no FastAPI imports (add when logic exceeds CRUD)
migrations/        alembic (alembic init -t pyproject_async migrations)
tests/
```

## References

- `${CLAUDE_SKILL_DIR}/references/project-structure.md` - starting or reorganizing an app: layers, what goes where, app factory, routers.
- `${CLAUDE_SKILL_DIR}/references/models-settings.md` - writing Pydantic v2 schemas, validators, generics, or pydantic-settings config.
- `${CLAUDE_SKILL_DIR}/references/dependencies-lifespan.md` - writing dependencies, `yield` scopes, `max_concurrency`, lifespan resources.
- `${CLAUDE_SKILL_DIR}/references/async-correctness.md` - anything touching I/O in handlers, sessions, threadpools, outgoing HTTP.
- `${CLAUDE_SKILL_DIR}/references/errors.md` - error responses, exception handlers, problem details, logging unhandled errors.
- `${CLAUDE_SKILL_DIR}/references/auth.md` - login, JWT, password hashing, scopes, API keys.
- `${CLAUDE_SKILL_DIR}/references/api-design.md` - response models, pagination, OpenAPI quality, CORS, body limits, background work, SSE/streaming.
- `${CLAUDE_SKILL_DIR}/references/testing.md` - writing tests: overrides, async client, lifespan, DB isolation, pytest config.
- `${CLAUDE_SKILL_DIR}/references/deployment.md` - Dockerfile, workers, proxies, health checks, production settings.

## Related skills

- `python` - typing, uv/ruff/pyright setup, asyncio fundamentals.
- `databases` - schema design, indexes, eager loading (N+1), alembic migrations, transactions.
