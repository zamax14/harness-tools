---
description: GoF and modern design patterns (repository, unit of work, DI, Result, outbox, saga, circuit breaker, retry, middleware, plugins) with Python 3.12+ and TypeScript examples and simpler alternatives. Use when designing or refactoring structure, choosing a pattern, or reviewing code for over- or under-engineering.
---

# Design patterns

A pattern is a name for a recurring solution, not a goal. In Python and TypeScript, functions,
dicts, Protocols/interfaces, generators, `match`/discriminated unions and modules already cover
most GoF patterns. Start simple, add structure when the code asks for it.

## Core rules

- Try the simpler form first: function, `dict[str, Callable]`, kwargs/options object, module,
  `Protocol`. Use the class-based pattern only when the simple form fails in a way you can name.
- Abstract on the third real case, not the first. Never write an interface with one
  implementation unless a test fake uses it today, because unused flexibility still costs reading time.
- Name code after the domain (`pricing.py`, `place_order`), not the pattern (`PricingStrategyFactory`).
- Use structural typing for ports: `typing.Protocol` in Python, `interface` in TS. Do not make
  implementations inherit from an ABC just to satisfy a type.
- Prefer composition and higher-order functions over inheritance. Use inheritance for framework
  hooks (template method the framework calls), not to reuse code.
- Inject dependencies as parameters and wire them in one composition root (FastAPI `Depends`,
  lifespan, `main()`). Do not use singletons or mutable module globals for shared state, because
  they hide dependencies and leak state between tests.
- Use the library's built-in pattern instead of wrapping it: SQLAlchemy `Session` is the unit
  of work, FastAPI `Depends` is DI, Starlette/Express middleware is chain of responsibility,
  tenacity is retry, `functools.cache` is flyweight, generators are iterators.
- Make illegal states unrepresentable: `StrEnum` plus a transition table, or a TS discriminated
  union, instead of loose strings and booleans.
- Every network call gets a timeout. Retry only transient errors on idempotent operations, at one
  layer only, with jittered exponential backoff and a cap.
- Never publish a message and commit a transaction as two separate steps. Use a transactional outbox,
  and make consumers idempotent.
- Exceptions for bugs and infrastructure failures; Result values (or Zod `safeParse`) for expected
  domain failures. Do not mix both for the same failure.

## Decision table: problem -> pattern -> simpler alternative first

