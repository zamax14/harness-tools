# Creational patterns (GoF)

Creational patterns control how objects get made. In Python and TypeScript most of them shrink
to a plain function, a dict, keyword arguments or a module, because classes and functions are
already first-class values. Reach for the class-based form only when the simple form gets in the way.

Format for each pattern: intent, use when, skip when (with the simpler form), Python 3.12+,
TypeScript (strict), and where it shows up in real libraries.

---

## Factory Method

**Intent.** Let a caller ask for "a thing of kind X" without naming the concrete class. Subclasses
or a lookup decide which class gets built.

**Use when.** The concrete type comes from runtime data (config, a file extension, a URL scheme),
and callers should not import every implementation.

**Skip when.** There is only one product, or the choice is a fixed `if`. Simpler form first: a
function that returns the object, or a `dict[str, Callable]`. A class hierarchy that exists only
to override `create()` is the Java form of what Python does with a dict.

```python
from collections.abc import Callable
from typing import Protocol

class Exporter(Protocol):
    def export(self, rows: list[dict]) -> bytes: ...

class CsvExporter:
    def export(self, rows: list[dict]) -> bytes: ...

class ParquetExporter:
    def export(self, rows: list[dict]) -> bytes: ...

# The factory is a dict. Classes are callables, so they are the factories.
EXPORTERS: dict[str, Callable[[], Exporter]] = {
    "csv": CsvExporter,
    "parquet": ParquetExporter,
}

def make_exporter(fmt: str) -> Exporter:
    try:
        return EXPORTERS[fmt]()
    except KeyError:
        raise ValueError(f"unknown format {fmt!r}; expected one of {sorted(EXPORTERS)}") from None
```

```typescript
interface Exporter { export(rows: Record<string, unknown>[]): Uint8Array }

const exporters = {
  csv: (): Exporter => ({ export: (rows) => encodeCsv(rows) }),
  parquet: (): Exporter => ({ export: (rows) => encodeParquet(rows) }),
} satisfies Record<string, () => Exporter>;

type Format = keyof typeof exporters; // "csv" | "parquet", checked at compile time

export function makeExporter(fmt: Format): Exporter {
  return exporters[fmt]();
}
```

Bad vs good: a `ExporterFactory` abstract class with `CsvExporterFactory` and
`ParquetExporterFactory` subclasses adds two classes per format and buys nothing over the dict.

**In the wild.** `logging.getLogger(name)`, `sqlalchemy.create_engine(url)` (the URL scheme picks
the dialect), `pathlib.Path(...)` (returns `PosixPath` or `WindowsPath`), `document.createElement(tag)`,
`React.createElement(type, props)`.

---

## Abstract Factory

**Intent.** Build a family of related objects that must match each other (a light-theme button
with a light-theme dialog; a Postgres connection with a Postgres SQL compiler).

**Use when.** You have two or more families and mixing members across families is a real bug.

**Skip when.** There is one family, or the members do not depend on each other. Simpler form first:
a frozen dataclass or plain object that bundles the matching factory functions. That is an
abstract factory without the hierarchy.

```python
from dataclasses import dataclass
from collections.abc import Callable

@dataclass(frozen=True, slots=True)
class StorageKit:
    open_blob: Callable[[str], bytes]
    list_keys: Callable[[str], list[str]]

def local_kit(root: str) -> StorageKit:
    from pathlib import Path
    base = Path(root)
    return StorageKit(
        open_blob=lambda key: (base / key).read_bytes(),
        list_keys=lambda prefix: [p.name for p in base.glob(f"{prefix}*")],
    )

def s3_kit(bucket: str) -> StorageKit:
    ...  # same shape, boto3-backed functions

kit = local_kit("/data") if settings.env == "dev" else s3_kit("prod-bucket")
```

```typescript
interface StorageKit {
  readonly openBlob: (key: string) => Promise<Uint8Array>;
  readonly listKeys: (prefix: string) => Promise<string[]>;
}

const memoryKit = (store: Map<string, Uint8Array>): StorageKit => ({
  openBlob: async (key) => store.get(key) ?? Promise.reject(new Error(`missing ${key}`)),
  listKeys: async (prefix) => [...store.keys()].filter((k) => k.startsWith(prefix)),
});
```

**In the wild.** SQLAlchemy dialects (each dialect supplies a matching compiler, type compiler and
DBAPI adapter), `fsspec` filesystems, UI kits with themed component sets, Tailwind/shadcn theme
tokens.

---

## Builder

**Intent.** Construct a complex object step by step, often with a fluent API, and validate once at
the end.

**Use when.** Construction is staged or conditional (a query built from optional filters), the
result is immutable, or many parts must be validated together.

**Skip when.** The object only has many optional fields. Simpler form first: keyword arguments
with defaults (Python) or an options object (TypeScript). A `PizzaBuilder().with_cheese().build()`
for a dataclass with six fields is pattern-itis.

```python
# Simpler form first: kwargs plus validation in the model.
from pydantic import BaseModel, Field

class HttpRetryConfig(BaseModel):
    attempts: int = Field(default=3, ge=1)
    backoff_s: float = 0.5
    statuses: frozenset[int] = frozenset({429, 502, 503, 504})

cfg = HttpRetryConfig(attempts=5)  # no builder needed
```

