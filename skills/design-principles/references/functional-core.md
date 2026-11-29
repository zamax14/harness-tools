# Pure functions, functional core / imperative shell, explicit over implicit, fail fast

## Pure functions

A pure function's output depends only on its inputs and it has no observable side effects (no I/O, no
mutation of arguments or globals, no reading the clock/random/env). Pure functions are trivially
testable, cacheable (`functools.cache`), parallelizable and safe to reorder.

Impurity sources to look for: `datetime.now()`, `time.time()`, `random`, `uuid4()`, `os.environ`,
file/network/DB access, `print`/logging, mutating a parameter, module-level mutable state.

```python
# Impure: hidden clock, mutates input
def expire(sessions: list[Session]) -> None:
    for s in sessions:
        if s.created < datetime.now(UTC) - timedelta(hours=1):
            s.active = False

# Pure: time is a parameter, returns new values
def expired_ids(sessions: Iterable[Session], now: datetime, ttl: timedelta) -> set[str]:
    return {s.id for s in sessions if s.created < now - ttl}
```

## Functional core, imperative shell (Gary Bernhardt)

Structure each feature as: shell gathers inputs (I/O) -> core decides (pure) -> shell performs effects.
The core holds the branches; the shell is straight-line code with almost no conditionals, so it needs
only a few integration tests.

```python
# core.py - pure; unit-test exhaustively
@dataclass(frozen=True, slots=True)
class Reorder:
    sku: str
    qty: int

def plan_reorders(stock: Mapping[str, int], minimums: Mapping[str, int], batch: int) -> list[Reorder]:
    return [
        Reorder(sku, ((minimums[sku] - have) // batch + 1) * batch)
        for sku, have in stock.items()
        if sku in minimums and have < minimums[sku]
    ]

# shell.py - I/O only; one integration test
def run(db: Session, supplier: SupplierClient) -> None:
    stock = dict(db.execute(select(Item.sku, Item.qty)).all())
    minimums = dict(db.execute(select(Rule.sku, Rule.min_qty)).all())
    for r in plan_reorders(stock, minimums, batch=10):
        supplier.order(r.sku, r.qty)
```

TypeScript/React version: keep transformation logic in plain `.ts` functions; components and hooks are
the shell.

```ts
// cart.ts (core)
export type Line = { price: number; qty: number };
export const subtotal = (lines: readonly Line[]) =>
  lines.reduce((s, l) => s + l.price * l.qty, 0);

// Cart.tsx (shell)
export function Cart() {
  const { data: lines = [] } = useQuery({ queryKey: ["cart"], queryFn: fetchCart });
  return <p>Total: {subtotal(lines).toFixed(2)}</p>;
}
```

Data pipelines (pandas/polars): write transforms as functions `DataFrame -> DataFrame` with no reads
or writes inside; one `main()` loads, calls the chain, saves. Polars lazy frames make this natural:
`pipeline(pl.scan_parquet(src)).sink_parquet(dst)`.

## Immutability defaults

- Python: `@dataclass(frozen=True, slots=True)` for values; `tuple`/`frozenset` for fixed collections;
  pydantic `model_config = ConfigDict(frozen=True)` for immutable DTOs; return new objects with
  `dataclasses.replace(obj, field=...)` or `model.model_copy(update={...})`.
- TS: `readonly` fields, `ReadonlyArray<T>`, `as const`, spread to copy (`{ ...user, name }`). Use
  `structuredClone` for deep copies instead of JSON round-trips.
- Never use mutable default arguments (`def f(x: list = [])`) - ruff `B006` catches it.

## Explicit over implicit

From PEP 20. Concretely:
- Dependencies are parameters, not globals or import-time singletons. No work at import time (no DB
  connection, no network, no reading big files) - it makes imports slow and tests order-dependent.
- Configuration is loaded once at startup into a typed object (`pydantic-settings` `BaseSettings`) and
  passed down. Do not read `os.environ` deep in business code.
- Return values over out-parameters and mutation.
- Keyword-only args for anything that is not obviously positional: `def resize(img, *, width, height)`.
- No implicit type coercion: TS `strict: true`, `noUncheckedIndexedAccess: true`; Python type hints
  checked by mypy/pyright in CI.
- Avoid `**kwargs` passthrough in public APIs - it hides the contract.
- Name magic values: `HTTPStatus.NOT_FOUND`, `Enum`, `Literal["asc", "desc"]`.

## Fail fast

Detect errors as close to the cause as possible and stop.

Rules:
- Validate at trust boundaries (HTTP body, CLI args, env, files, third-party responses) by *parsing*
  into typed values: pydantic models / `TypeAdapter`, Zod `.parse()`. Inside the boundary, trust the types.
- Raise on impossible states instead of returning `None` or a default that hides the bug.
- Never `except Exception: pass` / `catch {}`. Catch the narrowest exception you can handle, and handle it
  (retry, fallback with a log line, or re-raise with context: `raise ConfigError(...) from e`).
- Do not use `assert` for runtime validation in Python - asserts vanish under `python -O`. Use them for
  internal invariants and tests only.
- Fail at startup, not at first request: validate config and connectivity in the app lifespan.
- Error messages say what was expected, what was received, and how to fix it.

"Parse, don't validate" (Alexis King): a validator returns `bool` and the knowledge is lost; a parser
returns a more precise type, so later code cannot forget the check.

```python
# Validate (knowledge lost):
def is_valid_email(s: str) -> bool: ...
if is_valid_email(raw): send(raw)          # send() still accepts any str

# Parse (knowledge kept in the type):
from pydantic import BaseModel, EmailStr, Field   # EmailStr requires the email-validator extra

class Signup(BaseModel):
    email: EmailStr
    age: int = Field(ge=13)

signup = Signup.model_validate_json(body)   # raises ValidationError with all problems listed
```

```ts
const Env = z.object({ DATABASE_URL: z.url(), PORT: z.coerce.number().int().default(3000) });
export const env = Env.parse(process.env);  // crash at startup with a clear message
```

Fail fast vs. resilience: fail fast inside a unit of work; be resilient *between* units (a worker that
crashes on one bad message should dead-letter it and continue, not halt the queue). Batch jobs over
untrusted rows: collect per-row errors, write them out, and exit non-zero if any occurred.

## Errors as values (when to use)

Exceptions are the default in Python and TS. Use result-like returns only for *expected* outcomes the
caller must branch on (e.g. `lookup()` returning `None` for "not found", or a TS discriminated union
`{ ok: true, value } | { ok: false, error }` for form validation). Do not wrap every function in a
Result type - it doubles the code with no safety gain without language support.

Sources:
- https://www.destroyallsoftware.com/screencasts/catalog/functional-core-imperative-shell
- https://lexi-lambda.github.io/blog/2019/11/05/parse-don-t-validate/
- https://peps.python.org/pep-0020/
- https://docs.pydantic.dev/latest/concepts/models/
- https://docs.pydantic.dev/latest/concepts/pydantic_settings/
- https://zod.dev/api
- https://docs.astral.sh/ruff/rules/mutable-argument-default/
- https://www.typescriptlang.org/tsconfig/#noUncheckedIndexedAccess
