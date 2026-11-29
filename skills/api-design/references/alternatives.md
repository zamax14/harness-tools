# REST vs GraphQL vs gRPC vs tRPC (and real-time transports)

Default to REST + OpenAPI. Switch only when a concrete requirement below applies; mixing is
normal (REST public API, gRPC internally, webhooks for events).

## Comparison

| | REST + OpenAPI | GraphQL | gRPC (protobuf) | tRPC / oRPC / RSC server functions |
|---|---|---|---|---|
| Contract | OpenAPI doc | SDL schema | `.proto` files | TypeScript types (oRPC can emit OpenAPI) |
| Clients | any language, curl, browsers | any, needs a GraphQL client for best DX | generated stubs; browsers need gRPC-Web/Connect | TypeScript only, same repo |
| HTTP caching / CDN | native (GET, ETag, Cache-Control) | hard (POST; persisted queries + GET help) | none at HTTP level | limited |
| Over/under-fetching | fixed shapes (+ `fields`/`expand`) | client picks fields | fixed messages | fixed |
| Performance | good; JSON | resolver N+1 risk; needs DataLoader | best: binary, HTTP/2, streaming | good |
| Streaming | SSE, chunked | subscriptions (WebSocket/SSE) | native bi-di streaming | subscriptions/SSE |
| Versioning | URL/header versions | evolve schema, `@deprecated` fields, no versions | field numbers, backwards-compatible evolution | refactor freely (one deploy) |
| Error model | HTTP status + RFC 9457 | `errors[]` in 200 responses (or union result types) | status codes + `google.rpc.Status` details | thrown typed errors |
| Security surface | per-endpoint authz, rate limits simple | query depth/complexity limits, per-field authz, introspection control | mTLS, per-method authz | same as your server functions |
| Tooling maturity | highest | high | high (Buf, Connect) | medium |

## Pick GraphQL when

- Many heterogeneous clients (web, iOS, Android, partners) need different projections of a rich,
  interconnected domain, and round-trips hurt (mobile).
- A platform/BFF team can own the schema and invest in: DataLoader batching, query cost/depth
  limits, persisted (trusted) documents, field-level authorization, observability per resolver.

Avoid when: simple CRUD, file-heavy APIs, public APIs that need HTTP caching, or small teams.
Federation only for multiple teams contributing subgraphs.

GraphQL design rules if chosen: nullable by default except IDs; Relay-style cursor connections
for lists; mutations take a single `input` object and return a payload type with `userErrors`;
deprecate with `@deprecated(reason:)`, never remove without a usage check.

## Pick gRPC when

- Internal service-to-service calls with tight latency budgets or high throughput.
- Streaming (client, server, or bidirectional) is core.
- Polyglot services benefit from strict generated contracts.

Use Buf (`buf lint`, `buf breaking`) for proto hygiene; never reuse or change field numbers;
`reserved` removed fields. For browser clients use Connect (speaks gRPC, gRPC-Web and a
JSON-over-HTTP protocol) or put a REST gateway in front. Set deadlines on every call.

## Pick tRPC / oRPC / framework server functions when

- One team owns client and server in a TypeScript monorepo (Next.js, TanStack Start, Remix),
  and there are no third-party consumers.
- You want end-to-end types without codegen. Validate inputs with Zod at each procedure.

Graduate to REST/OpenAPI the moment an external or non-TS client appears (oRPC and
`trpc-to-openapi` can generate an OpenAPI document as a bridge). In Next.js App Router, Server
Actions cover UI mutations; tRPC adds value mainly for client-side queries with TanStack Query.

## Real-time choices

| Need | Use |
|------|-----|
| notify other servers about events | webhooks (signed, retried) |
| push updates/progress/LLM tokens to browsers, one-way | SSE (works over HTTP/2, auto-reconnect) |
| bidirectional low-latency (chat, multiplayer, collaborative editing) | WebSockets (or a managed service) |
| service-to-service streams | gRPC streaming, or a message broker (Kafka, NATS, SQS) for durable async |
| fan-out of domain events inside your system | message broker + outbox pattern, not webhooks |

## Decision procedure

1. External/partner/public consumers? -> REST + OpenAPI (+ webhooks).
2. Internal, latency-critical, polyglot, streaming? -> gRPC (Connect if browsers involved).
3. Same-team TS full-stack app only? -> server functions / tRPC; keep the domain layer
   framework-agnostic so a REST facade can be added.
4. Many clients needing flexible graph reads and a team to run it? -> GraphQL (often as a BFF in
   front of REST/gRPC services).

Sources:
- https://spec.graphql.org/
- https://graphql.org/learn/best-practices/
- https://relay.dev/graphql/connections.htm
- https://grpc.io/docs/what-is-grpc/core-concepts/
- https://connectrpc.com/docs/introduction
- https://buf.build/docs/breaking/
- https://trpc.io/docs
- https://orpc.unnoq.com/docs/getting-started
- https://html.spec.whatwg.org/multipage/server-sent-events.html
