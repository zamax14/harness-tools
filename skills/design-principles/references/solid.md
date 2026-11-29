# SOLID in Python and TypeScript

SOLID was written for class-heavy OO code. In Python and TypeScript most of it is achieved with
functions, structural types (`typing.Protocol`, TS interfaces) and modules. Apply each principle to
solve a concrete change problem; do not retrofit it onto code that has no such problem.

## S - Single Responsibility Principle

"A module should be responsible to one, and only one, actor" (Robert C. Martin, 2017 restatement).
A reason to change = a person or team that asks for changes. Report formatting (asked by finance) and
persistence (asked by the DBA/infra) are two actors.

Bad - one class changes for three different reasons:

```python
class InvoiceService:
    def __init__(self, db_url: str) -> None:
        self.engine = create_engine(db_url)

    def process(self, invoice_id: int) -> str:
        with Session(self.engine) as s:                      # persistence
            inv = s.get(Invoice, invoice_id)
        total = sum(l.qty * l.price for l in inv.lines)       # business rule
        total *= Decimal("1.16")                              # tax rule
        return f"<h1>Invoice {inv.id}</h1><p>{total}</p>"     # presentation
```

Good - one module per actor, wired together by a thin function:

```python
# domain/pricing.py - pure, changes when pricing rules change
TAX_RATE = Decimal("0.16")

def invoice_total(lines: Sequence[Line]) -> Decimal:
    subtotal = sum((l.qty * l.price for l in lines), Decimal(0))
    return subtotal * (1 + TAX_RATE)

# adapters/render.py - changes when the layout changes
def render_invoice_html(invoice_id: int, total: Decimal) -> str:
    return f"<h1>Invoice {invoice_id}</h1><p>{total:.2f}</p>"

# app/invoices.py - orchestration only
def invoice_page(repo: InvoiceRepo, invoice_id: int) -> str:
    inv = repo.get(invoice_id)
    return render_invoice_html(inv.id, invoice_total(inv.lines))
```

Pitfall: SRP is not "one function per class" or "classes must be tiny". Splitting a cohesive 200-line
module into ten files that always change together *lowers* cohesion. Split along actors, not along size.

## O - Open/Closed Principle

Open for extension, closed for modification: adding a new variant should not require editing a central
`if/elif` chain spread across the code. Only apply once variants actually exist (2+, with a third coming).

Bad - every new export format edits this function, and the same `match` is repeated elsewhere:

```python
def export(rows: list[dict], fmt: str) -> bytes:
    if fmt == "csv":
        ...
    elif fmt == "json":
        ...
    elif fmt == "parquet":
        ...
    raise ValueError(fmt)
```

Good - a registry of plain functions; adding a format is adding an entry:

```python
from collections.abc import Callable

Exporter = Callable[[list[dict]], bytes]

def to_csv(rows: list[dict]) -> bytes: ...
def to_json(rows: list[dict]) -> bytes: ...

EXPORTERS: dict[str, Exporter] = {"csv": to_csv, "json": to_json}

def export(rows: list[dict], fmt: str) -> bytes:
    try:
        return EXPORTERS[fmt](rows)
    except KeyError:
        raise ValueError(f"unknown format {fmt!r}; expected one of {sorted(EXPORTERS)}") from None
```

TypeScript, with exhaustiveness checking instead of a registry (good when the set is closed and owned
by you - the compiler then finds every place to update):

```ts
type Shape =
  | { kind: "circle"; r: number }
  | { kind: "rect"; w: number; h: number };

function area(s: Shape): number {
  switch (s.kind) {
    case "circle": return Math.PI * s.r ** 2;
    case "rect": return s.w * s.h;
    default: {
      const _exhaustive: never = s; // compile error when a new kind is added
      return _exhaustive;
    }
  }
}
```

Decision: closed set you own -> discriminated union + exhaustive `switch`/`match` (OCP is violated on
purpose, but the type checker makes it safe). Open set (plugins, user-supplied) -> registry/Protocol.

## L - Liskov Substitution Principle

Any subtype must be usable wherever the base type is expected without the caller knowing. Concretely a
subtype must not: strengthen preconditions (accept less), weaken postconditions (return less/other),
throw new exception types the caller does not expect, or break invariants of the base.

Bad - classic square/rectangle; `ReadOnlyList` that raises on `append`:

```python
class Rectangle:
    def __init__(self, w: float, h: float) -> None:
        self.w, self.h = w, h
    def set_width(self, w: float) -> None:
        self.w = w

class Square(Rectangle):
    def set_width(self, w: float) -> None:   # silently changes h too: breaks callers
        self.w = self.h = w

class FrozenCache(dict):
    def __setitem__(self, k, v):              # a dict that refuses writes is not a dict
        raise TypeError("frozen")
```

