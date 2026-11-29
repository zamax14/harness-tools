# Versioning, evolution, and OpenAPI-first

## What is a breaking change

| Breaking (needs new major version) | Non-breaking (ship anytime) |
|---|---|
| removing/renaming a field, endpoint, enum value, or query param | adding an optional request field or query param |
| changing a field's type, format, or meaning (units!) | adding a response field |
| making an optional request field required | adding an endpoint or a method |
| tightening validation (shorter max length, new required header) | loosening validation |
| changing default values or default sort | adding an enum value **only if** documented that clients must tolerate unknown values |
| changing error `type`s or status codes for existing cases | adding new problem types for new cases |
| changing auth requirements or pagination style | adding optional headers |

Publish the client contract: ignore unknown fields, tolerate unknown enum values, follow
redirects, do not rely on field order.

## Strategies

| Strategy | Example | Pros | Cons |
|----------|---------|------|------|
| URL major version (default) | `/v1/orders` | obvious, cache/route/log friendly, easy to run v1+v2 side by side | coarse; tempts "v2 of everything" |
| Date-based header | `API-Version: 2026-11-01` (Stripe-style, pinned per account) | small frequent changes, each client upgrades on its schedule | needs a version-transformation layer in the server |
| Media type | `Accept: application/vnd.acme.v2+json` | per-resource versions, HTTP-pure | invisible in URLs, harder tooling/caching |
| Query param | `?version=2` | easy | pollutes caching and URLs; avoid |

Rules:
- Version the **major** only (`v1`, `v2`); never `v1.2` in URLs. Non-breaking changes ship
  within the major.
- A new major is a product decision: plan migration guides, overlap period, and SDK releases.
- Internal APIs with known consumers: often no version prefix, just non-breaking evolution plus
  coordinated changes - but keep the discipline of the table above.

## Deprecation and sunset

```http
Deprecation: @1767225600                       # RFC 9745: structured date (Unix seconds), when deprecated
Sunset: Wed, 30 Jun 2027 23:59:59 GMT          # RFC 8594: when it stops working
Link: <https://api.example.com/docs/migrate-v2>; rel="deprecation"; type="text/html"
```

- Mark deprecated operations/fields `deprecated: true` in OpenAPI.
- Announce at least 6-12 months ahead for public APIs; monitor usage of deprecated endpoints
  per client and contact the remaining callers before sunset.
- After sunset: `410 Gone` with a problem body linking the migration guide.

## OpenAPI-first workflow

1. **Design** the operation in the OpenAPI document (paths, schemas, examples, errors) in a PR.
2. **Review** the spec diff like code; lint it in CI.
3. **Mock** (Prism, or the framework) so clients start in parallel.
4. **Generate** server stubs/types and client SDKs from the spec; implement handlers.
5. **Verify** the implementation against the spec in tests (contract tests / response
   validation) and detect breaking changes in CI.

Code-first (FastAPI, Hono + zod-openapi, NestJS) is acceptable when the generated spec is
committed and reviewed in PRs - the contract is still explicit.

### Versions of the spec

- OpenAPI **3.1** (2021, 3.1.1 in 2024): full JSON Schema 2020-12 alignment
  (`type: [string, "null"]` instead of `nullable`, `examples` arrays, `$ref` siblings),
  top-level `webhooks`. Broadest tool support - safe default.
- OpenAPI **3.2** (Sept 2025): `query` HTTP method, `additionalOperations` for other methods,
  `querystring` parameter location, streaming/sequential media types (`itemSchema` for SSE,
  JSON Lines), hierarchical tags, OAuth 2.0 device flow. Use it when your toolchain supports it
  (Swagger tooling since April 2026; check generators/linters you use).
- Do not start new specs in 3.0 or Swagger 2.0.

### Skeleton

