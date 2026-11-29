# Resources, methods, status codes, headers

## Resource naming

| Rule | Good | Bad |
|------|------|-----|
| Plural nouns for collections | `/users`, `/users/usr_123` | `/user`, `/getUser` |
| Nest only for ownership, max 2 levels | `/orders/ord_1/items` | `/customers/c1/orders/o1/items/i1/notes` |
| Lowercase, hyphens in multi-word segments | `/payment-methods` | `/paymentMethods`, `/payment_methods` |
| No file extensions; content negotiation via `Accept` | `/reports/r1` + `Accept: text/csv` | `/reports/r1.csv` (acceptable for downloads only) |
| No trailing slash; pick one and redirect the other | `/users` | `/users/` |
| IDs opaque, prefixed, non-sequential | `ord_01JD3...` (ULID/UUIDv7 + prefix) | `/orders/42` (enumerable, leaks volume) |

Deep resources get top-level aliases when they are addressable on their own:
`GET /items/itm_9` instead of requiring `/orders/ord_1/items/itm_9`.

### Actions that are not CRUD

Prefer modeling state changes as resource updates or as creating a sub-resource:

```http
PATCH /orders/ord_1            {"status": "cancelled"}      # simple state field
POST  /orders/ord_1/refunds    {"amount": 500}              # creates a Refund resource
POST  /orders/ord_1:cancel                                  # custom method (Google AIP-136 style)
```

Use custom methods only when the operation is not naturally a resource. Pick one style
(`/cancellation` sub-resource or `:cancel`) for the whole API.

## Methods

| Method | Safe | Idempotent | Body | Typical success |
|--------|------|------------|------|-----------------|
| GET | yes | yes | no | 200 (304 with conditional) |
| HEAD | yes | yes | no | 200 headers only |
| POST | no | **no** (make it so with `Idempotency-Key`) | yes | 201 + `Location`, 200, or 202 |
| PUT | no | yes | full representation | 200/204; 201 if it created |
| PATCH | no | not inherently | partial | 200 with updated resource |
| DELETE | no | yes | usually no | 204 (or 202 if async); repeat -> 204 or 404, document which |
| OPTIONS | yes | yes | no | 204 (CORS preflight) |
| QUERY | yes | yes | yes | 200 - safe search with a body (IETF draft; OpenAPI 3.2 supports it); use `POST /search` until your stack supports it |

- Safe = no server-side state change visible to the client. Idempotent = repeating the same
  request has the same effect as once (responses may differ, e.g. 204 then 404).
- `PUT` replaces: omitted fields are cleared/defaulted. Use it for client-controlled IDs or
  full documents (settings). Otherwise prefer `PATCH`.
- `PATCH` with JSON Merge Patch (`Content-Type: application/merge-patch+json`): send only fields
  to change; `null` deletes a field. Cannot express "set to null" vs "delete" differently, nor
  edit array elements - use JSON Patch (`application/json-patch+json`) for that.
- Complex search with large filters: `POST /orders/search` returning 200 (document as safe).

## Status codes

### 2xx

| Code | Use |
|------|-----|
| 200 OK | successful GET/PUT/PATCH/POST returning a body |
| 201 Created | resource created; include `Location: /orders/ord_1` and the resource body |
| 202 Accepted | accepted for async processing; `Location` of the operation status resource |
| 204 No Content | success with no body (DELETE, some PUTs); never send a body |

### 3xx

| Code | Use |
|------|-----|
| 301/308 | permanent move (308 preserves method) |
| 302/307 | temporary (307 preserves method) |
| 303 See Other | after POST, point to the result (e.g. completed operation -> resource) |
| 304 Not Modified | conditional GET matched (`If-None-Match`) |

### 4xx (client must change something)

