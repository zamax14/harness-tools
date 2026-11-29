# DDD-lite: the parts of Domain-Driven Design worth using by default

Full DDD (Evans, 2003; Vernon, 2013) is a large toolkit. For most services, use these pieces and skip
the rest until the domain demands them.

| Use by default | Use when the domain is complex | Usually skip |
|---|---|---|
| Ubiquitous language | Aggregates with explicit invariants | Event sourcing |
| Value objects | Domain events | Full CQRS with separate stores |
| Entities with behavior | Anti-corruption layer | Generic `Repository[T]` base classes |
| Bounded contexts as modules | Context map | Domain service classes for every verb |

## Ubiquitous language

- Use the exact words domain experts use in code, DB, API and UI: if they say "folio", the class is
  `Folio`, not `DocumentNumber`.
- The same word can mean different things in different contexts ("Account" in billing vs auth) - that is
  a bounded-context boundary, not a naming conflict to resolve globally.
- Keep a glossary (`docs/glossary.md`) with term, definition, context, and what it is NOT.

## Value objects

Immutable, compared by value, self-validating, no identity. Model every domain primitive that has rules.

```python
from dataclasses import dataclass
from decimal import Decimal

@dataclass(frozen=True, slots=True)
class Money:
    amount: Decimal
    currency: str

    def __post_init__(self) -> None:
        if self.amount.as_tuple().exponent < -2:
            raise ValueError("at most 2 decimals")
        if len(self.currency) != 3:
            raise ValueError(f"bad currency {self.currency!r}")

    def __add__(self, other: "Money") -> "Money":
        if other.currency != self.currency:
            raise ValueError("currency mismatch")
        return Money(self.amount + other.amount, self.currency)
```

Pydantic version when the value crosses API boundaries:

```python
from typing import Annotated
from pydantic import AfterValidator, BaseModel, ConfigDict

def _rfc(v: str) -> str:
    v = v.strip().upper()
    if len(v) not in (12, 13):
        raise ValueError("RFC must have 12 or 13 characters")
    return v

Rfc = Annotated[str, AfterValidator(_rfc)]

class Taxpayer(BaseModel):
    model_config = ConfigDict(frozen=True)
    rfc: Rfc
    name: str
```

TypeScript - branded types + a smart constructor:

```ts
type Brand<T, B extends string> = T & { readonly __brand: B };
export type Email = Brand<string, "Email">;

export function parseEmail(raw: string): Email {
  const v = raw.trim().toLowerCase();
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(v)) throw new Error(`invalid email: ${raw}`);
  return v as Email;
}
// Zod 4 equivalent: const Email = z.email().brand<"Email">();
```

## Entities

Have identity that persists across changes (an `id`), are mutable through methods that protect
invariants. Equality by id.

```python
@dataclass(eq=False)
class Order:
    id: UUID
    lines: list[OrderLine] = field(default_factory=list)
    status: OrderStatus = OrderStatus.DRAFT

    def add_line(self, sku: str, qty: int, price: Money) -> None:
        if self.status is not OrderStatus.DRAFT:
            raise OrderLocked(self.id)
        if qty <= 0:
            raise ValueError("qty must be positive")
        self.lines.append(OrderLine(sku, qty, price))

    def submit(self) -> None:
        if not self.lines:
            raise EmptyOrder(self.id)
        self.status = OrderStatus.SUBMITTED

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Order) and other.id == self.id

    def __hash__(self) -> int:
        return hash(self.id)
```

Anti-pattern - anemic model + service that pokes fields:

```python
def submit_order(order):
    if order.status == "draft" and len(order.lines) > 0:   # rule lives outside, duplicated elsewhere
        order.status = "submitted"
```

Generate IDs in the app (UUIDv7 is time-ordered and index-friendly: `uuid.uuid7()` in Python 3.14+,
`uuid6`/`uuid-utils` packages before that; `crypto.randomUUID()` gives v4 in JS) so entities have identity
before they are saved.

