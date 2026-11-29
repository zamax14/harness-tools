# API review checklist

Use before approving a new API, a new endpoint, or a spec PR. Every "no" needs a written reason.

## Contract and documentation

- [ ] Operation exists in the OpenAPI document (3.1+) with `operationId`, `tags`, summary,
      request/response schemas, examples, and every error response it can return.
- [ ] Spec lint passes (Spectral/Redocly); breaking-change check (oasdiff) passes or the change
      ships in a new major version.
- [ ] Field names follow the API's single casing convention; enums lowercase strings.
- [ ] Units documented (minor currency units, seconds vs ms, bytes).

## Resources and methods

- [ ] Paths are plural nouns, lowercase-hyphenated, nesting <= 2 levels; no verbs (custom
      actions follow the API's chosen style).
- [ ] Methods match semantics: GET safe; PUT full replace; PATCH partial (merge patch);
      DELETE idempotent; POST for create/actions.
- [ ] Create returns 201 + `Location` + body; empty success 204.
- [ ] IDs opaque, prefixed strings; large integers serialized as strings.
- [ ] Response is a JSON object (collections wrapped in `data`).

## Errors

- [ ] All errors are `application/problem+json` (RFC 9457) with a catalogued `type`.
- [ ] Validation returns all field errors in `errors[]` with JSON Pointers.
- [ ] 400 vs 422 vs 409 used consistently; 404 for resources the caller may not see.
- [ ] No stack traces, SQL, or internal hostnames in responses; `request_id`/`instance` present.

## Lists

- [ ] Paginated (cursor by default), default and max `limit` enforced, `has_more` + `next_cursor`.
- [ ] Sort key is unique (tie-breaker id) and indexed.
- [ ] Filters and sorts whitelisted; unknown params rejected with 400.
- [ ] No unbounded counts or expansions.

## Safety and correctness

- [ ] Non-idempotent creates/charges accept `Idempotency-Key` (scoped per caller,
      fingerprinted, stored >= 24h, 409 in-flight, 422 on payload mismatch).
- [ ] Mutable resources expose `ETag`; updates honor `If-Match` -> 412.
- [ ] Long operations return 202 + operation resource; creation is idempotent.
- [ ] Explicit `Cache-Control` on every response; `no-store` for sensitive data.

## Security

- [ ] HTTPS only; credentials in `Authorization` header, never in URLs.
- [ ] Object-level authorization on every resource access (no IDOR/BOLA).
- [ ] Function-level authorization for admin operations.
- [ ] Inputs bounded: body size, string lengths, array lengths, numeric ranges.
- [ ] No mass assignment: writable fields whitelisted (`readOnly` in schema for server-set fields).
- [ ] Rate limits per credential, stricter on auth endpoints; 429 with `Retry-After`.
- [ ] CORS origins explicit; no wildcard with credentials.
- [ ] Webhook targets validated against SSRF; deliveries signed.

## Evolution and operations

- [ ] Change is additive, or a new major version with migration guide.
- [ ] Deprecated items marked in spec and with `Deprecation`/`Sunset` headers.
- [ ] Request id / `traceparent` propagated and logged; metrics per operation (rate, errors,
      latency).
- [ ] SDKs/clients regenerated; contract tests (Schemathesis or response validation) run in CI.

Sources:
- https://www.rfc-editor.org/rfc/rfc9110
- https://www.rfc-editor.org/rfc/rfc9457
- https://owasp.org/API-Security/editions/2023/en/0x11-t10/
- https://spec.openapis.org/oas/v3.1.1.html
- https://google.aip.dev/general