Good - model the shared capability, not the taxonomy; use immutable values:

```python
from dataclasses import dataclass
from typing import Protocol

class HasArea(Protocol):
    def area(self) -> float: ...

@dataclass(frozen=True, slots=True)
class Rect:
    w: float
    h: float
    def area(self) -> float:
        return self.w * self.h

@dataclass(frozen=True, slots=True)
class Square:
    side: float
    def area(self) -> float:
        return self.side ** 2

# For read-only mappings, use types.MappingProxyType or annotate as Mapping[K, V].
```

Checks: if an override starts with `raise NotImplementedError` or `if isinstance(self, ...)`, LSP is broken.
In TS, `strictFunctionTypes` catches parameter-variance errors for function types but NOT for method
syntax (methods are bivariant) - declare callbacks as properties (`onChange: (v: T) => void`) to get
the check.

## I - Interface Segregation Principle

Clients should not depend on methods they do not use. In Python/TS: accept the narrowest type that the
function needs.

Bad:

```python
def total_size(storage: S3Storage) -> int:        # needs only listing, but demands a full client
    return sum(o.size for o in storage.list_objects())
```

Good - accept a narrow Protocol (or `Iterable`) so any source and any test fake fits:

```python
class Lister(Protocol):
    def list_objects(self) -> Iterable[ObjectInfo]: ...

def total_size(storage: Lister) -> int:
    return sum(o.size for o in storage.list_objects())
```

```ts
// Accept the narrow shape, not the whole class.
function totalSize(storage: { listObjects(): Iterable<{ size: number }> }): number {
  let n = 0;
  for (const o of storage.listObjects()) n += o.size;
  return n;
}
```

Also applies to parameters: prefer `Iterable`/`Sequence`/`Mapping` over `list`/`dict` in argument
annotations, and return concrete types (`list[str]`). TS: prefer `readonly T[]` / `ReadonlyArray<T>`
for inputs.

## D - Dependency Inversion Principle

High-level policy should not import low-level details; both depend on an abstraction the *policy* owns.
In practice: the domain defines `class UserRepo(Protocol)`; the SQLAlchemy adapter implements it; the
composition root (FastAPI dependency, `main()`) wires them.

Bad - the use case reaches out to a concrete client and a global session:

```python
from app.db import SessionLocal          # global
import httpx

def register(email: str) -> None:
    with SessionLocal() as s:
        s.add(UserRow(email=email)); s.commit()
    httpx.post("https://mail.example.com/send", json={"to": email})
```

Good - dependencies passed in; the use case is testable with fakes:

```python
class Users(Protocol):
    def add(self, email: str) -> None: ...

class Mailer(Protocol):
    def send_welcome(self, email: str) -> None: ...

def register(email: str, users: Users, mailer: Mailer) -> None:
    users.add(email)
    mailer.send_welcome(email)

# test
class FakeUsers:
    def __init__(self) -> None: self.emails: list[str] = []
    def add(self, email: str) -> None: self.emails.append(email)
```

FastAPI composition root:

```python
from typing import Annotated
from fastapi import Depends

def get_users(session: Annotated[Session, Depends(get_session)]) -> Users:
    return SqlUsers(session)

@app.post("/users", status_code=201)
def create_user(body: NewUser, users: Annotated[Users, Depends(get_users)],
                mailer: Annotated[Mailer, Depends(get_mailer)]) -> None:
    register(body.email, users, mailer)
```

DIP pitfalls:
- An interface with one implementation and no fake is noise. Add the Protocol when the second
  implementation (often the test fake) appears.
- Do not use a DI container framework in Python/TS services by default; constructor/function parameters
  plus one composition root are enough. Reach for a container only with dozens of wired services.
- Put the Protocol next to its consumer (domain/application), not next to the implementation.

## Applying SOLID without over-engineering

| Signal you need it | Principle |
|---|---|
| Two teams keep editing the same file for unrelated reasons | SRP |
| Every new variant edits the same `if/elif` in several places | OCP |
| Overrides that raise, no-op, or type-check `self` | LSP |
| Tests need a 20-method mock to call one function | ISP |
| Unit tests require a database/network | DIP |

If none of these signals is present, leave the code alone.

Sources:
- https://blog.cleancoder.com/uncle-bob/2014/05/08/SingleReponsibilityPrinciple.html
- https://docs.python.org/3/library/typing.html#typing.Protocol
- https://docs.python.org/3/library/dataclasses.html
- https://www.typescriptlang.org/docs/handbook/2/narrowing.html#exhaustiveness-checking
- https://www.typescriptlang.org/tsconfig/#strictFunctionTypes
- https://fastapi.tiangolo.com/tutorial/dependencies/