| Problem | Pattern | Try first |
| --- | --- | --- |
| Pick an implementation from runtime data | Factory method | `dict[str, Callable]` lookup |
| Families of matching objects | Abstract factory | Frozen dataclass/object of factory functions |
| Many optional constructor args | Builder | Kwargs with defaults, pydantic model, options object |
| Staged or conditional construction | Builder | Immutable query builder (SQLAlchemy `select`, Zod chain) |
| Copy a configured object with changes | Prototype | `dataclasses.replace`, `copy.replace` (3.13), spread, `structuredClone` |
| One shared instance | Singleton | Module-level instance or `@lru_cache` factory, injected |
| Third-party API does not fit your port | Adapter | A function at the call site |
| N x M subclass explosion | Bridge | Pass the implementation as a constructor argument |
| Tree of items treated uniformly | Composite | Recursive union type plus one recursive function |
| Add caching/logging/retry around calls | Decorator | `@functools.wraps` higher-order function |
| Hide a multi-step subsystem | Facade | A module with a few functions |
| Millions of repeated immutable values | Flyweight | `functools.cache`, `sys.intern`, categorical dtype |
| Lazy, guarded or remote access | Proxy | `functools.cached_property`, explicit `load()` |
| Ordered handlers that may stop a request | Chain of responsibility | Framework middleware, or a loop over functions |
| Queue, log, undo or send an action | Command | Closure or `functools.partial` |
| Evaluate a small user DSL | Interpreter | JSON tree plus `match`; JMESPath/CEL; never `eval` |
| Walk or paginate a collection | Iterator | Generator / async generator |
| Many components coordinating | Mediator | Parent component or one coordinator function |
| Snapshot and restore state | Memento | Keep previous immutable states |
| Notify in-process listeners | Observer | A callback; `EventTarget`; return an unsubscribe |
| Lifecycle with transition rules | State | `StrEnum` plus transition dict; TS union |
| Swappable algorithm | Strategy | Pass a function (`sorted(key=)`) |
| Fixed steps, varying parts | Template method | Function taking the varying steps as callables |
| Operations over a fixed node set | Visitor | `match` / exhaustive `switch`, `singledispatch` |
| Domain logic testable without a DB | Repository | Query functions taking a session |
| Several writes succeed or fail together | Unit of work | `with Session.begin()`, `prisma.$transaction` |
| Same use case from API, CLI, worker | Service layer | Plain functions in `services.py` |
| Swap collaborators in tests | Dependency injection | Parameters plus one composition root |
| Reusable, composable business rules | Specification | Named functions returning SQLAlchemy/Prisma filters |
| Expected failures visible in types | Result/Either | Union of dataclasses plus `match`; Zod `safeParse`; neverthrow |
| Optional collaborator checked for None everywhere | Null object | `NullHandler`, `nullcontext`, no-op object default |
| Reads and writes need different shapes | CQRS (light) | Separate read queries into DTOs; same database |
| Many independent reactions to one event | Pub/sub | Direct calls; in-process bus; broker when cross-process |
| Ordered, reorderable processing stages | Pipeline/middleware | List of functions and a loop; `.pipe()` |
| Add implementations without editing core | Plugin/registry | Literal dict; decorator registry; entry points |
| Transient network failures | Retry with backoff | tenacity / cockatiel with jitter and cap |
| Dependency down, requests pile up | Circuit breaker | Timeout plus fail fast; cockatiel / pybreaker |
| DB change must reliably emit an event | Transactional outbox | Consumer polls the source table |
| Multi-service transaction | Saga | One DB transaction if possible; Temporal otherwise |

## Choosing between close neighbors

| If you are torn between | Choose | When |
| --- | --- | --- |
| Strategy vs State | Strategy | Caller picks the behavior |
| | State | The object's own lifecycle picks it |
| Decorator vs Proxy | Decorator | Adds behavior, stackable |
| | Proxy | Controls access, same behavior |
| Adapter vs Facade | Adapter | Change one interface's shape |
| | Facade | Simplify a whole subsystem |
| Observer vs Pub/sub | Observer | Same process, subscriber knows the subject |
| | Pub/sub | Decoupled via topic or broker, often cross-process |
| Command vs Strategy | Command | The action is stored, queued or undone |
| | Strategy | The algorithm is injected and run now |

## References

- `${CLAUDE_SKILL_DIR}/references/creational.md`: when you need to build objects: factory method, abstract factory, builder, prototype, singleton.
- `${CLAUDE_SKILL_DIR}/references/structural.md`: when you need to wrap or compose objects: adapter, bridge, composite, decorator, facade, flyweight, proxy.
- `${CLAUDE_SKILL_DIR}/references/behavioral.md`: when you need to move behavior around: chain of responsibility, command, interpreter, iterator, mediator, memento, observer, state, strategy, template method, visitor.
- `${CLAUDE_SKILL_DIR}/references/enterprise.md`: when you are structuring app layers: repository, unit of work, service layer, DI, specification, CQRS, Result type, null object.
- `${CLAUDE_SKILL_DIR}/references/extensibility.md`: when you are adding pub/sub, pipelines and middleware (ASGI, Express), or plugins and registries (entry points, pluggy).
- `${CLAUDE_SKILL_DIR}/references/resilience.md`: when code makes network or cross-service calls: retry with backoff, circuit breaker, transactional outbox, saga.
- `${CLAUDE_SKILL_DIR}/references/anti-patterns.md`: when reviewing a design or refactor: god object, anemic domain debate, singleton abuse, pattern-itis, premature abstraction, plus a pre-pattern checklist.

## Related skills

- `ponytail`, `ponytail:ponytail-review`: to cut over-engineering. Run them after a design adds layers.
- `code-review`: to check correctness once the structure is chosen.
