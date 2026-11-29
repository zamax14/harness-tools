# HTTP API errors: RFC 9457 problem details

RFC 9457 (July 2023) obsoletes RFC 7807. Use it for every non-2xx JSON response.

## 1. The format

Media type: `application/problem+json`.

| Member | Meaning | Rule |
|---|---|---|
| `type` | URI identifying the problem type | Default `about:blank` (then `title` = HTTP reason phrase). Stable; part of your API contract. |
| `title` | Short human summary of the *type* | Same for every occurrence of the type; do not interpolate values. |
| `status` | HTTP status code | Must match the actual response status. |
| `detail` | Human explanation of *this occurrence* | Clients SHOULD NOT parse it; put machine data in extensions. |
| `instance` | URI of this occurrence | Often the request path or an error id. |
| extensions | Any extra members | e.g. `code`, `errors`, `request_id`, `retry_after`. |

```json
{
  "type": "https://api.example.com/problems/insufficient-stock",
  "title": "Insufficient stock",
  "status": 409,
  "detail": "Only 2 units of SKU-123 are available.",
  "instance": "/orders/8f1c",
  "code": "insufficient_stock",
  "available": 2,
  "request_id": "01JD7X..."
}
```

Validation errors: one problem with an `errors` array (pointer + message per field):

```json
{
  "type": "https://api.example.com/problems/validation",
  "title": "Request validation failed",
  "status": 422,
  "errors": [
    { "pointer": "#/email", "detail": "value is not a valid email address" }
  ]
}
```

## 2. Status mapping from the domain hierarchy

| Domain error | Status |
|---|---|
| `InvalidInput` | 400 (or 422 for schema validation) |
| not authenticated | 401 (+ `WWW-Authenticate`) |
| `PermissionDenied` | 403 (or 404 to hide existence) |
| `NotFound` | 404 |
| `Conflict` | 409 |
| rate limited | 429 (+ `Retry-After`) |
| `DependencyUnavailable` | 503 (+ `Retry-After` when known) |
| anything else | 500, generic body, no details |

## 3. FastAPI: one handler per category, translate at the boundary

Domain code raises `AppError` subclasses (see `error-design-python.md`); only this module knows
about HTTP.

```python
# app/api/problems.py
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.errors import (
    AppError, Conflict, DependencyUnavailable, InvalidInput, NotFound, PermissionDenied,
)

log = logging.getLogger(__name__)

PROBLEM_BASE = "https://api.example.com/problems/"
STATUS: list[tuple[type[AppError], int]] = [
    (NotFound, 404),
    (Conflict, 409),
    (InvalidInput, 400),
    (PermissionDenied, 403),
    (DependencyUnavailable, 503),
]


def problem(status: int, title: str, request: Request, **extra: object) -> JSONResponse:
    body = {
        "type": extra.pop("type", "about:blank"),
        "title": title,
        "status": status,
        "instance": request.url.path,
        "request_id": getattr(request.state, "request_id", None),
        **extra,
    }
    return JSONResponse(body, status_code=status, media_type="application/problem+json")


async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    status = next((s for cls, s in STATUS if isinstance(exc, cls)), 500)
    if status >= 500:
        log.error("request.app_error", exc_info=exc)
    return problem(
        status,
        title=exc.code.replace("_", " ").capitalize(),
        request=request,
        type=PROBLEM_BASE + exc.code.replace("_", "-"),
        detail=str(exc),
        code=exc.code,
    )


async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = [
        {"pointer": "#/" + "/".join(str(p) for p in e["loc"][1:]), "detail": e["msg"]}
        for e in exc.errors()
    ]
    return problem(422, "Request validation failed", request,
                   type=PROBLEM_BASE + "validation", errors=errors)


async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    resp = problem(exc.status_code, str(exc.detail), request)
    if exc.headers:
        resp.headers.update(exc.headers)
    return resp


async def unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
    log.exception("request.unhandled")  # full traceback goes to logs only
    return problem(500, "Internal Server Error", request)


def install(app: FastAPI) -> None:
    app.add_exception_handler(AppError, app_error_handler)
    app.add_exception_handler(RequestValidationError, validation_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(Exception, unhandled_handler)
```

Notes:

