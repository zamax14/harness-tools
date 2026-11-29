# Errors: RFC 9457 Problem Details

RFC 9457 (July 2023) obsoletes RFC 7807. It defines `application/problem+json`: a JSON object
describing an error so clients can handle it generically, and adds guidance for multiple
problems and a registry of common problem types.

## Shape

```http
HTTP/1.1 422 Unprocessable Content
Content-Type: application/problem+json

{
  "type": "https://api.example.com/problems/insufficient-funds",
  "title": "Insufficient funds",
  "status": 422,
  "detail": "Account acc_12 balance is 30.00 EUR; transfer requires 50.00 EUR.",
  "instance": "/transfers/req_01JD3ZQ9",
  "balance": 3000,
  "currency": "EUR",
  "request_id": "req_01JD3ZQ9"
}
```

| Member | Meaning | Rules |
|--------|---------|-------|
| `type` | URI identifying the problem type | Primary key for client logic. Stable. Ideally resolves to human docs. Default `about:blank` (then `title` = HTTP status phrase). |
| `title` | short human summary of the **type** | Same for every occurrence of the type; do not interpolate values. |
| `status` | HTTP status code | Must match the actual response status. |
| `detail` | human explanation of **this occurrence** | Helps the client fix the request; not for parsing. |
| `instance` | URI for this occurrence | Use a request/trace id URI so support can find logs. |
| extensions | any extra members | Typed, documented fields (`balance`, `errors`, `retry_after`). Clients ignore unknown ones. |

Rules:
- Clients branch on `type` (and `status`), never on `title`/`detail` text.
- Define a finite catalog of problem types, documented in the OpenAPI components; do not mint a
  new type per message.
- Use `about:blank` for plain HTTP errors with nothing to add (404, 405).
- Do not expose internals: no stack traces, SQL, hostnames, library names. Log them server-side
  keyed by `request_id`.
- Same format for every error, including 401/403/404/429/500 from gateways and frameworks -
  configure the framework's default handlers.

## Validation errors (multiple problems)

RFC 9457 recommends, when several problems of the same type occur, one problem with an
extension array. Use JSON Pointer (RFC 6901) to point at the offending field:

```json
{
  "type": "https://api.example.com/problems/validation-error",
  "title": "Request validation failed",
  "status": 400,
  "detail": "2 fields are invalid.",
  "instance": "/requests/req_01JD3ZR2",
  "errors": [
    { "pointer": "/email", "detail": "must be a valid email address", "code": "invalid_format" },
    { "pointer": "/items/2/quantity", "detail": "must be >= 1", "code": "too_small" }
  ]
}
```

- `pointer` for body fields (JSON Pointer), `parameter` for query params, `header` for headers.
- `code` is a machine-readable, stable reason per field (map from validator codes).
- Return **all** validation errors at once, not only the first.

Mapping from Zod (TypeScript):

```ts
import type { z } from "zod";

export function validationProblem(error: z.ZodError, instance: string) {
  return {
    type: "https://api.example.com/problems/validation-error",
    title: "Request validation failed",
    status: 400,
    detail: `${error.issues.length} field(s) are invalid.`,
    instance,
    errors: error.issues.map((i) => ({
      pointer: "/" + i.path.map((p) => String(p).replaceAll("~", "~0").replaceAll("/", "~1")).join("/"),
      detail: i.message,
      code: i.code,
    })),
  };
}
```

Mapping from Pydantic (FastAPI): override the `RequestValidationError` handler and map
`err["loc"]` (skip the leading `"body"`) to a pointer and `err["type"]` to `code`.

## Problem type catalog (starting set)

| Type slug | Status | When |
|-----------|--------|------|
| `about:blank` | any | generic HTTP error, nothing extra |
| `validation-error` | 400 | schema/syntax validation failed (`errors[]`) |
| `unauthenticated` | 401 | missing/invalid credentials |
| `forbidden` | 403 | lacks permission (include `required_scope` if safe) |
| `not-found` | 404 | resource missing or invisible |
| `conflict` | 409 | duplicate or invalid state transition (`conflicting_resource`) |
| `precondition-failed` | 412 | stale ETag |
| `idempotency-key-reused` | 422 | same key, different payload |
| `idempotency-key-in-use` | 409 | concurrent request with same key still processing |
| `business-rule-violation` | 422 | domain rule (specific subtypes like `insufficient-funds` preferred) |
| `rate-limited` / `quota-exceeded` | 429 | include `Retry-After` header; the IETF ratelimit draft defines a `quota-exceeded` type with `violated-policies` |
| `internal-error` | 500 | unexpected; only `request_id` |
| `service-unavailable` | 503 | maintenance/overload; `Retry-After` |

## OpenAPI definition

```yaml
components:
  schemas:
    Problem:
      type: object
      required: [type, title, status]
      properties:
        type:     { type: string, format: uri-reference, example: "https://api.example.com/problems/validation-error" }
        title:    { type: string }
        status:   { type: integer, minimum: 100, maximum: 599 }
        detail:   { type: string }
        instance: { type: string, format: uri-reference }
        errors:
          type: array
          items:
            type: object
            required: [detail]
            properties:
              pointer:   { type: string, description: "JSON Pointer (RFC 6901) into the request body" }
              parameter: { type: string }
              header:    { type: string }
              detail:    { type: string }
              code:      { type: string }
      additionalProperties: true
  responses:
    BadRequest:
      description: Validation error
      content:
        application/problem+json:
          schema: { $ref: "#/components/schemas/Problem" }
```

Reference `BadRequest`, `Unauthorized`, `NotFound`, `TooManyRequests`, `InternalError` from every
operation so generated clients know the error shape.

## Client handling guidance (document it)

1. Check status class: 4xx = fix the request (do not retry, except 408/409-in-flight/425/429);
   5xx = retry with backoff (only if the operation is idempotent or has an `Idempotency-Key`).
2. Switch on `type` for specific recovery (refresh token on `unauthenticated`, re-fetch on
   `precondition-failed`).
3. Show `detail` (or field `errors[].detail`) to developers/users; log `instance`/`request_id`.

## Anti-patterns

| Bad | Why | Fix |
|-----|-----|-----|
| `200 {"success": false, "error": "..."}` | breaks HTTP semantics, caches, monitoring, retries | proper status + problem |
| `{"error": "Something went wrong"}` with no type | clients cannot branch | catalogued `type` |
| Different error shapes per endpoint or framework layer | every client special-cases | one problem format, global handler |
| `"detail": "duplicate key value violates unique constraint users_email_key"` | leaks schema | `conflict` type with `"detail": "Email already registered"` |
| Returning only the first validation error | slow fix loop | all errors in `errors[]` |
| 500 for invalid input | alerts on client bugs, misleads retries | validate early, 400/422 |

Sources:
- https://www.rfc-editor.org/rfc/rfc9457
- https://www.iana.org/assignments/http-problem-types/http-problem-types.xhtml
- https://www.rfc-editor.org/rfc/rfc6901
- https://datatracker.ietf.org/doc/draft-ietf-httpapi-ratelimit-headers/
- https://spec.openapis.org/oas/v3.1.1.html
