# API design: responses, pagination, OpenAPI, limits, background work, streaming

## Response models

```python
# BAD: dict out; no filtering, no schema, ORM attrs (hashed_password) can leak
@router.get("/users/{uid}")
async def get_user(uid: int, session: SessionDep):
    user = await session.get(User, uid)
    return user.__dict__

# GOOD: return type is the contract
@router.get("/users/{uid}")
async def get_user(uid: int, session: SessionDep) -> UserRead:
    ...
    return UserRead.model_validate(user)
```

- Prefer the return annotation over `response_model=`. Use `response_model=` only when the function
  returns something different from the documented type (e.g. returns ORM object, documents
  `UserRead`) or for `response_model=None` on routes returning a raw `Response`.
- Since FastAPI 0.130 serialization of declared return types runs in Pydantic's Rust core;
  `ORJSONResponse`/`UJSONResponse` are deprecated (0.131). Do not add orjson for speed.
- Status codes: `status_code=201` for create, `204` for delete with `-> None` and no body.
- `response_model_exclude_none=True` only if the API contract says absent == null; otherwise keep
  explicit `null`s (clients can tell "unknown" from "not sent").

## Pagination

| Style | Use when | Cost |
|---|---|---|
| Keyset / cursor (`after=<last sort key>`) | default; feeds, large or growing tables, infinite scroll | O(page) with an index on the sort key; stable under inserts |
| Offset (`limit` + `offset`) | small admin tables, need "page 7 of 12" | DB scans and discards `offset` rows; rows shift on inserts |

Keyset over a non-unique sort key needs a tiebreaker: sort by `(created_at, id)` and compare the
tuple.

```python
from sqlalchemy import select, tuple_

stmt = select(Item).order_by(Item.created_at.desc(), Item.id.desc()).limit(limit + 1)
if cursor:
    ts, last_id = decode_cursor(cursor)            # opaque base64 of "iso_ts|id"
    stmt = stmt.where(tuple_(Item.created_at, Item.id) < (ts, last_id))
rows = list((await session.scalars(stmt)).all())
has_more = len(rows) > limit                       # fetch limit+1 instead of a COUNT(*)
rows = rows[:limit]
next_cursor = encode_cursor(rows[-1].created_at, rows[-1].id) if has_more else None
```

- Cap `limit` (`Query(ge=1, le=100)`). Unbounded `limit` is a DoS vector.
- Make cursors opaque (base64) so clients do not build them, and you can change the encoding.
- Avoid `COUNT(*)` totals on large tables; return `has_more`/`next_cursor`. If a total is
  required, make it a separate, cacheable endpoint or approximate.
- Response envelope: `Page[T]` generic (`items`, `next_cursor`); see `models-settings.md`.

## OpenAPI quality

```python
def unique_id(route: APIRoute) -> str:
    return f"{route.tags[0]}-{route.name}" if route.tags else route.name

app = FastAPI(
    title="Orders API",
    version="1.4.0",
    summary="Order management",
    generate_unique_id_function=unique_id,   # readable client method names
    openapi_tags=[{"name": "orders", "description": "Create and track orders"}],
)


@router.post(
    "",
    status_code=201,
    summary="Create an order",
    responses={409: {"model": Problem, "description": "Duplicate idempotency key"}},
)
async def create_order(body: OrderCreate, ...) -> OrderRead:
    """Creates an order and reserves stock.

    Markdown here becomes the operation description.
    """
```

- Default operationIds (`create_order_orders_post`) make ugly generated clients; set
  `generate_unique_id_function`. Function names must be unique per tag.
- Examples: `Field(examples=[...])` on fields or `model_config = ConfigDict(json_schema_extra=
  {"examples": [{...}]})`. For `Query`/`Body` use `examples=`/`openapi_examples=`.
- Document every non-2xx you return (`responses=`), at least 401/403/404/409/422.
- Hide internal routes with `include_in_schema=False` (health checks, webhooks receivers).
- Disable docs in production only if the API is private: `FastAPI(docs_url=None, redoc_url=None,
  openapi_url=None)`; keep `openapi.json` reachable for client generation in CI.
- Generate TS clients from `openapi.json` (openapi-ts / orval / hey-api) instead of hand-writing
  fetch calls; commit or CI-check the generated client.
- Enum fields: use `StrEnum` or `Literal[...]` so OpenAPI lists allowed values.

## CORS

```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,          # explicit list: ["https://app.example.com"]
    allow_credentials=True,                        # only if you use cookies / auth headers from browsers
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
    max_age=600,
)
```

- `allow_origins=["*"]` with `allow_credentials=True` is invalid per the CORS spec (browsers
  reject it); Starlette then reflects origins, which is effectively allowing everyone. Never.
- Preview deployments: `allow_origin_regex=r"https://.*\.preview\.example\.com"`, anchored.
- CORS is browser-enforced only; it is not access control. Server-to-server calls ignore it.
- Middleware order: CORS should be added last (outermost) so error responses also carry CORS
  headers.