- Register the handler on `starlette.exceptions.HTTPException`, not `fastapi.HTTPException`,
  so 404s for unknown routes and 405s from the router are also converted.
- The `Exception` handler is invoked by Starlette's `ServerErrorMiddleware`; the exception is
  still re-raised afterwards so the server logs it. Do not log twice — either rely on
  uvicorn's error log or log here and keep uvicorn's `uvicorn.error` quiet for that case.
- `str(exc)` as `detail` is safe only because `AppError` messages are written by you.
  Never put `str(exc)` of arbitrary exceptions (SQL errors, upstream bodies) in a response.
- Document the problem responses in OpenAPI: `responses={404: {"description": "...", "content": {"application/problem+json": {}}}}`
  on routes, or a shared dict reused across routers.
- Keep `title` stable per type; this implementation derives it from `code`. A dict
  `code -> title` is fine once you have user-facing copy.

## 4. Raising from routes

```python
@router.get("/orders/{order_id}")
async def get_order(order_id: int, svc: OrderServiceDep) -> OrderOut:
    return await svc.get(order_id)   # raises OrderNotFound -> 404 problem; no try/except here
```

```python
# BAD: every route re-implements mapping, inconsistently
@router.get("/orders/{order_id}")
async def get_order(order_id: int, svc: OrderServiceDep):
    try:
        return await svc.get(order_id)
    except Exception as e:
        raise HTTPException(500, detail=str(e))  # leaks internals, wrong status for not-found
```

## 5. Testing the contract

```python
from fastapi.testclient import TestClient

def test_missing_order_is_problem(client: TestClient):
    r = client.get("/orders/999")
    assert r.status_code == 404
    assert r.headers["content-type"] == "application/problem+json"
    body = r.json()
    assert body["code"] == "order_not_found"
    assert body["status"] == 404
    assert "Traceback" not in r.text

def test_unhandled_error_is_generic(client_raising_runtime_error: TestClient):
    r = client_raising_runtime_error.get("/boom")
    assert r.status_code == 500
    assert r.json()["title"] == "Internal Server Error"
    assert "detail" not in r.json()
```

Use `TestClient(app, raise_server_exceptions=False)` to assert on the 500 response instead
of the test re-raising the exception.

## 6. TypeScript client: parse problems once

```ts
import { z } from "zod";

export const Problem = z.looseObject({
  type: z.string().default("about:blank"),
  title: z.string().optional(),
  status: z.number().int().optional(),
  detail: z.string().optional(),
  instance: z.string().optional(),
  code: z.string().optional(),
  request_id: z.string().optional(),
  errors: z.array(z.object({ pointer: z.string(), detail: z.string() })).optional(),
});
export type Problem = z.infer<typeof Problem>;

export class ApiError extends Error {
  constructor(readonly status: number, readonly problem: Problem, options?: ErrorOptions) {
    super(problem.title ?? `HTTP ${status}`, options);
    this.name = "ApiError";
  }
}

export async function api<T>(path: string, schema: z.ZodType<T>, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { ...init, signal: init?.signal ?? AbortSignal.timeout(10_000) });
  if (!res.ok) {
    const isProblem = res.headers.get("content-type")?.includes("application/problem+json");
    const raw = isProblem ? await res.json().catch(() => ({})) : {};
    const parsed = Problem.safeParse(raw);
    throw new ApiError(res.status, parsed.success ? parsed.data : { type: "about:blank" });
  }
  return schema.parse(await res.json());
}
```

Branch on `problem.code` (or `type`), never on `detail` text. Map `errors[].pointer` to form
fields (`#/email` -> `email`) for inline validation messages.

## 7. Checklist

- [ ] Every non-2xx JSON response has `Content-Type: application/problem+json`.
- [ ] `status` in body equals the response status.
- [ ] 500 responses contain no exception text, no stack, no SQL.
- [ ] Each response carries a `request_id` that appears in the logs.
- [ ] `type` URIs / `code` values are documented and never renamed.
- [ ] 429 / 503 include `Retry-After` when the server knows it.

Sources:
- https://www.rfc-editor.org/rfc/rfc9457.html
- https://fastapi.tiangolo.com/tutorial/handling-errors/
- https://www.starlette.io/exceptions/
- https://fastapi.tiangolo.com/advanced/additional-responses/
- https://zod.dev/api#objects
