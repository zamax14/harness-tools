# Idempotency keys, optimistic concurrency, HTTP caching

## Why idempotency keys

Networks fail after the server commits but before the client sees the response. Without a key,
a retried `POST /payments` charges twice. GET/PUT/DELETE are idempotent by definition; POST
and PATCH are not.

The IETF `Idempotency-Key` header draft (draft-ietf-httpapi-idempotency-key-header, -07 as of
Oct 2025, not yet an RFC) codifies the pattern popularized by Stripe.

## Protocol

```http
POST /v1/payments
Idempotency-Key: 8e03978e-40d5-43e8-bc93-6894a57f9324
Content-Type: application/json

{"amount": 4999, "currency": "EUR", "customer_id": "cus_1"}
```

Server behavior:

| Case | Response |
|------|----------|
| New key | process; store `(key, caller, fingerprint, status, response)`; return result |
| Same key, same fingerprint, completed | replay stored status + body (add `Idempotent-Replayed: true` header optionally) |
| Same key, still processing | `409 Conflict` (`idempotency-key-in-use`); client retries later |
| Same key, different payload | `422 Unprocessable Content` (`idempotency-key-reused`) |
| Key missing on an endpoint that requires it | `400 Bad Request` |

Rules:
- Keys are client-generated (UUIDv4/v7), scoped per caller (account/API key) - never global.
- Fingerprint = hash of method + path + canonicalized body (and relevant headers).
- Store keys for at least 24 hours (Stripe keeps them 24h); document the window.
- Store the response only after the transaction commits; write the key record **in the same
  database transaction** as the side effect, or use a state machine (`started` -> `completed`)
  with a lock on the key.
- Cache 4xx validation failures? Recommended: do not store responses for 400s that never
  reached business logic (client can fix and retry with the same key); do store final business
  outcomes (201, 422 declined).
- 5xx: release the key (or store as retriable) so the client can retry.

### Implementation sketch (Postgres)

```sql
CREATE TABLE idempotency_keys (
  account_id   text        NOT NULL,
  key          text        NOT NULL,
  fingerprint  text        NOT NULL,
  status       text        NOT NULL CHECK (status IN ('started','completed')),
  response_code int,
  response_body jsonb,
  created_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (account_id, key)
);
```

```ts
async function withIdempotency(accountId: string, key: string, fp: string, run: (tx: Tx) => Promise<Res>) {
  return db.transaction(async (tx) => {
    const inserted = await tx.query(
      `INSERT INTO idempotency_keys (account_id, key, fingerprint, status)
       VALUES ($1,$2,$3,'started') ON CONFLICT DO NOTHING RETURNING key`, [accountId, key, fp]);

    if (inserted.rowCount === 0) {
      const row = await tx.one(`SELECT * FROM idempotency_keys WHERE account_id=$1 AND key=$2 FOR UPDATE`, [accountId, key]);
      if (row.fingerprint !== fp) return problem(422, "idempotency-key-reused");
      if (row.status === "started") return problem(409, "idempotency-key-in-use");
      return { status: row.response_code, body: row.response_body, replayed: true };
    }

    const res = await run(tx); // side effects in the same transaction
    await tx.query(`UPDATE idempotency_keys SET status='completed', response_code=$3, response_body=$4
                    WHERE account_id=$1 AND key=$2`, [accountId, key, res.status, res.body]);
    return res;
  });
}
```

Side effects outside the DB (calling a payment provider) need the provider's own idempotency
key - pass yours through (derived deterministically) so the whole chain is idempotent.

### Natural idempotency alternatives

- Client-chosen IDs with PUT: `PUT /v1/orders/ord_client_123` creates once, then replaces.
- Unique constraints on business keys (`external_reference`) returning 409 or the existing
  resource.

## Optimistic concurrency: ETag + If-Match

Prevents lost updates when two clients edit the same resource.

```http
GET /v1/documents/doc_1
-> 200
   ETag: "v42"
   {"title": "Plan", ...}

PATCH /v1/documents/doc_1
If-Match: "v42"
{"title": "Plan B"}
-> 200 ETag: "v43"           # matched
-> 412 Precondition Failed   # someone else updated; client re-fetches and merges
```

- ETag = version column or hash of the representation. Strong ETags (`"v42"`) for byte-exact
  representations; weak (`W/"v42"`) only for caching semantic equivalence - `If-Match` uses
  strong comparison.
- Implement atomically: `UPDATE documents SET ..., version = version + 1 WHERE id = $1 AND version = $2`;
  0 rows updated -> 412.
- Require `If-Match` on endpoints where lost updates are costly: return `428 Precondition
  Required` when missing.
- `If-None-Match: *` on PUT = "create only if it does not exist" (412 if it does).

## HTTP caching

### Cache-Control defaults

| Response | Header |
|----------|--------|
| Per-user/authenticated data | `Cache-Control: private, no-cache` (store but revalidate) or `no-store` for sensitive data |
| Sensitive (tokens, PII, payment) | `Cache-Control: no-store` |
| Public, changes rarely (catalog, config) | `Cache-Control: public, max-age=300, stale-while-revalidate=60` |
| Immutable, versioned (`/v1/assets/abc123`) | `Cache-Control: public, max-age=31536000, immutable` |
| Error responses | usually `no-store` (avoid caching transient 5xx) |

- Set `Vary` for every request header that changes the response (`Accept`, `Accept-Language`,
  `Authorization` if a shared cache could see it). Prefer `private` over `Vary: Authorization`.
- CDNs: `CDN-Cache-Control` / `Surrogate-Control` to set edge TTL separately from browsers.

### Conditional GET

```http
GET /v1/products/prd_1
If-None-Match: "a1b2c3"
-> 304 Not Modified   (no body, same ETag)
```

Saves bandwidth and serialization even when the DB read still happens. For cheap 304s, compute
the ETag from `updated_at`/version without loading the full resource.

`Last-Modified` + `If-Modified-Since` is a coarser (1-second resolution) alternative; prefer
ETags.

## Retries: client guidance to publish

- Retry only on network errors, 408, 425, 429, 500, 502, 503, 504.
- Retry POST/PATCH only with an `Idempotency-Key` (reuse the same key for all retries of one
  logical operation).
- Exponential backoff with full jitter (e.g. base 0.5s, cap 30s, max 5 attempts); honor
  `Retry-After`.

## Checklist

- [ ] Every money-moving or resource-creating POST accepts `Idempotency-Key`; behavior table documented.
- [ ] Keys scoped per caller, fingerprinted, retained >= 24h, written transactionally.
- [ ] Mutable resources return `ETag`; updates honor `If-Match` with 412.
- [ ] Every response has an explicit `Cache-Control`; sensitive ones `no-store`.
- [ ] `Vary` set for negotiated responses.
- [ ] Client retry policy documented.

Sources:
- https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/
- https://docs.stripe.com/api/idempotent_requests
- https://www.rfc-editor.org/rfc/rfc9110#name-conditional-requests
- https://www.rfc-editor.org/rfc/rfc9111 (HTTP Caching)
- https://www.rfc-editor.org/rfc/rfc6585 (428, 429)
- https://www.rfc-editor.org/rfc/rfc5861 (stale-while-revalidate)
- https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/