```yaml
openapi: 3.1.1
info:
  title: Orders API
  version: 1.4.0            # document version (semver), not the URL major
servers:
  - url: https://api.example.com/v1
security:
  - bearerAuth: []
paths:
  /orders:
    get:
      operationId: listOrders
      tags: [orders]
      parameters:
        - $ref: "#/components/parameters/Limit"
        - $ref: "#/components/parameters/Cursor"
        - name: status
          in: query
          schema: { type: string, enum: [pending, paid, refunded] }
      responses:
        "200":
          description: A page of orders
          content:
            application/json:
              schema: { $ref: "#/components/schemas/OrderPage" }
        "400": { $ref: "#/components/responses/BadRequest" }
        "401": { $ref: "#/components/responses/Unauthorized" }
        "429": { $ref: "#/components/responses/TooManyRequests" }
    post:
      operationId: createOrder
      tags: [orders]
      parameters:
        - name: Idempotency-Key
          in: header
          required: true
          schema: { type: string, maxLength: 255 }
      requestBody:
        required: true
        content:
          application/json:
            schema: { $ref: "#/components/schemas/CreateOrder" }
            examples:
              basic: { value: { customer_id: cus_1, items: [{ sku: "SKU-1", quantity: 2 }] } }
      responses:
        "201":
          description: Created
          headers:
            Location: { schema: { type: string } }
          content:
            application/json:
              schema: { $ref: "#/components/schemas/Order" }
        "400": { $ref: "#/components/responses/BadRequest" }
        "409": { $ref: "#/components/responses/Conflict" }
        "422": { $ref: "#/components/responses/Unprocessable" }
components:
  securitySchemes:
    bearerAuth: { type: http, scheme: bearer, bearerFormat: JWT }
  parameters:
    Limit:  { name: limit, in: query, schema: { type: integer, minimum: 1, maximum: 100, default: 20 } }
    Cursor: { name: cursor, in: query, schema: { type: string } }
  schemas:
    Order:
      type: object
      required: [id, status, amount, created_at]
      properties:
        id:         { type: string, pattern: "^ord_", readOnly: true }
        status:     { type: string, enum: [pending, paid, refunded] }
        amount:     { $ref: "#/components/schemas/Money" }
        created_at: { type: string, format: date-time, readOnly: true }
    Money:
      type: object
      required: [value, currency]
      properties:
        value:    { type: integer, description: "Minor units (cents)" }
        currency: { type: string, pattern: "^[A-Z]{3}$" }
```

### Spec quality rules

- Every operation: `operationId` (camelCase, unique - SDK method names), `tags`, summary,
  all response codes it can return, examples for request and response.
- Reuse via `components` (`schemas`, `parameters`, `responses`); no inline duplicate schemas.
- `required` lists and `additionalProperties: false` on request bodies (reject unknown fields).
- Describe units, formats, and constraints (`format`, `minimum`, `maxLength`, `pattern`).
- Document webhooks under top-level `webhooks` (3.1+).

## Tooling

| Purpose | Tools |
|---------|-------|
| Lint style rules | Spectral (`spectral lint`), Redocly CLI (`redocly lint`), Vacuum |
| Breaking-change detection in CI | oasdiff (`oasdiff breaking base.yaml head.yaml --fail-on ERR`) |
| Mock server | Prism (`prism mock openapi.yaml`) |
| Docs | Redoc, Scalar, Swagger UI |
| TS client/types | openapi-typescript + openapi-fetch, Orval, Hey API (`@hey-api/openapi-ts`) |
| Python | FastAPI (code-first), datamodel-code-generator (models from spec) |
| Contract testing | Schemathesis (property-based fuzzing from the spec), response validation middleware |

## Checklist

- [ ] Change classified breaking/non-breaking with the table above; oasdiff passes in CI.
- [ ] Spec updated in the same PR as the implementation (or before).
- [ ] Every operation has operationId, tags, errors, examples.
- [ ] Deprecations carry `deprecated: true`, `Deprecation`/`Sunset` headers, migration docs.
- [ ] Generated clients/types regenerated and committed (or built in CI).

Sources:
- https://spec.openapis.org/oas/v3.1.1.html
- https://spec.openapis.org/oas/v3.2.0.html
- https://learn.openapis.org/upgrading/v3.1-to-v3.2.html
- https://www.rfc-editor.org/rfc/rfc9745 (Deprecation)
- https://www.rfc-editor.org/rfc/rfc8594 (Sunset)
- https://stripe.com/blog/api-versioning
- https://github.com/oasdiff/oasdiff
- https://docs.stoplight.io/docs/spectral/
- https://schemathesis.readthedocs.io/