| Code | Use | Not for |
|------|-----|---------|
| 400 Bad Request | malformed syntax: invalid JSON, wrong types, missing required field, bad query param | business rule failures |
| 401 Unauthorized | missing/invalid/expired credentials; send `WWW-Authenticate` | lacking permission |
| 403 Forbidden | authenticated but not allowed | hiding existence (use 404) |
| 404 Not Found | resource does not exist **or** caller cannot know it exists | - |
| 405 Method Not Allowed | method unsupported on resource; send `Allow` header | - |
| 406 Not Acceptable | cannot satisfy `Accept` | - |
| 409 Conflict | state conflict: duplicate unique field, invalid state transition, idempotency key in-flight | validation errors |
| 410 Gone | removed permanently (sunset API version) | - |
| 412 Precondition Failed | `If-Match`/`If-Unmodified-Since` failed (stale ETag) | - |
| 413 Content Too Large | body too big | - |
| 415 Unsupported Media Type | wrong `Content-Type` | - |
| 422 Unprocessable Content | well-formed but semantically invalid (business validation, idempotency key reused with different payload) | malformed JSON |
| 428 Precondition Required | you require `If-Match` and it was missing | - |
| 429 Too Many Requests | rate limited; send `Retry-After` | - |

400 vs 422: pick a consistent rule. Recommended: 400 for schema/syntax failures (what a JSON
Schema validator catches), 422 for domain rules (insufficient balance, end date before start).

### 5xx (server problem; client may retry)

| Code | Use |
|------|-----|
| 500 | unexpected error; log with correlation id, return generic problem |
| 502 | bad response from upstream |
| 503 | overloaded/maintenance; `Retry-After` |
| 504 | upstream timeout |

Never return 5xx for client mistakes (validation errors throwing unhandled exceptions are a bug).

## Headers to standardize

| Header | Direction | Purpose |
|--------|-----------|---------|
| `Content-Type: application/json` / `application/problem+json` | both | media type; reject others with 415 |
| `Accept` | request | content negotiation |
| `Authorization: Bearer ...` | request | credentials (never in URL) |
| `Location` | response | new resource or operation status URL |
| `ETag`, `If-Match`, `If-None-Match` | both | concurrency + caching |
| `Cache-Control` | response | caching policy |
| `Idempotency-Key` | request | safe retries of POST/PATCH |
| `Retry-After` | response | 429/503/202 polling interval |
| `RateLimit-Policy`, `RateLimit` | response | quota info |
| `Link` | response | pagination (`rel="next"`), deprecation docs |
| `Deprecation`, `Sunset` | response | lifecycle (RFC 9745, RFC 8594) |
| `traceparent` | both | W3C trace context; echo a request id (`X-Request-Id` or `Request-Id`) in responses and problem `instance` |

Do not invent `X-` headers when a standard one exists.

## Representations

```json
{
  "id": "ord_01JD3Z8K6Y",
  "object": "order",
  "status": "paid",
  "amount": { "value": 4999, "currency": "EUR" },
  "customer_id": "cus_01JD3Z...",
  "created_at": "2026-11-29T10:15:00Z",
  "updated_at": "2026-11-29T10:16:12Z",
  "metadata": { "source": "web" }
}
```

- Top-level JSON object always (never a bare array - you cannot add fields later). Collections:
  `{ "data": [...], "next_cursor": "...", "has_more": true }`.
- Enums as lowercase strings; document that new values may be added and clients must handle
  unknowns.
- Booleans named as facts (`is_active`, `has_more`); avoid tri-state booleans.
- Omit vs `null`: pick a rule (recommended: always include declared fields, `null` when empty)
  and keep it.
- Expand related resources on request (`?expand=customer`) instead of always embedding.
- Large integers (> 2^53) as strings - JavaScript clients lose precision.

## Security basics (always)

- HTTPS only; HSTS. Reject plain HTTP rather than redirecting API calls.
- Authorize every request at the object level (BOLA/IDOR is OWASP API #1): check the caller owns
  `ord_1`, not just that they are logged in.
- Validate and bound every input (sizes, array lengths, string lengths, numeric ranges).
- Do not mass-assign: map allowed fields explicitly (clients must not set `role`, `owner_id`).
- CORS: explicit allowed origins for browser clients; never `*` with credentials.

Sources:
- https://www.rfc-editor.org/rfc/rfc9110 (HTTP Semantics)
- https://www.rfc-editor.org/rfc/rfc7396 (JSON Merge Patch)
- https://www.rfc-editor.org/rfc/rfc6902 (JSON Patch)
- https://www.rfc-editor.org/rfc/rfc3339
- https://datatracker.ietf.org/doc/draft-ietf-httpbis-safe-method-w-body/ (QUERY)
- https://google.aip.dev/136 (custom methods)
- https://owasp.org/API-Security/editions/2023/en/0x11-t10/
- https://www.rfc-editor.org/rfc/rfc9745 (Deprecation header)