## Aggregates

A cluster of entities/value objects with one root that is the only entry point and the consistency
boundary: everything inside is consistent at the end of each transaction.

Rules (Vernon, Effective Aggregate Design):
1. Protect true invariants inside one aggregate boundary.
2. Design small aggregates (root + a few value objects is common).
3. Reference other aggregates by ID only, never by object.
4. Update other aggregates with eventual consistency (domain events), not in the same transaction.

```python
# Good: Order references Customer by id
@dataclass(eq=False)
class Order:
    id: UUID
    customer_id: UUID      # not customer: Customer
```

Sizing check: if two users editing different parts of an aggregate get concurrency conflicts, it is too
big. Use optimistic locking on the root (`version` column; SQLAlchemy `version_id_col` in
`__mapper_args__`; Prisma: `where: { id, version }` + increment).

## Repositories

One repository per aggregate root, collection-like: `get(id)`, `add(agg)`, maybe a few domain-specific
finders. It loads and saves *whole aggregates*.

- Don't create a repository for every table or a generic `BaseRepository[T]` with 20 methods.
- Queries for screens/reports skip the repository and use read-side queries returning DTOs.
- Unit of work = the SQLAlchemy `Session` (`with session.begin():`) or a Prisma `$transaction`; don't
  re-implement it.
- If the app is CRUD-thin, skip repositories and use the ORM directly in service functions.

## Domain services

Operations that don't belong to one entity (e.g. transfer between two accounts, pricing using several
aggregates). In Python/TS these are plain functions in the domain module, not `XxxService` classes with
injected everything.

## Bounded contexts

A bounded context is a boundary within which a model and its language are consistent. In code: a
top-level module (or service) with its own models.

- `Customer` in `sales` (leads, segments) and `Customer` in `billing` (tax ID, payment method) are
  different classes in different modules, linked by ID.
- Integration between contexts: published API (functions/HTTP), events, or an anti-corruption layer
  (ACL) that translates an external/legacy model into yours.

```python
# billing/acl/legacy_erp.py - translate the ERP's model at the edge
def to_invoice(erp_doc: dict) -> Invoice:
    return Invoice(
        id=UUID(erp_doc["GUID"]),
        customer_id=UUID(erp_doc["CLI_ID"]),
        lines=[Money(Decimal(l["IMP"]), erp_doc["MON"]) for l in erp_doc["PARTIDAS"]],
    )
```

Context map relationships to name explicitly: partnership, customer/supplier, conformist,
anti-corruption layer, open host service / published language, shared kernel (keep tiny), separate ways.

## Finding contexts and aggregates

- Event storming (Brandolini): list domain events ("Invoice issued", "Payment received") on a timeline
  with domain experts; clusters of events + commands + policies suggest contexts and aggregates.
- Look for language shifts, different owners/teams, different rates of change, different consistency
  needs.
- Core vs supporting vs generic subdomains: invest modeling effort in the core; buy or use libraries
  for generic ones (auth, email, payments).

## Pitfalls

- Using DDD tactical patterns on a CRUD app: thousands of lines of mapping with no invariants to protect.
- Huge aggregates loaded for every request.
- Leaking ORM models to the API: changes to the DB break clients. Map to response schemas.
- Domain events used as RPC ("please do X") - events state facts in past tense.

Sources:
- https://martinfowler.com/bliki/DomainDrivenDesign.html
- https://martinfowler.com/bliki/BoundedContext.html
- https://martinfowler.com/bliki/ValueObject.html
- https://martinfowler.com/bliki/DDD_Aggregate.html
- https://www.dddcommunity.org/library/vernon_2011/
- https://docs.pydantic.dev/latest/concepts/validators/
- https://docs.sqlalchemy.org/en/20/orm/versioning.html
- https://docs.python.org/3/library/uuid.html
- https://zod.dev/api
