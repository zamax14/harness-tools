# Pagination, filtering, sorting, field selection

## Cursor vs offset

| | Cursor (keyset) | Offset / page |
|---|---|---|
| Request | `?limit=50&cursor=eyJ...` | `?limit=50&offset=100` or `?page=3&per_page=50` |
| DB query | `WHERE (created_at, id) < ($1, $2) ORDER BY created_at DESC, id DESC LIMIT 51` | `ORDER BY ... LIMIT 50 OFFSET 100` |
| Cost at depth | constant (index seek) | grows linearly; deep pages scan and discard rows |
| Concurrent inserts/deletes | stable: no duplicates/skips | items shift: duplicates and skipped rows |
| Jump to page N / total pages | no | yes |
| Use for | feeds, public APIs, large or changing tables, sync/export | small admin tables, search UIs needing page numbers |

Default: cursor. Offering offset later is easy; migrating clients off offset is not.

## Cursor design

- Opaque to clients: base64url of the sort key values (`{"c":"2026-11-29T10:15:00Z","id":"ord_1"}`),
  optionally signed/encrypted so clients cannot craft or depend on it. Document it as opaque.
- Sort must be on a **unique, stable** key tuple: `(created_at, id)`, never `created_at` alone
  (ties cause skips/duplicates). Back it with a composite index matching the order.
- Fetch `limit + 1` rows to compute `has_more` without a count query.
- Bind the cursor to the query: encode filters/sort in it or reject a cursor used with different
  filters (400).
- Cursors may expire; return 400 `invalid-cursor` and let clients restart.

```sql
-- page after cursor (created_at, id) = ($1, $2), newest first
SELECT * FROM orders
WHERE account_id = $3
  AND (created_at, id) < ($1, $2)          -- row-value comparison (Postgres, MySQL 8, SQLite)
ORDER BY created_at DESC, id DESC
LIMIT 51;
```

## Response shape

```json
{
  "data": [ { "id": "ord_3" }, { "id": "ord_2" } ],
  "has_more": true,
  "next_cursor": "eyJjIjoiMjAyNi0xMS0yOVQxMDoxNTowMFoiLCJpZCI6Im9yZF8yIn0",
  "links": { "next": "/v1/orders?limit=2&cursor=eyJjIjoi..." }
}
```

Optionally also an RFC 8288 `Link` header: `Link: </v1/orders?cursor=...>; rel="next"`.

Rules:
- `limit`: default 20-50, hard max (100-200); clamp or 400 above max - document which.
- Always return the envelope, even for empty pages (`"data": [], "has_more": false`).
- `prev_cursor` only if clients need backwards paging (reverse the comparison and order, then
  reverse results).
- Totals: avoid `total_count` on large tables (`COUNT(*)` is expensive and stale). If needed,
  make it opt-in (`?include=total_count`) or approximate (`"total_estimate"`).

## Offset pagination (when chosen)

```json
{ "data": [...], "page": 3, "per_page": 50, "total": 1234, "total_pages": 25 }
```

Cap `offset` (e.g. 10 000) to protect the DB; beyond that require filters.

## Filtering

Simple, explicit query parameters per field:

```http
GET /v1/orders?status=paid&customer_id=cus_1&created_after=2026-11-01T00:00:00Z&created_before=2026-12-01T00:00:00Z
GET /v1/orders?status=paid,refunded           # OR within a field (comma list)
```

| Need | Convention |
|------|------------|
| equality | `?status=paid` |
| set membership | `?status=paid,refunded` (or repeated `?status=paid&status=refunded` - pick one) |
| ranges | `created_after` / `created_before`, `amount_gte` / `amount_lte` (or `amount[gte]=` bracket style) |
| null checks | `?has_coupon=true` |
| full-text | `?q=blue+shoes` |
| complex boolean logic | `POST /v1/orders/search` with a JSON filter body (or the QUERY method when supported) |

Rules:
- Whitelist filterable fields; return 400 for unknown filter params (silently ignoring them
  makes typos return unfiltered data).
- Every allowed filter is backed by an index or a bounded scan; document which combinations are
  supported.
- Timestamps in RFC 3339; ranges half-open (`>= after`, `< before`) to avoid double counting.
- Never accept raw SQL/ORM expressions from clients.

## Sorting

```http
GET /v1/orders?sort=-created_at            # descending
GET /v1/orders?sort=amount,-created_at     # multiple keys
```

- Whitelist sortable fields; always append the unique id as a final tie-breaker internally.
- With cursor pagination each supported sort needs its own index and cursor encoding; keep the
  sort options few.

## Field selection and expansion

```http
GET /v1/orders/ord_1?fields=id,status,amount        # sparse fieldset
GET /v1/orders/ord_1?expand=customer,items          # embed related resources
```

- Expansion depth limit (1-2) and a whitelist, to avoid N+1 fan-out and huge payloads.
- Field selection is an optimization; do not make it required to get usable responses.

## Search endpoints

- Use a dedicated `GET /v1/search?q=` or `POST /v1/orders/search` backed by a search engine;
  results paginated with an engine cursor (`search_after`), not offset beyond a few pages.
- Return relevance order by default; `sort` optional.

## Bulk operations

- `POST /v1/orders/batch` with `{ "operations": [...] }` returning per-item results
  (`207 Multi-Status` is WebDAV-specific; prefer 200 with per-item `status` and `error`).
- Cap batch size; make each item idempotent (per-item keys) or the whole batch via
  `Idempotency-Key`.
- For large imports/exports use async jobs (see `async-webhooks-ratelimit.md`).

## Checklist

- [ ] Every collection paginated, default limit, enforced max.
- [ ] Cursor over unique sort tuple with a matching index; opaque.
- [ ] Unknown filter/sort params -> 400.
- [ ] Ranges half-open, timestamps RFC 3339.
- [ ] No unbounded `total_count` on large tables.
- [ ] Expansion whitelisted and depth-limited.

Sources:
- https://www.rfc-editor.org/rfc/rfc8288 (Web Linking)
- https://google.aip.dev/158 (pagination)
- https://google.aip.dev/160 (filtering)
- https://use-the-index-luke.com/no-offset
- https://docs.stripe.com/api/pagination
- https://www.postgresql.org/docs/current/functions-comparisons.html#ROW-WISE-COMPARISON
