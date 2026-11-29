# Choosing boundaries and avoiding over-architecture

## What makes a good boundary

A boundary (module, package, service) is good when most changes land on one side of it. Evaluate a
candidate boundary with these questions:

| Question | Good sign | Bad sign |
|---|---|---|
| Does it match a business capability / bounded context? | "Billing", "Catalog", "Notifications" | "Helpers", "Managers", "Core" |
| Do its parts change together? | Feature work stays inside | Every ticket crosses it |
| Is the interface small and stable? | A handful of functions/events | Dozens of fine-grained calls, chatty |
| Who owns it? | One team/person | Everybody edits it |
| Does it own its data? | Its own tables, others reference by ID | Shared tables, cross-joins |
| Can it be tested alone? | Fakes for 1-3 ports | Needs the whole system up |
| Does the language change at the edge? | Different meaning of "Account" | Same model on both sides |

Use change history to find real boundaries:

```bash
# Pairs of files that change together (co-change); high counts across folders = misplaced boundary
git log --since=6.months --name-only --format='format:COMMIT' \
  | awk '$0=="COMMIT"{for(i in f)for(j in f)if(i<j)p[i" <-> "j]++; delete f; next} NF{f[$0]=1}
         END{for(i in f)for(j in f)if(i<j)p[i" <-> "j]++; for(k in p)print p[k]"\t"k}' \
  | sort -rn | head -20
# Hotspots: most-changed files
git log --since=6.months --format= --name-only | sort | uniq -c | sort -rn | head -20
```

Tools: CodeScene / `code-maat` for change coupling, `pydeps`/`import-linter` (Python),
`madge`/`dependency-cruiser` (TS) for the static graph.

## Boundary sizing heuristics

- Prefer fewer, larger modules early; split when a module has two clear clusters of change.
- A module with one function and no data is too small (merge it into its caller).
- Interfaces should be coarse-grained across process boundaries (one call per use case, not per field).
- Keep synchronous call depth between services <= 2; more means the boundary is wrong.

## Information hiding (Parnas, 1972)

Draw boundaries around *decisions likely to change* (a file format, a vendor, an algorithm, a pricing
rule), so each change is hidden behind one module's interface. Do not draw them around processing steps
(read -> parse -> transform -> write) - a format change then ripples through every step.

## Over-architecture: symptoms

- More layers than business rules: request -> controller -> service -> manager -> repository -> DAO for
  `SELECT * FROM todos`.
- Interfaces with one implementation and no fake used in tests.
- A DI container, event bus, or plugin system in an app with one developer and one deployment.
- Microservices with one team; Kubernetes for a single low-traffic API.
- Generic frameworks built in-house ("our own ORM/workflow engine") before the third concrete use.
- CQRS/event sourcing for CRUD.
- Configuration to switch databases/clouds that nobody will switch.
- Folder tree designed before the first feature works.

Cost: each layer adds files to touch per change, mapping code, places for bugs, and onboarding time.

## Under-architecture: symptoms (the other failure)

- Business rules in route handlers, React components, or SQL scattered through the code.
- One 3,000-line module that every change touches; merge conflicts on every PR.
- Tests impossible without a full database and network.
- Circular imports; "don't touch that file".
- Copy-pasted rules diverging (the same discount logic in API and frontend with different results).

## Evolutionary approach

1. Start with the smallest structure that keeps the domain logic out of the delivery mechanism
   (routes call functions; functions are testable).
2. Introduce a port the first time you need a second implementation (often: a fake for tests of a hard
   dependency such as a payment API).
3. Split a module when change data shows two clusters, or a second team arrives.
4. Extract a service only for the drivers in `monolith-vs-microservices.md`.
5. Record each step as an ADR.

"Make the change easy, then make the easy change" - refactor toward the needed boundary right before the
feature that needs it, not months before.

## Reversible vs irreversible decisions

Bezos' one-way/two-way doors applied to architecture:
- Two-way doors (decide fast, change later): folder layout, internal module APIs, library choice inside
  a module, in-process event dispatch.
- One-way doors (decide carefully, write an ADR, prototype): public API contracts, database engine,
  data model of core aggregates, service split, auth model, event schemas consumed by others,
  multi-tenancy strategy, programming language/runtime.

Spend design effort in proportion to irreversibility.

## Fitness functions

Make architectural rules executable so they survive:
- Import contracts (import-linter / dependency-cruiser) in CI.
- Tests asserting no domain module imports `fastapi`/`sqlalchemy`.
- Performance budgets (p95 latency tests, bundle size limits with `size-limit`).
- Schema compatibility checks for public APIs (`oasdiff` for OpenAPI breaking changes).

## Design review checklist

- [ ] Each module/service named after a business capability, with an owner
- [ ] Domain logic testable without I/O
- [ ] Each table owned by exactly one module
- [ ] No dependency cycles; dependency rule enforced in CI
- [ ] Every port has at least two implementations (real + fake) or is removed
- [ ] Sync call chains <= 2 hops; async flows have idempotent consumers and a DLQ
- [ ] Irreversible decisions have ADRs
- [ ] Nothing exists only "for future flexibility"

Sources:
- https://martinfowler.com/bliki/BoundedContext.html
- https://www.win.tue.nl/~wstomv/edu/2ip30/references/criteria_for_modularization.pdf
- https://martinfowler.com/articles/designDead.html
- https://www.thoughtworks.com/insights/articles/fitness-function-driven-development
- https://github.com/adamtornhill/code-maat
- https://github.com/oasdiff/oasdiff
- https://import-linter.readthedocs.io/
