# Modular monolith vs microservices

## Default: modular monolith

"Almost all the successful microservice stories have started with a monolith that got too big and was
broken up" (Fowler, MonolithFirst). Start with one deployable unit and strong internal boundaries; the
boundaries are what make a later split possible.

A modular monolith is:
- One repo, one deploy, one process type per role (web, worker), usually one database.
- Modules per bounded context (`catalog`, `orders`, `billing`), each with:
  - a public API (`orders/api.py` or `orders/index.ts`) - the only thing other modules import;
  - private internals (domain, adapters, ORM models);
  - ownership of its tables (other modules never query them directly).
- Boundaries enforced by tooling, not good intentions.

## Enforcing module boundaries

Python - `import-linter` contracts (in `pyproject.toml`):

```toml
[tool.importlinter]
root_package = "app"
include_external_packages = true   # needed to forbid third-party imports like fastapi

[[tool.importlinter.contracts]]
name = "Modules talk only through their public api"
type = "independence"
modules = ["app.catalog", "app.orders", "app.billing"]
ignore_imports = [
    "app.orders.** -> app.catalog.api",
    "app.billing.** -> app.orders.api",
]

[[tool.importlinter.contracts]]
name = "Domain is framework-free"
type = "forbidden"
source_modules = ["app.orders.domain", "app.billing.domain"]
forbidden_modules = ["fastapi", "sqlalchemy", "httpx"]
```

Run `uv run lint-imports` in CI.

TypeScript - `dependency-cruiser` rule or ESLint:

```js
// eslint.config.js (flat config)
export default [
  {
    files: ["src/modules/**"],
    rules: {
      "no-restricted-imports": ["error", {
        patterns: [{ group: ["@/modules/*/*", "!@/modules/*/index"], message: "Import modules via their index.ts" }],
      }],
    },
  },
];
```

Database: one schema (Postgres `CREATE SCHEMA orders`) or table prefix per module; no cross-module
foreign keys or joins in application code - reference by ID. Reports that need joins read from a
reporting view or a read model.

## When to extract a microservice

Extract a module only when at least one is true and measured:

| Driver | Evidence |
|---|---|
| Independent scaling | One module needs 10x the resources (GPU inference, video encoding) |
| Independent deployment cadence | Team blocked by others' release train weekly |
| Team ownership | Separate team (Conway's law) with its own on-call |
| Different runtime/tech | Python ML model behind a TS product; long-running jobs vs request/response |
| Fault isolation | A crash-prone or untrusted component must not take down the core |
| Compliance/security | PCI/PII scope reduction |

Not reasons: "it's cleaner", "microservices are modern", "the codebase is big" (fix modularity
instead), resume-driven development, a team of fewer than ~3 people per service.

## Costs you take on with each service

- Network calls fail, are slow, and reorder: timeouts, retries with backoff + jitter, idempotency keys,
  circuit breakers.
- No cross-service transactions: sagas/compensation, outbox pattern, eventual consistency in the UI.
- Distributed debugging: correlation IDs, OpenTelemetry tracing, centralized logs - required, not optional.
- Versioned contracts (OpenAPI/AsyncAPI/protobuf), backward-compatible changes, consumer-driven tests.
- Separate CI/CD, deploy, monitoring, alerting, secrets, on-call per service.
- Data duplication and synchronization between services.

Fowler's "Microservice Prerequisites": rapid provisioning, basic monitoring, rapid application
deployment. Without them, don't start.

## Distributed monolith (the worst of both)

Symptoms: services that must deploy together, shared database tables, synchronous call chains of 3+ hops
per request, a shared "common" library that every service must upgrade in lockstep, one service down =
everything down. Fix: merge back the services that change together, or cut the shared DB first.

## Extraction procedure (strangler fig)

1. The module already has a clean public API and owns its tables in the monolith (if not, do that first -
   it's the real work).
2. Replace in-process calls behind the API with an interface whose first implementation is still the
   in-process module.
3. Stand up the new service with its own DB; copy data (dual write via outbox, or backfill + CDC).
4. Switch the interface implementation to an HTTP/queue client behind a feature flag; compare results
   (shadow traffic) if risky.
5. Cut over, monitor, delete the in-process code and the old tables.

## Serverless / functions

Functions (Lambda, Cloud Run jobs, Vercel functions) are a deployment choice, not an architecture:
keep the same modular codebase and deploy entry points as functions. Avoid one-function-per-endpoint
repos with duplicated code.

## Monorepo is not monolith

Monorepo = code organization (one repo, many packages: uv workspaces, pnpm workspaces/Turborepo).
Monolith = deployment unit. A monorepo can hold several services, and a monolith can have shared libs
in the same repo. Prefer a monorepo for a small team with a few deployables.

## Decision checklist

- [ ] Can a well-modularized monolith solve the problem? (Usually yes.)
- [ ] Is the boundary stable - has the module's API changed little in the last months?
- [ ] Do we have CI/CD, tracing and on-call capacity for one more service?
- [ ] Is the data ownership clear (no shared tables after the split)?
- [ ] Is there an ADR recording the driver and the evidence?

Sources:
- https://martinfowler.com/bliki/MonolithFirst.html
- https://martinfowler.com/bliki/MicroservicePrerequisites.html
- https://martinfowler.com/articles/microservices.html
- https://martinfowler.com/bliki/StranglerFigApplication.html
- https://import-linter.readthedocs.io/en/stable/contract_types/
- https://github.com/sverweij/dependency-cruiser
- https://eslint.org/docs/latest/rules/no-restricted-imports
- https://microservices.io/patterns/data/transactional-outbox.html
