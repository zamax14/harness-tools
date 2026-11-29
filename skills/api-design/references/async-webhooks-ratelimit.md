# Long-running operations, webhooks, rate limiting

## Long-running operations (202 + status resource)

Use when work takes longer than a normal request timeout budget (> ~2-5 s), depends on slow
third parties, or is batch-shaped (exports, imports, video processing, report generation).

```http
POST /v1/exports
Idempotency-Key: 2b6f...
{"format": "csv", "filter": {"status": "paid"}}

HTTP/1.1 202 Accepted
Location: /v1/operations/op_01JD4A
Retry-After: 5

{
  "id": "op_01JD4A",
  "object": "operation",
  "status": "running",
  "created_at": "2026-11-29T10:20:00Z",
  "progress": { "completed": 0, "total": 120000 }
}
```

Polling:

```http
GET /v1/operations/op_01JD4A
-> 200 {"status": "running", "progress": {"completed": 48000, "total": 120000}}   + Retry-After: 5
-> 200 {"status": "succeeded", "result": {"export_id": "exp_9", "download_url": "..."}}
-> 200 {"status": "failed", "error": { ...RFC 9457 problem... }}
```

Rules:
- Status enum: `queued` | `running` | `succeeded` | `failed` | `cancelled`. Terminal states never
  change.
- The operation resource returns **200** while running (the GET itself succeeded); do not
  return 202 on every poll. Optionally `303 See Other` to the created resource once done.
- Include `Retry-After` to pace polling; document a minimum interval.
- Support `POST /v1/operations/{id}:cancel` (or `DELETE`) if work can be cancelled.
- Make the creating POST idempotent (Idempotency-Key) so retries do not start duplicate jobs.
- Retain operation records for a documented period (e.g. 7 days); results with signed,
  expiring download URLs.
- Offer a completion webhook (`export.completed`) so servers do not need to poll.

## Webhooks

### Delivery format (Standard Webhooks)

Adopt the Standard Webhooks spec so receivers can use off-the-shelf verification libraries.

```http
POST https://customer.example.com/hooks
Content-Type: application/json
webhook-id: msg_01JD4B9X
webhook-timestamp: 1764411600
webhook-signature: v1,K5oZfzN95Z9UVu1EsfQmfVNQhnkZ2pj9o9NDN/H/pI4=

{
  "type": "order.paid",
  "timestamp": "2026-11-29T10:20:00Z",
  "data": { "id": "ord_01JD3Z8K6Y", "object": "order", "status": "paid" }
}
```

- Signature: `base64(HMAC_SHA256(secret, "${webhook-id}.${webhook-timestamp}.${raw_body}"))`,
  prefixed `v1,`. Multiple space-separated signatures allowed during secret rotation.
- Secrets: per-endpoint, random >= 32 bytes, shown once, rotatable (`whsec_...`).
- `webhook-id` is stable across retries of the same event: receivers dedupe on it.
- Event `type` names: `resource.past_tense_verb` (`order.paid`, `invoice.payment_failed`).

### Receiver rules (document for customers, follow when consuming)

```ts
import { createHmac, timingSafeEqual } from "node:crypto";

export function verifyWebhook(rawBody: string, headers: Headers, secretB64: string, toleranceSec = 300) {
  const id = headers.get("webhook-id");
  const ts = headers.get("webhook-timestamp");
  const sigHeader = headers.get("webhook-signature");
  if (!id || !ts || !sigHeader) return false;

  const age = Math.abs(Date.now() / 1000 - Number(ts));
  if (!Number.isFinite(age) || age > toleranceSec) return false;          // replay protection

  const key = Buffer.from(secretB64.replace(/^whsec_/, ""), "base64");
  const expected = createHmac("sha256", key).update(`${id}.${ts}.${rawBody}`).digest();

  return sigHeader.split(" ").some((part) => {
    const [version, sig] = part.split(",");
    if (version !== "v1" || !sig) return false;
    const given = Buffer.from(sig, "base64");
    return given.length === expected.length && timingSafeEqual(given, expected); // constant time
  });
}
```

- Verify against the **raw** body bytes before JSON parsing (re-serialized JSON breaks the HMAC).
- Respond `2xx` fast (< 5-10 s): enqueue, then process asynchronously.
- Dedupe by `webhook-id` (store processed ids); handle out-of-order delivery - re-fetch the
  resource (`GET /orders/{id}`) when ordering matters instead of trusting event order.
