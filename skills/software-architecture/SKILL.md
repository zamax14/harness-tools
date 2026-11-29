---
description: Service/app architecture - layered, hexagonal, clean, dependency rule, modular monolith vs microservices, DDD-lite, events, Python/TS project layouts, ADRs, boundaries, avoiding over-architecture. Use when starting a project, structuring folders/modules, splitting services, adding a queue/events, or recording a design decision.
---

# Software architecture

Architecture is the set of decisions that are expensive to change. Make few of them, make them late
enough to know the domain, and write them down.

## Core rules

- Start as a modular monolith: one deployable, one database, modules with explicit public APIs. Never
  start with microservices - you pay distributed-systems costs before you know where the boundaries are.
- Organize code by feature/bounded context first (`billing/`, `catalog/`), by layer second inside each.
  Never a top-level `models/ services/ controllers/` split for a whole app beyond a few files.
- Dependencies point inward: domain imports nothing from frameworks, DB or HTTP; adapters import the
  domain. Enforce with `import-linter` (Python) or `dependency-cruiser`/ESLint `no-restricted-imports` (TS).
- Add a port (Protocol/interface) only where you need to swap or fake something: DB, external APIs,
  clock, message bus. Do not wrap the ORM in a generic repository "just because".
- One module owns each table/entity. Other modules go through its public functions, never its tables
  - shared tables are the hardest coupling to undo.
- Keep transactions inside one module/aggregate. Cross-module consistency = domain events + eventual
  consistency, with an outbox when the event must not be lost.
- Use value objects for domain primitives (Money, Email, DateRange) and keep entities' invariants in
  their methods, not in services that poke fields.
- Validate and translate at the edges: pydantic/Zod schemas at HTTP/queue boundaries, mapped to domain
  types; never leak ORM rows or API DTOs into the domain core.
- Record every decision that would surprise a newcomer or is costly to reverse as an ADR in
  `docs/decisions/NNNN-title.md`. Superseded ADRs stay, marked superseded.
- Match the architecture to the size: a 300-line CRUD app needs routes + models + tests, not ports,
  use cases, and four layers. Add structure when a real pain (testing, change spread, team conflict) appears.

## Decision tables

| Context | Default structure |
|---|---|
| Script / notebook / < 1k LOC tool | Single package, functional core + `main()` |
| CRUD API, little business logic | Layered by feature: routes -> service functions -> ORM models |
| Real business rules, external integrations | Hexagonal per module: domain + ports + adapters |
| Several teams, one product | Modular monolith with enforced module boundaries |
| Proven need: independent scaling/deploy, separate team ownership, different tech/runtime | Extract that module to a service |

| Communication between modules | Use when |
|---|---|
| Direct function call (in-process) | Default inside a monolith; caller needs the answer now |
| Domain event, in-process dispatcher | Side effects that the caller doesn't need (send email, update stats) |
| Outbox + queue (Postgres table -> worker / broker) | Effect must survive crashes, or crosses a process boundary |
| Synchronous HTTP/gRPC between services | Query needing fresh data; keep chains <= 2 hops |
| Async messages between services | Commands/events that tolerate delay; decouple availability |

| Style | Pick it for |
|---|---|
| Layered (presentation/application/domain/infra) | Simple apps; the baseline vocabulary |
| Hexagonal (ports & adapters) | Testable core with swappable I/O; most backend services with logic |
| Clean architecture | Same as hexagonal with explicit use-case layer; only for large domains - otherwise too many layers |
| Event-driven | Many independent reactions to facts; integration between services |
| CQRS / event sourcing | Audit-heavy or read/write asymmetry proven by load; never as a default |

## References

- `${CLAUDE_SKILL_DIR}/references/styles.md` - read when choosing between layered, hexagonal and clean architecture, or applying the dependency rule; includes Python/TS code for ports and adapters.
- `${CLAUDE_SKILL_DIR}/references/monolith-vs-microservices.md` - read before splitting a service or designing a modular monolith; criteria, extraction steps, distributed pitfalls.
- `${CLAUDE_SKILL_DIR}/references/ddd-lite.md` - read when modeling a domain: entities, value objects, aggregates, repositories, bounded contexts, ubiquitous language.
- `${CLAUDE_SKILL_DIR}/references/project-layouts.md` - read when creating or restructuring a Python (FastAPI/uv) or TS (Next/Vite/Node) project's folders and enforcing boundaries.
- `${CLAUDE_SKILL_DIR}/references/event-driven.md` - read when adding events, queues, background jobs, webhooks; outbox, idempotency, delivery semantics.
- `${CLAUDE_SKILL_DIR}/references/boundaries.md` - read when deciding where to draw module/service boundaries or reviewing a design for over-architecture.
- `${CLAUDE_SKILL_DIR}/references/adr.md` - read when writing or reviewing an Architecture Decision Record; process and examples.
- `${CLAUDE_SKILL_DIR}/examples/adr-template.md` - copy for a new ADR.

## Related skills

- `design-principles` - SOLID, coupling/cohesion, functional core at code level.
- `unix-philosophy` - CLI design and 12-factor service configuration.
