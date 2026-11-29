# Error handling and problem details

Default: services raise domain exceptions; one module maps them to RFC 9457
`application/problem+json` responses. Clients get one consistent error shape; handlers stay free
of try/except boilerplate.

## RFC 9457 shape

```json
{
  "type": "https://api.example.com/problems/insufficient-funds",
  "title": "Insufficient funds",
  "status": 409,
  "detail": "Balance 30.00 is less than 50.00",
  "instance": "/accounts/12/transfers",
  "balance": "30.00"
}
```

- `type`: URI identifying the problem class (`about:blank` when the status says it all).
- `title`: stable, human-readable summary per `type` (do not put request data in it).
- `status`: same as the HTTP status.
- `detail`: this occurrence, human-readable. Never stack traces or SQL.
- `instance`: the request path or an error id.
- Extension members (like `balance`, `errors`) are allowed at the top level.
- Content-Type `application/problem+json`. RFC 9457 obsoletes RFC 7807; same format.

## Domain exception tree

```python
from fastapi import status


class AppError(Exception):
    status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    title = "Internal error"
    type = "about:blank"

    def __init__(self, detail: str, **extra: object) -> None:
        super().__init__(detail)
        self.detail = detail
        self.extra = extra


class NotFoundError(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    title = "Not found"


class ConflictError(AppError):
    status_code = status.HTTP_409_CONFLICT
    title = "Conflict"


class ForbiddenError(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    title = "Forbidden"


class UpstreamError(AppError):
    status_code = status.HTTP_502_BAD_GATEWAY
    title = "Upstream service failed"
```

```python
# BAD: HTTP leaks into the service layer; the service cannot be reused from a CLI or worker
class OrderService:
    async def cancel(self, order_id: int) -> None:
        order = await self.repo.get(order_id)
        if order is None:
            raise HTTPException(404, "not found")

# GOOD
        if order is None:
            raise NotFoundError(f"Order {order_id} not found")
```

## Handlers

```python
import logging
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger(__name__)
PROBLEM = "application/problem+json"


def problem(request: Request, status: int, title: str, detail: str | None = None,
            type_: str = "about:blank", headers: dict[str, str] | None = None,
            **extra: object) -> JSONResponse:
    body = {"type": type_, "title": title, "status": status, "instance": request.url.path, **extra}
    if detail:
        body["detail"] = detail
    return JSONResponse(jsonable_encoder(body), status_code=status, media_type=PROBLEM,
                        headers=headers)


async def app_error(request: Request, exc: AppError) -> JSONResponse:
    return problem(request, exc.status_code, exc.title, exc.detail, exc.type, **exc.extra)


async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    # covers HTTPException raised by FastAPI itself (404 route not found, 405, 401 from security)
    return problem(request, exc.status_code, exc.detail if isinstance(exc.detail, str) else "Error",
                   headers=dict(exc.headers or {}))


async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
    return problem(request, 422, "Validation failed", "Request is invalid", errors=errors)


async def unhandled(request: Request, exc: Exception) -> JSONResponse:
    log.exception("unhandled error on %s %s", request.method, request.url.path)
    return problem(request, 500, "Internal error")


def register_error_handlers(app: FastAPI) -> None:
    app.exception_handler(AppError)(app_error)
    app.exception_handler(StarletteHTTPException)(http_error)
    app.exception_handler(RequestValidationError)(validation_error)
    app.exception_handler(Exception)(unhandled)
```

Notes:
- Register on `StarletteHTTPException`, not `fastapi.HTTPException`, so framework-raised 404/405
  also become problem details.
- Preserve `exc.headers`: OAuth2 401s must keep `WWW-Authenticate: Bearer`.
- Do not echo `exc.body` / the `input` key of validation errors back: they can contain passwords.
  Filtering to `loc`, `msg`, `type` avoids that.
- `Exception` handler: Starlette routes it through `ServerErrorMiddleware`, so it always returns
  500 and the exception is still re-raised for the server log. Log with `log.exception` once.
- Pyright strict: `app.add_exception_handler(AppError, handler)` rejects handlers typed with a
  narrower exception; the decorator form `app.exception_handler(AppError)(handler)` type-checks.

## Translating DB errors

```python
from sqlalchemy.exc import IntegrityError

async def create_user(self, data: UserCreate) -> User:
    user = User(**data.model_dump(exclude={"password"}), hashed_password=hash_pw(data.password))
    self.session.add(user)
    try:
        await self.session.flush()
    except IntegrityError as exc:
        # rely on the DB unique constraint; a pre-check SELECT races under concurrency
        raise ConflictError("Email already registered") from exc
    return user
```

- Flush inside the service to catch the error where it has meaning. If it only surfaces at the
  commit in the session dependency (after the response for `scope="request"`), the client already
  got 201.
- Check the constraint name (`exc.orig.diag.constraint_name` with psycopg) when a table has
  several unique constraints and messages differ.

## Documenting errors in OpenAPI

```python
class Problem(BaseModel):
    type: str = "about:blank"
    title: str
    status: int
    detail: str | None = None
    instance: str | None = None

PROBLEM_RESPONSES = {
    404: {"model": Problem, "description": "Not found", "content": {"application/problem+json": {}}},
    409: {"model": Problem, "description": "Conflict"},
}

@router.get("/{item_id}", responses=PROBLEM_RESPONSES)
async def get_item(...) -> ItemRead: ...
```

Set `responses` per router (`APIRouter(responses={...})`) for codes shared by all routes
(401, 403), per route for specific ones.

## What not to do

- `except Exception: return {"error": str(exc)}` in handlers: 200 status with an error body,
  leaks internals, skips logging.
- Returning `JSONResponse(status_code=404, content=...)` ad hoc in routes: inconsistent shapes;
  raise the domain error.
- `HTTPException(status_code=400, detail=str(exc))` with database exception text: leaks schema.
- Catching and re-raising in every route "for logging": the handler already logs once.
- 500 for client mistakes: validate input with Pydantic so they become 422, and map known
  business violations to 4xx.

## Status code cheat sheet

| Situation | Code |
|---|---|
| Malformed body / wrong types | 422 (FastAPI default) |
| Missing or non-JSON `Content-Type` on a JSON body | 422 (body not parsed; `strict_content_type`, default on) |
| Body too large (`max_body_size`) | 413 |
| No / invalid credentials | 401 + `WWW-Authenticate` |
| Authenticated but not allowed | 403 (or 404 to hide existence) |
| Unique violation, state conflict, version mismatch | 409 |
| Precondition (`If-Match`) failed | 412 |
| Rate limited | 429 + `Retry-After` |
| Upstream failed / timed out | 502 / 504 |

## Checklist

- [ ] No `HTTPException` below the router layer.
- [ ] Handlers registered for `AppError`, `StarletteHTTPException`, `RequestValidationError`, `Exception`.
- [ ] Responses use `application/problem+json`; 401 keeps `WWW-Authenticate`.
- [ ] Validation errors do not echo input values.
- [ ] Unique violations come from DB constraints mapped to 409, not pre-check SELECTs.
- [ ] Error responses documented via `responses=`.

Sources:
- https://www.rfc-editor.org/rfc/rfc9457.html
- https://fastapi.tiangolo.com/tutorial/handling-errors/
- https://fastapi.tiangolo.com/advanced/additional-responses/
- https://starlette.dev/exceptions/
- https://fastapi.tiangolo.com/advanced/strict-content-type/
- https://fastapi.tiangolo.com/advanced/request-body-limits/
