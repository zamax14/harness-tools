# Enterprise and modern application patterns

Patterns for application structure: data access, transactions, wiring, error values, messaging,
extensibility. Most come from Fowler's *Patterns of Enterprise Application Architecture* and
*Architecture Patterns with Python* (Percival and Gregory). Your ORM or framework usually
already implements half of each one; build on that instead of wrapping it.

---

## Repository

**Intent.** A collection-like interface over persistence (`add`, `get`, `list`) so domain code
does not see SQL or ORM sessions.

**Use when.** The domain logic is rich enough to unit test without a database, or you really have
two stores (SQL plus a cache, or SQL now and an API later).

**Skip when.** CRUD apps where the handler maps a request to a query. SQLAlchemy `Session` and
Prisma Client are already repositories; a `UserRepository` with `get_by_id` that just calls
`session.get(User, id)` is a pass-through layer. Simpler form first: plain query functions in
one module (`queries.py`) that take a session.

```python
from typing import Protocol
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.models import Order

class OrderRepo(Protocol):
    def add(self, order: Order) -> None: ...
    def get(self, order_id: int) -> Order | None: ...
    def open_for(self, customer_id: int) -> list[Order]: ...

class SqlOrderRepo:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, order: Order) -> None:
        self.session.add(order)          # no commit here: the unit of work owns commits

    def get(self, order_id: int) -> Order | None:
        return self.session.get(Order, order_id)

    def open_for(self, customer_id: int) -> list[Order]:
        stmt = select(Order).where(Order.customer_id == customer_id, Order.status == "open")
        return list(self.session.scalars(stmt))

class FakeOrderRepo:                     # for unit tests of the service layer
    def __init__(self) -> None:
        self.rows: dict[int, Order] = {}
    def add(self, order: Order) -> None: self.rows[order.id] = order
    def get(self, order_id: int) -> Order | None: return self.rows.get(order_id)
    def open_for(self, customer_id: int) -> list[Order]:
        return [o for o in self.rows.values() if o.customer_id == customer_id and o.status == "open"]
```

```typescript
import type { PrismaClient, Order } from "@prisma/client";

export const orderQueries = (db: PrismaClient) => ({
  openFor: (customerId: number): Promise<Order[]> =>
    db.order.findMany({ where: { customerId, status: "open" }, orderBy: { createdAt: "desc" } }),
});
```

Rules: repositories never commit; return domain objects, not raw rows or ORM `Result`s; one
repository per aggregate root, not per table.

**In the wild.** Spring Data repositories, Django model managers (`Order.objects`), Prisma model
delegates (`db.order`), SQLAlchemy `Session` itself.

---

## Unit of Work

**Intent.** Track every change made during a business operation and commit or roll back them
together, once.

**Use when.** One operation writes several rows or aggregates that must succeed or fail together.

