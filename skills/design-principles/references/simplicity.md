# Simplicity: KISS, DRY, rule of three, YAGNI

These four rules answer one question: how much structure should this code have *today*?
Default answer: as little as the current, known requirements need.

## KISS - keep it simple

"Simple" means few moving parts and few concepts a reader must hold, not few characters.
Rich Hickey's distinction: simple = not interleaved (opposite of complex); easy = familiar/near at hand.
Prefer simple even when it is not the easiest thing to type.

Concrete rules:
- Use the standard library before a dependency, a dependency before a framework, a function before a class.
- One way to do each thing in a codebase. Two HTTP clients, two date libraries, two config loaders = complexity.
- Flat beats nested: guard clauses and early returns over pyramids of `if`.
- Data over code: a dict/table of cases beats a chain of conditionals when the cases are data.
- No metaprogramming (metaclasses, decorators that rewrite signatures, `Proxy`, dynamic `getattr`
  dispatch) unless it removes a large, measured amount of code.

Bad - clever:

```python
result = reduce(lambda a, x: {**a, x["k"]: a.get(x["k"], 0) + x["v"]}, rows, {})
```

Good - boring:

```python
from collections import Counter

result: Counter[str] = Counter()
for row in rows:
    result[row["k"]] += row["v"]
```

```ts
// Bad: nested ternaries
const label = n === 0 ? "none" : n === 1 ? "one" : n < 5 ? "few" : "many";

// Good: early returns in a named function
function label(n: number): "none" | "one" | "few" | "many" {
  if (n === 0) return "none";
  if (n === 1) return "one";
  if (n < 5) return "few";
  return "many";
}
```

## DRY - don't repeat yourself

Original definition (Hunt & Thomas, The Pragmatic Programmer): "Every piece of *knowledge* must have a
single, unambiguous, authoritative representation within a system." DRY is about knowledge, not
keystrokes.

Real duplication (fix it):
- The same business rule (tax rate, password policy, status transitions) coded in two places.
- A schema defined twice (DB model + API model + TS type maintained by hand). Generate or derive one
  from the other: pydantic model -> OpenAPI -> generated TS client; Zod schema -> `z.infer<typeof S>`;
  Prisma schema -> generated client types.
- Constants copied as literals (`0.16`, `"pending"`) across files.

Coincidental duplication (leave it):
- Two validation functions that look alike today but belong to different features/actors.
- Test setup repeated across tests - explicit per-test arrange blocks read better than a deep fixture
  hierarchy (DAMP tests: Descriptive And Meaningful Phrases).
- Similar SQL in two reports owned by different stakeholders.

```python
# Bad: one rule, two places - they will drift
# api/routes.py
if len(password) < 12: raise HTTPException(422, "too short")
# cli/create_user.py
if len(password) < 10: sys.exit("too short")

# Good: one authoritative definition, used by both edges
# domain/passwords.py
MIN_PASSWORD_LEN = 12
def check_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LEN:
        raise WeakPassword(f"password must be at least {MIN_PASSWORD_LEN} characters")
```

```ts
// Good: one schema, type derived (Zod 4)
import { z } from "zod";
export const User = z.object({ id: z.uuid(), email: z.email(), name: z.string().min(1) });
export type User = z.infer<typeof User>;
```

## Rule of three

Don Roberts via Fowler (Refactoring): the first time, just do it; the second time, wince and duplicate;
the third time, refactor. Reason: with three examples you can see which parts truly vary. With two you
are guessing, and the guess becomes a parameter that every caller must understand.

## The wrong abstraction

Sandi Metz: "duplication is far cheaper than the wrong abstraction". The failure pattern:

1. Programmer A extracts shared code into `process(data)`.
2. A new case is slightly different; programmer B adds a parameter and a conditional.
3. Repeat until `process(data, mode, legacy=False, skip_tax=None, hook=None)`.

Symptoms: boolean/enum params that select code paths, callers passing `None` for most args, branches
used by exactly one caller. Fix: inline the abstraction back into every caller (Inline Function), delete
the branches each caller does not use, then re-extract only what is truly common.

## YAGNI - you aren't gonna need it

From Extreme Programming (Beck, Jeffries): implement things when you actually need them, never when you
foresee that you need them. Fowler lists the costs of a presumptive feature: cost of building, cost of
delay (what you did not build instead), cost of carry (complexity in every later change), cost of repair
(it was built wrong because the need was imagined).

YAGNI applies to: plugin systems, config options nobody set, generic repositories, multi-database
support, abstract base classes for one subclass, feature flags for features that shipped, "v2" endpoints
nobody calls, microservices for a 2-person team, caching without a measured hot path.

YAGNI does NOT apply to (do these from day one - they are cheap now and expensive later):
- Tests, types, linting (ruff, `tsc --strict`), formatting.
- Input validation at trust boundaries, auth, secrets out of code.
- Database migrations (alembic, Prisma migrate) instead of hand-edited schemas.
- Structured logging and meaningful error messages.
- Keeping code easy to change (small functions, clear names) - that is what *lets* you defer features.

Bad:

```python
class StorageBackend(ABC):           # one implementation, "in case we move to GCS"
    @abstractmethod
    def put(self, key: str, data: bytes) -> None: ...

class S3Backend(StorageBackend): ...

def make_backend(kind: str = "s3") -> StorageBackend:
    return {"s3": S3Backend}[kind]()
```

Good:

```python
def put_object(client: S3Client, bucket: str, key: str, data: bytes) -> None:
    client.put_object(Bucket=bucket, Key=key, Body=data)
# When a second backend actually arrives, introduce a Protocol then; the refactor is ~20 lines.
```

## Decision checklist before adding structure

1. Which requirement, today, needs this? If none: do not add it.
2. Is there a second real caller/implementation now? If not: no interface, no parameter.
3. Will deleting it later be harder than adding it later? If adding later is easy: wait.
4. Does it cross a trust boundary or affect data integrity? Then it is not speculative: do it.

Sources:
- https://martinfowler.com/bliki/Yagni.html
- https://sandimetz.com/blog/2016/1/20/the-wrong-abstraction
- https://pragprog.com/titles/tpp20/the-pragmatic-programmer-20th-anniversary-edition/
- https://www.infoq.com/presentations/Simple-Made-Easy/
- https://zod.dev/api
- https://docs.python.org/3/library/collections.html#collections.Counter