## Request limits (FastAPI 0.164+ / 0.165+)

```python
app = FastAPI(max_body_size=1 * 1024 * 1024)                          # 1 MiB default for JSON APIs
uploads = APIRouter(prefix="/uploads", max_body_size=100 * 1024 * 1024)

@uploads.post("/avatar", max_body_size=5 * 1024 * 1024)
async def avatar(file: UploadFile) -> AvatarOut: ...

app = FastAPI(form_limits={"max_fields": 50, "max_files": 5, "max_part_size": 1024 * 1024})
```

- Without `max_body_size` anywhere, the body is unlimited. Set it on the app; raise per router or
  route. Exceeding it returns 413. Also set a limit at the proxy (nginx `client_max_body_size`).
- `form_limits` bounds multipart parsing (fields, files, per-part size); exceeding returns 400.
- Middleware that reads the body runs before route selection, so the app-level limit applies.

## strict_content_type (0.132+, default on)

JSON bodies require a JSON `Content-Type`; requests without one are not parsed (422). This blocks
a CSRF variant that sends bodies without preflight. Keep it on; set
`strict_content_type=False` only for legacy clients you cannot fix, ideally per route.

## Background work

| Work | Use |
|---|---|
| < few seconds, losing it on crash is acceptable (send email, audit log) | `BackgroundTasks` |
| Must not be lost, needs retries, scheduling, or takes long | queue: arq/SAQ (async, Redis), Celery/Dramatiq, or a DB outbox table |
| CPU heavy | queue with separate worker processes |
| Periodic | scheduler (cron, Celery beat, APScheduler in a dedicated process) |

```python
@router.post("/signup", status_code=201)
async def signup(body: UserCreate, tasks: BackgroundTasks, service: UserServiceDep) -> UserRead:
    user = await service.create(body)
    tasks.add_task(send_welcome_email, user_id=user.id)   # pass ids, not ORM objects or the session
    return UserRead.model_validate(user)
```

- Background tasks run in the same worker after the response; a deploy or crash drops them.
- Open a fresh DB session inside the task. The request session may already be closed.
- Transactional outbox for "write + notify" atomicity: insert an `outbox` row in the same
  transaction, a worker publishes it.

## Streaming

```python
from collections.abc import AsyncIterable
from fastapi.sse import EventSourceResponse, ServerSentEvent


@router.get("/events", response_class=EventSourceResponse)
async def events(...) -> AsyncIterable[ServerSentEvent]:
    async for update in feed():
        yield ServerSentEvent(data=update, event="order_update", id=str(update.seq))


@router.get("/export")                       # JSON Lines: one validated item per line
async def export(...) -> AsyncIterable[ItemRead]:
    async for row in rows():
        yield ItemRead.model_validate(row)
```

- SSE support is built in since 0.135: `fastapi.sse.EventSourceResponse` sends keep-alive pings
  every 15 s and sets `Cache-Control: no-cache` and `X-Accel-Buffering: no`.
- `yield`-based JSON Lines streaming since 0.134; items are validated against the annotated type.
- Use `StreamingResponse` for raw bytes (files, CSV).
- Streams hold request-scoped dependencies open until they end; load data and release the DB
  session first (`scope="function"`), or open short sessions inside the generator.

## Idempotency and concurrency control

- POST that creates money/orders: accept an `Idempotency-Key` header, store it with a unique
  constraint and the response; replay the stored response on retry.
- Optimistic locking for PATCH: expose a `version` / `ETag`, require `If-Match`, return 412 on
  mismatch (SQLAlchemy `version_id_col`).

## Checklist

- [ ] Every route has a return type or `response_model`; no dict/ORM returns.
- [ ] Lists are paginated with capped `limit`; keyset by default.
- [ ] `generate_unique_id_function` set; error responses documented; examples on input models.
- [ ] CORS lists explicit origins; never `*` with credentials.
- [ ] `max_body_size` set on the app.
- [ ] Durable work goes to a queue, not `BackgroundTasks`.

Sources:
- https://fastapi.tiangolo.com/tutorial/response-model/
- https://fastapi.tiangolo.com/advanced/generate-clients/
- https://fastapi.tiangolo.com/tutorial/metadata/
- https://fastapi.tiangolo.com/tutorial/schema-extra-example/
- https://fastapi.tiangolo.com/tutorial/cors/
- https://fastapi.tiangolo.com/advanced/request-body-limits/
- https://fastapi.tiangolo.com/advanced/strict-content-type/
- https://fastapi.tiangolo.com/tutorial/background-tasks/
- https://fastapi.tiangolo.com/tutorial/server-sent-events/
- https://fastapi.tiangolo.com/tutorial/stream-json-lines/
- https://fastapi.tiangolo.com/release-notes/