**Skip when.** You use SQLAlchemy or an ORM with transactions: the Session already is the unit of
work (SQLAlchemy docs say so: pending changes flush on commit "known as the unit of work
pattern"). Simpler form first: `with Session(engine) as s, s.begin():` at the boundary. Write your
own UoW class only to bundle several repositories for a fakeable service layer.

```python
from sqlalchemy.orm import sessionmaker

SessionLocal = sessionmaker(engine, expire_on_commit=False)

def transfer(src_id: int, dst_id: int, amount: int) -> None:
    with SessionLocal.begin() as session:   # commit on success, rollback on exception, close
        src = session.get(Account, src_id, with_for_update=True)
        dst = session.get(Account, dst_id, with_for_update=True)
        if src is None or dst is None:
            raise LookupError("account not found")
        if src.balance < amount:
            raise ValueError("insufficient funds")
        src.balance -= amount
        dst.balance += amount
```

```typescript
// Prisma interactive transaction: everything inside commits or rolls back together.
await prisma.$transaction(async (tx) => {
  const src = await tx.account.update({ where: { id: srcId }, data: { balance: { decrement: amount } } });
  if (src.balance < 0) throw new Error("insufficient funds"); // throwing rolls back
  await tx.account.update({ where: { id: dstId }, data: { balance: { increment: amount } } });
});
```

Pitfalls: committing inside repositories or helpers (breaks atomicity); one session shared across
threads or concurrent tasks (Session is not thread-safe; use one per request or task); doing
network calls inside an open transaction (holds locks; use an outbox, see `resilience.md`).

**In the wild.** SQLAlchemy `Session`, Django `transaction.atomic()`, Prisma `$transaction`,
Entity Framework `DbContext`, Hibernate `Session`.

---

## Service Layer

**Intent.** One function per use case (`place_order`, `cancel_subscription`) that orchestrates
repositories, domain rules and side effects, independent of HTTP or CLI.

**Use when.** The same use case is called from more than one entry point (API, CLI, worker,
MCP tool), or handlers have grown business logic you want to test without HTTP.

**Skip when.** A handler is a thin query. Do not create `UserService` classes with one method
per CRUD verb that forward to the ORM. Simpler form first: functions in `services.py` taking
their dependencies as arguments.

```python
# services.py -- no FastAPI imports here
def place_order(session: Session, customer_id: int, items: list[LineIn]) -> Order:
    if not items:
        raise ValueError("order needs at least one item")
    order = Order(customer_id=customer_id, status="open",
                  lines=[Line(sku=i.sku, qty=i.qty) for i in items])
    session.add(order)
    return order

# api.py -- the adapter: parse, call, map errors to HTTP
@router.post("/orders", status_code=201)
def create_order(body: OrderIn, session: SessionDep) -> OrderOut:
    try:
        order = place_order(session, body.customer_id, body.items)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return OrderOut.model_validate(order, from_attributes=True)
```

```typescript
// Next.js: the use case is a plain function; the Server Action and route handler both call it.
export async function placeOrder(db: PrismaClient, input: OrderInput) {
  const data = OrderInput.parse(input); // Zod at the boundary
  return db.order.create({ data: { customerId: data.customerId, lines: { create: data.items } } });
}
```

**In the wild.** Django "services" modules, NestJS providers, the *Architecture Patterns with
Python* service layer, tRPC procedures calling domain functions.

---

## Dependency Injection

**Intent.** Give a component its collaborators from the outside instead of having it construct
or import them.

**Use when.** Always, in its simple form: constructor or function parameters. It is what makes
code testable without patching.

**Skip when.** You are about to add a DI container framework to a small app. Simpler form first:
pass arguments, and wire everything in one composition root (`main.py`, `app.ts`). In FastAPI,
`Depends` is the container; in React, Context is.

```python
from typing import Annotated
from collections.abc import Iterator
from fastapi import Depends, FastAPI
from sqlalchemy.orm import Session

def get_session() -> Iterator[Session]:
    with SessionLocal() as session, session.begin():  # yield dependency: setup and teardown
        yield session

SessionDep = Annotated[Session, Depends(get_session)]

@app.get("/orders/{order_id}")
def read_order(order_id: int, session: SessionDep) -> OrderOut: ...

# Tests swap the dependency, no monkeypatching:
app.dependency_overrides[get_session] = lambda: test_session
```

```typescript
// Constructor injection plus a composition root. No container needed.
export class Mailer {
  constructor(private readonly send: (to: string, html: string) => Promise<void>) {}
  welcome(to: string) { return this.send(to, "<h1>Welcome</h1>"); }
}

// app.ts (composition root)
const mailer = new Mailer(resendSend);
// test
const sent: string[] = [];
const testMailer = new Mailer(async (to) => { sent.push(to); });
```

Pitfalls: service locator (`container.get("db")` inside business code) hides dependencies again;
patching imports with `unittest.mock.patch("module.thing")` in every test is a sign DI is missing.

**In the wild.** FastAPI `Depends`, pytest fixtures (DI by parameter name), NestJS and Angular
injectors, React Context, `dependency-injector` and `svcs` (Python), InversifyJS, tsyringe.

---

## Specification

**Intent.** Encapsulate a business rule as a composable predicate (`and`, `or`, `not`), usable
both in memory and as a query filter.

**Use when.** The same rule ("active premium customer in region X") is needed in several queries
and in validation, and rules combine dynamically (user-built filters).

**Skip when.** A rule is used once. Simpler form first: a named function returning a SQLAlchemy
expression; SQLAlchemy clauses already compose with `and_`, `or_`, `~`.

```python
from sqlalchemy import ColumnElement, and_, select

def is_active() -> ColumnElement[bool]:
    return Customer.deleted_at.is_(None)

def is_premium() -> ColumnElement[bool]:
    return Customer.plan.in_(("pro", "enterprise"))

def in_region(code: str) -> ColumnElement[bool]:
    return Customer.region == code

stmt = select(Customer).where(and_(is_active(), is_premium(), in_region("MX")))
```

```typescript
type Spec<T> = (x: T) => boolean;
const and = <T>(...s: Spec<T>[]): Spec<T> => (x) => s.every((f) => f(x));
const not = <T>(s: Spec<T>): Spec<T> => (x) => !s(x);

const isPremium: Spec<Customer> = (c) => c.plan === "pro" || c.plan === "enterprise";
const eligible = and(isPremium, not((c: Customer) => c.suspended));
customers.filter(eligible);
```

**In the wild.** SQLAlchemy and Prisma `where` objects, Django `Q` objects (`Q(a) & ~Q(b)`),
Polars expressions in `filter`, Zod `.refine()` predicates, Spring Data JPA `Specification`.

---

## Result / Either type

**Intent.** Return success or failure as a value, so expected failures show up in the type and
callers must handle them.

**Use when.** Failures are expected and part of the domain (validation, "not found", payment
declined), especially in TypeScript where thrown errors are untyped (`unknown`).

**Skip when.** Errors are exceptional (bugs, broken invariants, infrastructure down): raise.
Python is exception-first; a full monadic library fights the ecosystem. Simpler form first in
Python: a small union of dataclasses plus `match`. In TS, a discriminated union or `neverthrow`.

```python
from dataclasses import dataclass

@dataclass(frozen=True, slots=True)
class Ok[T]:
    value: T

@dataclass(frozen=True, slots=True)
class Err[E]:
    error: E

type Result[T, E] = Ok[T] | Err[E]

def parse_age(raw: str) -> Result[int, str]:
    if not raw.isdigit():
        return Err(f"not a number: {raw!r}")
    age = int(raw)
    return Ok(age) if 0 <= age <= 150 else Err("out of range")

match parse_age("42"):
    case Ok(value):
        print(value)
    case Err(error):
        print("invalid:", error)
```

```typescript
import { ok, err, Result, ResultAsync } from "neverthrow";

const parseAge = (raw: string): Result<number, "nan" | "range"> => {
  const n = Number(raw);
  if (!Number.isInteger(n)) return err("nan");
  return n >= 0 && n <= 150 ? ok(n) : err("range");
};

const user = ResultAsync.fromPromise(fetchUser(id), (e) => ({ kind: "network", cause: e }) as const);
const msg = parseAge("42").map((n) => n + 1).match((n) => `age ${n}`, (e) => `invalid: ${e}`);
```

Pitfalls: wrapping every function in Result (noise; keep it to domain-level failures); mixing
Result and throwing for the same failure; Zod already gives you this: `schema.safeParse(x)`
returns `{ success: true, data } | { success: false, error }`.

**In the wild.** Rust `Result`, Zod `safeParse`, `neverthrow`, Effect (`Effect<A, E, R>`),
pydantic `TypeAdapter.validate_python` (raises, by contrast), Go `(value, err)` returns.

---

## Null Object

**Intent.** Replace `None` checks with an object that implements the interface and does nothing.

**Use when.** An optional collaborator (logger, metrics, cache, tracer) is checked for `None`
in many places.

**Skip when.** Absence means something the caller must handle (a missing user): return
`None`/`undefined` and let the type checker force the check. Null objects that silently swallow
real work hide bugs.

```python
import logging
logger = logging.getLogger("lib")
logger.addHandler(logging.NullHandler())   # stdlib null object: libraries log, apps decide

from contextlib import nullcontext
lock = threading.Lock() if threaded else nullcontext()
with lock:                                 # same code path with or without locking
    ...
```

```typescript
interface Metrics { count(name: string, n?: number): void }
export const noopMetrics: Metrics = { count: () => {} };

export function makeImporter(metrics: Metrics = noopMetrics) { /* never checks for undefined */ }
```

**In the wild.** `logging.NullHandler`, `contextlib.nullcontext`, `os.devnull`, OpenTelemetry's
no-op tracer when no SDK is configured, `AbortSignal` that never aborts.

---

## CQRS (light)

**Intent.** Separate the code paths that change state (commands) from those that read it
(queries), so each can be shaped for its job.

**Use when.** Reads and writes have different shapes: writes go through domain rules on
normalized tables, reads need joined, denormalized views (dashboards, list pages). The light form:
same database, separate functions and models.

**Skip when.** Simple CRUD. Never start with separate read and write databases plus event
sourcing; that is a distributed system with eventual consistency. Simpler form first: read
endpoints that query directly into response DTOs, and write endpoints that go through the service
layer.

```python
# Write side: domain objects, rules, unit of work.
def rename_project(session: Session, project_id: int, name: str) -> None:
    project = session.get(Project, project_id)
    if project is None:
        raise LookupError(f"project {project_id} not found")
    project.rename(name)                       # domain rule lives on the entity

# Read side: straight to the response shape; no ORM entities, no rules.
def project_list(session: Session, owner_id: int) -> list[ProjectRow]:
    stmt = (select(Project.id, Project.name, func.count(Task.id).label("open_tasks"))
            .join(Task, isouter=True).where(Project.owner_id == owner_id).group_by(Project.id))
    return [ProjectRow.model_validate(r, from_attributes=True) for r in session.execute(stmt)]
```

```typescript
// TanStack Query mirrors CQRS on the client: queries read, mutations write and invalidate.
const projects = useQuery({ queryKey: ["projects", ownerId], queryFn: () => api.listProjects(ownerId) });
const rename = useMutation({
  mutationFn: api.renameProject,
  onSuccess: () => qc.invalidateQueries({ queryKey: ["projects"] }),
});
```

**In the wild.** TanStack Query queries vs mutations, GraphQL queries vs mutations, materialized
views for reads, Axon/EventStore (full CQRS plus event sourcing).

---

Sources:
- https://docs.sqlalchemy.org/en/20/orm/session_basics.html
- https://docs.sqlalchemy.org/en/20/orm/session_transaction.html
- https://fastapi.tiangolo.com/tutorial/dependencies/
- https://fastapi.tiangolo.com/advanced/testing-dependencies/
- https://www.prisma.io/docs/orm/prisma-client/queries/transactions
- https://github.com/supermacro/neverthrow
- https://zod.dev/basics (safeParse)
- https://docs.python.org/3/library/contextlib.html#contextlib.nullcontext
- https://martinfowler.com/eaaCatalog/
- https://www.cosmicpython.com/book/preface.html
- https://martinfowler.com/bliki/CQRS.html