```python
# Builder that earns its keep: optional, conditional, composable query parts.
from sqlalchemy import select
from app.models import Order

def orders_query(customer_id: int | None, status: str | None, limit: int = 50):
    stmt = select(Order).order_by(Order.created_at.desc()).limit(limit)
    if customer_id is not None:
        stmt = stmt.where(Order.customer_id == customer_id)
    if status is not None:
        stmt = stmt.where(Order.status == status)
    return stmt  # Select is immutable; each call returns a new statement
```

```typescript
// Immutable fluent builder: each step returns a new value, so partial builds are reusable.
type Query = Readonly<{ table: string; where: readonly string[]; limit?: number }>;

const from = (table: string) => builder({ table, where: [] });

function builder(q: Query) {
  return {
    where: (clause: string) => builder({ ...q, where: [...q.where, clause] }),
    limit: (n: number) => builder({ ...q, limit: n }),
    build: (): Query => q,
  };
}

const base = from("orders").where("status = 'paid'");
const recent = base.limit(10).build(); // base is untouched
```

Pitfall: a mutable builder shared between two call sites leaks state between them. Return a new
builder on each step (as SQLAlchemy `Select` and Zod schemas do), or make the builder single-use.

**In the wild.** SQLAlchemy `select().where().order_by()`, Zod `z.string().min(1).email()`,
Polars `LazyFrame` chains, Knex/Kysely/Drizzle query builders, `httpx.URL.copy_with(...)`,
`yarl.URL.with_query(...)`.

---

## Prototype

**Intent.** Make new objects by copying a configured existing one instead of building from scratch.

**Use when.** Building from scratch is expensive or needs data you no longer have, and a copy with
a few changes is what you need (a template document, a preconfigured request).

**Skip when.** Almost always: the language already ships it. Python has `copy.copy`,
`copy.deepcopy`, `dataclasses.replace` and, from 3.13, `copy.replace`. JavaScript has object
spread and `structuredClone`. Do not write a `clone()` method by hand.

```python
from dataclasses import dataclass, replace

@dataclass(frozen=True, slots=True)
class Request:
    method: str
    url: str
    headers: tuple[tuple[str, str], ...] = ()
    timeout_s: float = 10.0

base = Request("GET", "https://api.example.com", headers=(("Accept", "application/json"),))
slow = replace(base, timeout_s=60.0)  # copy with one change; base is unchanged
```

```typescript
const base = { method: "GET", headers: { Accept: "application/json" }, timeoutMs: 10_000 } as const;
const slow = { ...base, timeoutMs: 60_000 };          // shallow copy with override
const deep = structuredClone({ nested: { a: [1, 2] } }); // deep copy; no functions or class prototypes
```

Pitfall: shallow copies share nested mutable values. `{ ...base }` shares `base.headers`; mutate
it and both change. Keep nested data immutable (`readonly`, tuples, frozen dataclasses) or deep copy.
`structuredClone` drops class prototypes and throws on functions.

**In the wild.** JavaScript's prototype chain itself (`Object.create`), `pandas.DataFrame.copy()`,
`torch.nn.Module` copied with `copy.deepcopy` for target networks, pydantic `model.model_copy(update={...})`.

---

## Singleton

**Intent.** Guarantee one instance of something and give global access to it.

**Use when.** Truly one per process and stateless or thread-safe: a connection pool, a settings
object, a logger registry.

**Skip when.** You want it for convenience of access. Simpler form first: a module-level instance
(Python modules are imported once) or an exported `const` (ES modules are evaluated once). Better
still, create it at startup and pass it in (dependency injection), so tests can swap it.

```python
# settings.py -- the module is the singleton
from functools import lru_cache
from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    database_url: str
    debug: bool = False

@lru_cache
def get_settings() -> Settings:  # lazy, one instance, and FastAPI can override it in tests
    return Settings()
```

```typescript
// db.ts -- the ES module is the singleton
import { PrismaClient } from "@prisma/client";

const globalForPrisma = globalThis as unknown as { prisma?: PrismaClient };
// The globalThis guard keeps one client across Next.js dev hot reloads.
export const prisma = globalForPrisma.prisma ?? new PrismaClient();
if (process.env.NODE_ENV !== "production") globalForPrisma.prisma = prisma;
```

Bad: the `__new__` override or metaclass singleton.

```python
class Config:  # bad: hidden global state, impossible to reset between tests
    _instance = None
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance
```

Why it is bad: every `Config()` call looks like a fresh object but is not, tests leak state into
each other, and the dependency is invisible in signatures. See `anti-patterns.md`, singleton abuse.

**In the wild.** Python modules, `logging.getLogger(name)` (one logger per name), `None`/`True`/`False`,
the Prisma client guard above, `functools.cache` on a zero-argument factory.

---

Sources:
- https://docs.python.org/3/library/dataclasses.html#dataclasses.replace
- https://docs.python.org/3/library/copy.html
- https://docs.python.org/3/library/functools.html#functools.lru_cache
- https://developer.mozilla.org/en-US/docs/Web/API/Window/structuredClone
- https://docs.sqlalchemy.org/en/20/core/selectable.html#sqlalchemy.sql.expression.Select
- https://docs.pydantic.dev/latest/concepts/pydantic_settings/
- https://www.prisma.io/docs/orm/more/help-and-troubleshooting/nextjs-help
- https://www.typescriptlang.org/docs/handbook/release-notes/typescript-4-9.html (satisfies)
