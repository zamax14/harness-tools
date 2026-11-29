---
description: Code-level design rules - SOLID, KISS, DRY/rule of three, YAGNI, coupling/cohesion, composition, Demeter, fail fast, functional core, naming, size limits, code smells and Fowler refactorings. Use when writing, reviewing or refactoring functions/classes/modules, or deciding whether to abstract, split or deduplicate.
---

# Design principles

Principles are tools for keeping code cheap to change, not goals. Apply one only when you can name the
change it makes cheaper. When two principles conflict, prefer the one that produces less code today.

## Core rules

- Write the simplest code that passes the current requirement. Never add a parameter, hook, interface or
  config "for later" - speculative flexibility is paid for on every read and is usually wrong (YAGNI).
- Deduplicate knowledge, not text. Two identical snippets that change for different reasons are not
  duplication; merging them couples unrelated features (DRY is about a single source of truth for a *fact*).
- Wait for the third occurrence before extracting an abstraction (rule of three). A wrong abstraction costs
  more than duplication - inline it back when callers start passing flags to steer it.
- Give each module one reason to change (SRP). Test: describe it in one sentence without "and".
- Depend on abstractions only at real seams (I/O, third-party services, plugins). Never create an interface
  with a single implementation and no test double need - it is indirection, not decoupling.
- Prefer composition and plain functions over inheritance. Inherit only for a true is-a relation that
  satisfies Liskov, and keep hierarchies at most one level deep below an abstract base.
- Push I/O to the edges: a pure core that computes decisions, a thin shell that reads, writes and calls
  services. Pure code needs no mocks to test.
- Fail fast at boundaries: validate input where it enters (parse, don't validate), raise immediately on
  impossible states, never swallow exceptions. A crash at the cause beats corrupt data three layers later.
- Be explicit: pass dependencies as arguments, return values instead of mutating inputs, no hidden globals,
  no import-time side effects, no magic strings - name the constant or use an enum/Literal.
- Talk only to your direct collaborators (Demeter). `order.customer.address.city` in business logic means
  a missing method or a missing value object.
- Name by intent in the domain's words. Booleans read as predicates (`is_active`, `has_access`), functions
  as verbs, collections as plurals. A name that needs a comment is the wrong name.
- Keep functions short enough to see whole (guide: <= 30-40 lines, <= 3 levels of nesting, <= 4 params).
  These are smells to investigate, not hard limits - a flat 60-line match statement can be fine.
- Refactor in small behavior-preserving steps under green tests; never mix a refactor and a behavior
  change in the same commit.

## Decision tables

| Situation | Default | Deviate when |
|---|---|---|
| Same code appears twice | Leave it | It encodes one business rule that must change in lockstep - extract now |
| Same code appears 3+ times | Extract function | Copies already diverge in subtle ways - keep separate |
| Need varying behavior | Pass a function / strategy object | Many related operations vary together - Protocol/ABC |
| Sharing behavior between types | Composition / helper function | True is-a + shared invariants - inheritance (1 level) |
| Function grows a boolean flag param | Split into two functions | Flag is pure data passed through (e.g. `dry_run`) |
| Dependency on external system | Inject it (param / constructor) | Script or one-off with no tests - call directly |
| Bad input from outside | Raise at the boundary with a precise error | Batch job where partial results matter - collect errors, report all |
| Mutable state across calls | Return new values | Measured hot loop - mutate locally, keep it private |

| Abstraction tool (Python / TS) | Use for |
|---|---|
| Plain function / callable param | One varying behavior |
| `Protocol` / TS `interface` (structural) | Seam with 2+ implementations or a test fake |
| `abc.ABC` / abstract class | Shared template + enforced hooks (rare) |
| `@dataclass(frozen=True, slots=True)` / `readonly` type | Values and records |
| `Enum` / `Literal` / TS union of literals | Closed sets of options - never bare strings |

## Review checklist

1. Can any new abstraction be deleted with the code still reading well? Delete it.
2. Does any function do I/O and decision logic at once? Split core from shell.
3. Any caught-and-ignored exception, `except Exception: pass`, or `catch {}`? Fix it.
4. Any flag argument, long parameter list, or chain of 3+ dots into other objects? Refactor.
5. Do names match the domain vocabulary used by the users/tickets?

## References

- `${CLAUDE_SKILL_DIR}/references/solid.md` - read when applying or reviewing SRP/OCP/LSP/ISP/DIP; Python and TS bad/good pairs.
- `${CLAUDE_SKILL_DIR}/references/simplicity.md` - read when deciding whether to abstract, deduplicate or build for the future (KISS, DRY, rule of three, YAGNI, wrong abstraction).
- `${CLAUDE_SKILL_DIR}/references/coupling-cohesion.md` - read when splitting modules, untangling dependencies, or choosing composition vs inheritance; includes Law of Demeter and separation of concerns.
- `${CLAUDE_SKILL_DIR}/references/functional-core.md` - read when code mixes I/O with logic, is hard to test, or relies on hidden state; covers pure functions, explicit over implicit, fail fast, parse-don't-validate.
- `${CLAUDE_SKILL_DIR}/references/naming-and-size.md` - read when naming things or judging whether a function/class/module is too big.
- `${CLAUDE_SKILL_DIR}/references/code-smells.md` - read during code review to classify what is wrong and which refactoring fixes it.
- `${CLAUDE_SKILL_DIR}/references/refactoring-catalog.md` - read before a refactor: Fowler's catalog grouped by smell, with safe step sequences.

## Related skills

- `software-architecture` - the same ideas at module/service scale (boundaries, dependency rule, DDD).
- `unix-philosophy` - small composable programs, CLI and shell design.