- Thin vs fat events: include the resource snapshot for convenience, but treat the API as the
  source of truth for state-changing decisions.

### Sender rules

- Retry non-2xx and timeouts with exponential backoff + jitter for ~24-72 hours (e.g. 5s, 5m,
  30m, 2h, 5h, 10h, ...). 410 from the receiver = disable the endpoint.
- Disable endpoints that fail consistently for days; notify the owner; offer manual replay of
  failed events and an events list API (`GET /v1/events?type=order.paid&after=...`).
- Never follow redirects; enforce HTTPS; block private IP ranges (SSRF) when customers register
  URLs.
- Timeouts per delivery (~10-15 s); payload size limit.
- Let customers subscribe per event type; send a `ping`/test event on setup.
- Document every event in OpenAPI 3.1+ `webhooks:` with schemas and examples.

## Rate limiting

### Headers

IETF `draft-ietf-httpapi-ratelimit-headers` (draft-11, May 2026, not yet an RFC) defines two
structured fields:

```http
RateLimit-Policy: "burst";q=100;w=60, "daily";q=10000;w=86400
RateLimit: "burst";r=42;t=18
```

- `RateLimit-Policy`: named policies, `q` = quota, `w` = window seconds, optional `qu` unit
  (`"requests"`, `"content-bytes"`, `"concurrent-requests"`), `pk` partition key.
- `RateLimit`: current state of a policy, `r` = remaining, `t` = seconds until reset.
- Widely deployed legacy equivalent (GitHub and others): `X-RateLimit-Limit`,
  `X-RateLimit-Remaining`, `X-RateLimit-Reset` (epoch seconds). Pick one family and document it;
  emitting both during a transition is fine.

On limit exceeded:

```http
HTTP/1.1 429 Too Many Requests
Retry-After: 18
RateLimit: "burst";r=0;t=18
Content-Type: application/problem+json

{"type": "https://api.example.com/problems/rate-limited", "title": "Too many requests",
 "status": 429, "detail": "Burst limit of 100 requests per 60s exceeded.", "violated-policies": ["burst"]}
```

`Retry-After` takes precedence for clients; it must not be earlier than the window reset.

### Policy design

- Limit per credential (API key/user/OAuth client), not per IP, for authenticated APIs; per IP
  only for anonymous endpoints (login, signup) - plus stricter limits there against credential
  stuffing.
- Token bucket (allows bursts, smooth refill) is the usual algorithm; sliding window counters in
  Redis for distributed enforcement. Fixed windows allow 2x bursts at boundaries.
- Separate limits for expensive endpoints (search, exports) and concurrency limits for long
  requests.
- Return 429 (client should slow down), 503 + `Retry-After` for global overload (server problem).
- Expose quotas in docs and dashboards; allow raising limits per customer.

## Real-time alternatives to polling

| Transport | Use |
|-----------|-----|
| Webhooks | server-to-server event notification |
| Server-Sent Events (`text/event-stream`) | one-way server -> browser stream (progress, notifications, LLM token streams); auto-reconnect with `Last-Event-ID` |
| WebSockets | bidirectional, low-latency (chat, collaborative editing) |
| Long polling | last resort where the above are blocked |

## Checklist

- [ ] Long work returns 202 + `Location` of an operation resource with terminal states.
- [ ] Creating POST idempotent; `Retry-After` paces polling.
- [ ] Webhooks signed (Standard Webhooks), timestamp-checked, deduped by id, retried with backoff.
- [ ] Webhook URLs validated against SSRF; HTTPS only.
- [ ] Rate-limit headers documented; 429 carries `Retry-After` and a problem body.

Sources:
- https://www.standardwebhooks.com/
- https://github.com/standard-webhooks/standard-webhooks/blob/main/spec/standard-webhooks.md
- https://datatracker.ietf.org/doc/draft-ietf-httpapi-ratelimit-headers/
- https://www.rfc-editor.org/rfc/rfc9110#name-202-accepted
- https://www.rfc-editor.org/rfc/rfc9110#name-retry-after
- https://google.aip.dev/151 (long-running operations)
- https://html.spec.whatwg.org/multipage/server-sent-events.html
- https://docs.stripe.com/webhooks
