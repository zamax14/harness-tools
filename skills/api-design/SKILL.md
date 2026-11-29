---
description: HTTP API design - resources, methods, status codes, RFC 9457 errors, idempotency keys, cursor pagination, filtering, versioning, OpenAPI-first, rate-limit headers, ETags/caching, 202 long-running jobs, signed webhooks, and when to pick GraphQL/gRPC/tRPC. Use when designing, reviewing or documenting any HTTP/REST API or webhook.
---

# API design

Default: resource-oriented JSON over HTTPS, described by an OpenAPI 3.1/3.2 document that is
the source of truth. Framework-agnostic; implementation details live in the `typescript`/
Python skills.

## Core rules

- Model **resources** (nouns, plural collections): `/orders`, `/orders/{id}`,
  `/orders/{id}/items`. Never verbs in paths (`/getOrders`, `/createOrder`). For true actions
  that are not CRUD, use a sub-resource noun: `POST /orders/{id}/cancellation` or `POST /orders/{id}:cancel`
  - pick one style per API.
- Use methods by their semantics: GET (safe, cacheable), POST (create/act, not idempotent),
  PUT (full replace, idempotent), PATCH (partial update, JSON Merge Patch by default), DELETE
  (idempotent). Never change state on GET.
- Return precise status codes: 201 + `Location` on create, 204 on empty success, 400 malformed,
  401 unauthenticated, 403 forbidden, 404 not found (also for resources the caller may not see),
  409 state conflict, 412 precondition failed, 422 semantically invalid, 429 rate limited.
  Never 200 with `{ "error": ... }`.
- All errors use RFC 9457 `application/problem+json` with `type`, `title`, `status`, `detail`,
  `instance`, plus an `errors` array for field validation. Never leak stack traces or SQL.
- Accept an `Idempotency-Key` header on every non-idempotent POST that creates or charges
  something; store the key with the request fingerprint and replay the original response.
- Paginate every collection from day one. Default to **cursor** pagination with an opaque
  cursor, `limit` (default 20-50, max 100-200), and a `next` link. Never return unbounded lists.
- JSON field names: one casing everywhere (`snake_case` or `camelCase`; pick and lint it).
  Timestamps RFC 3339 UTC (`2026-11-29T10:15:00Z`). Money as integer minor units + ISO 4217
  currency. IDs as opaque strings (prefixed: `ord_...`), never auto-increment integers exposed.
- Evolve without breaking: add optional fields, never remove/rename/retype fields or tighten
  validation in place. Clients must ignore unknown fields. Breaking change = new major version.
- Support optimistic concurrency with `ETag` + `If-Match` on mutable resources; 412 on mismatch.
- Long work (> ~2-5 s): `202 Accepted` + `Location` of an operation resource the client polls,
  or a webhook on completion.
- Webhooks: sign every delivery (HMAC-SHA256 over id + timestamp + body, Standard Webhooks
  format), include an event id for dedupe, retry with exponential backoff, and document them in
  OpenAPI `webhooks`.
- Send rate-limit information (`RateLimit-Policy`/`RateLimit` per the IETF draft, or the common
  `X-RateLimit-*` trio) and `Retry-After` on 429/503.
- Authenticate with `Authorization: Bearer <token>` (OAuth 2.x / OIDC for user-delegated access,
  API keys for server-to-server). Never put secrets in query strings.

## Decision tables

| Choice | Default | Use the alternative when |
|--------|---------|--------------------------|
| Pagination | cursor (keyset) | offset/page only for small, admin, rarely-changing datasets needing "jump to page N" |
| PATCH format | JSON Merge Patch (RFC 7396) | JSON Patch (RFC 6902) for array element ops or test-and-set |
| Versioning | URL major version `/v1` | header/media-type versioning for hypermedia-heavy APIs; date-based (`API-Version: 2026-11-01`) for large public APIs with many small changes |
| Long operation | 202 + polling operation resource | webhook/SSE when clients are servers or need push |
| Error format | RFC 9457 problem details | - |
| Spec workflow | OpenAPI-first (design, review, generate) | code-first generation acceptable for internal APIs if the spec is still reviewed in PRs |

| API style | Pick when |
|-----------|-----------|
| REST + OpenAPI | public/partner APIs, many client languages, HTTP caching matters - default |
| GraphQL | many client types needing different shapes of a rich graph; you can invest in query cost limits, persisted queries, and DataLoader |
| gRPC | internal service-to-service, low latency, streaming, polyglot with codegen; not for browsers without a proxy (or use Connect) |
| tRPC / oRPC / server functions | TypeScript monorepo where one team owns client and server; not for third parties |
| Webhooks / SSE / WebSockets | server push: events to servers (webhooks), one-way to browsers (SSE), bidirectional (WebSockets) |

## References

- `${CLAUDE_SKILL_DIR}/references/resources-methods-status.md` - read when naming resources, choosing methods, or picking status codes and headers.
- `${CLAUDE_SKILL_DIR}/references/errors-rfc9457.md` - read when designing error responses or validation error payloads.
- `${CLAUDE_SKILL_DIR}/references/pagination-filtering.md` - read when designing list endpoints: cursor vs offset, filtering, sorting, sparse fields, search.
- `${CLAUDE_SKILL_DIR}/references/idempotency-concurrency-caching.md` - read for Idempotency-Key, ETag/If-Match, Cache-Control, conditional GETs.
- `${CLAUDE_SKILL_DIR}/references/versioning-openapi.md` - read when versioning, deprecating, or writing/linting the OpenAPI document.
- `${CLAUDE_SKILL_DIR}/references/async-webhooks-ratelimit.md` - read for 202 long-running operations, webhook signing/retries, and rate limiting.
- `${CLAUDE_SKILL_DIR}/references/alternatives.md` - read when deciding between REST, GraphQL, gRPC, tRPC, or real-time transports.
- `${CLAUDE_SKILL_DIR}/references/checklist.md` - read before approving a new endpoint or API review.

## Related skills

- `typescript` - Zod validation of request/response bodies, Result-style error mapping.
- `react` - Next.js route handlers and Server Actions consuming/implementing these APIs.
- `software-architecture` - service boundaries and integration patterns.
- `testing` - contract and integration tests for APIs.
