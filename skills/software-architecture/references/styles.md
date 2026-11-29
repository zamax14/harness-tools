# Layered, hexagonal, clean architecture and the dependency rule

All three styles share one idea: business rules sit at the center and do not know about delivery
mechanisms (HTTP, CLI), storage, or frameworks. They differ in how many named layers they prescribe.

## The dependency rule

Source code dependencies point only inward, toward higher-level policy (Robert C. Martin, The Clean
Architecture, 2012). Nothing in an inner circle names anything in an outer circle: no imports, no
framework types, no ORM classes, no HTTP request objects.

```
  adapters (FastAPI routes, SQLAlchemy repos, httpx clients, CLI, React UI)
     |  depend on
     v
  application (use cases / services: orchestrate, own transactions)
     |  depend on
     v
  domain (entities, value objects, domain services, port Protocols)
```

When the domain needs something from outside (persist, send, ask the clock), it declares a port
(Protocol/interface) and an outer adapter implements it. Control flows outward at runtime; source
dependencies still point inward - that is dependency inversion.

## Layered architecture

Classic: presentation -> application -> domain -> infrastructure, each layer calling only the one below.

- Strict layering (no skipping) adds pass-through code; relaxed layering (presentation may read via
  infrastructure queries) is usually fine for reads.
- Weakness: domain depends on infrastructure (it's "below"), so tests need a DB. Fix by inverting that one
  edge - which turns it into hexagonal.
- Good fit: CRUD apps where the "domain" is mostly validation.

Minimal FastAPI layered-by-feature slice:

```python
# app/todos/models.py  (SQLAlchemy 2.0)
class Todo(Base):
    __tablename__ = "todos"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    done: Mapped[bool] = mapped_column(default=False)

# app/todos/service.py
def list_open(session: Session) -> Sequence[Todo]:
    return session.scalars(select(Todo).where(Todo.done.is_(False)).order_by(Todo.id)).all()

# app/todos/routes.py
router = APIRouter(prefix="/todos", tags=["todos"])

@router.get("/open", response_model=list[TodoOut])
def open_todos(session: SessionDep) -> Sequence[Todo]:
    return service.list_open(session)
```

That is enough for CRUD. Do not add ports for it.

## Hexagonal (ports and adapters) - Alistair Cockburn, 2005

The application is a hexagon with ports on its edges:
- Driving (primary) ports: what the app offers - use-case functions called by HTTP routes, CLI, tests.
- Driven (secondary) ports: what the app needs - repository, payment gateway, mailer, clock.
- Adapters translate between a port and a technology.

The test suite is just another driving adapter; an in-memory fake is just another driven adapter.

```python
# billing/domain.py - pure
@dataclass(frozen=True, slots=True)
class Money:
    cents: int
    currency: str

@dataclass
class Invoice:
    id: UUID
    customer_id: UUID
    lines: list[Money]
    paid: bool = False

    def total(self) -> Money:
        cur = self.lines[0].currency
        return Money(sum(l.cents for l in self.lines), cur)

    def mark_paid(self) -> None:
        if self.paid:
            raise AlreadyPaid(self.id)
        self.paid = True

# billing/ports.py - owned by the core
class Invoices(Protocol):
    def get(self, invoice_id: UUID) -> Invoice: ...
    def save(self, invoice: Invoice) -> None: ...

class PaymentGateway(Protocol):
    def charge(self, customer_id: UUID, amount: Money, idempotency_key: str) -> str: ...

# billing/use_cases.py - application layer
def pay_invoice(invoice_id: UUID, invoices: Invoices, gateway: PaymentGateway) -> str:
    invoice = invoices.get(invoice_id)
    charge_id = gateway.charge(invoice.customer_id, invoice.total(), idempotency_key=str(invoice.id))
    invoice.mark_paid()
    invoices.save(invoice)
    return charge_id

# billing/adapters/sql.py - driven adapter
class SqlInvoices:
    def __init__(self, session: Session) -> None:
        self.session = session
    def get(self, invoice_id: UUID) -> Invoice:
        row = self.session.get(InvoiceRow, invoice_id)
        if row is None:
            raise InvoiceNotFound(invoice_id)
        return row.to_domain()
    def save(self, invoice: Invoice) -> None:
        self.session.merge(InvoiceRow.from_domain(invoice))

# billing/adapters/http.py - driving adapter
@router.post("/invoices/{invoice_id}/pay")
def pay(invoice_id: UUID, session: SessionDep, gateway: GatewayDep) -> PaymentOut:
    with session.begin():
        charge_id = use_cases.pay_invoice(invoice_id, SqlInvoices(session), gateway)
    return PaymentOut(charge_id=charge_id)
```

Test of the core with fakes - no DB, no network:

```python
class FakeInvoices(dict):
    def get(self, invoice_id): return self[invoice_id]
    def save(self, invoice): self[invoice.id] = invoice

class FakeGateway:
    def __init__(self): self.calls = []
    def charge(self, customer_id, amount, idempotency_key):
        self.calls.append((customer_id, amount, idempotency_key)); return "ch_1"

def test_pay_invoice_marks_paid():
    inv = Invoice(uuid4(), uuid4(), [Money(500, "MXN")])
    repo, gw = FakeInvoices({inv.id: inv}), FakeGateway()
    assert pay_invoice(inv.id, repo, gw) == "ch_1"
    assert repo[inv.id].paid
```

Pragmatic shortcuts that are fine:
- Mapping ORM <-> domain costs code. If the domain is thin, use SQLAlchemy models as entities
  (imperative mapping `registry.map_imperatively` keeps domain classes free of ORM base classes if you
  want the separation without duplicate classes).
- Reads (queries for screens/reports) may bypass the domain and hit the DB directly with `select()`
  into DTOs - the domain model exists to protect writes.

TypeScript (Node service) version of a port:

```ts
// billing/ports.ts
export interface Invoices {
  get(id: string): Promise<Invoice>;
  save(invoice: Invoice): Promise<void>;
}
// billing/adapters/prisma-invoices.ts
export const prismaInvoices = (db: PrismaClient): Invoices => ({
  async get(id) { return toDomain(await db.invoice.findUniqueOrThrow({ where: { id }, include: { lines: true } })); },
  async save(inv) { await db.invoice.update({ where: { id: inv.id }, data: { paid: inv.paid } }); },
});
```

## Clean architecture (Martin, 2012)

Four circles: Entities -> Use Cases -> Interface Adapters (controllers, presenters, gateways) ->
Frameworks & Drivers. Adds explicit input/output boundaries and presenters.

Use the dependency rule; skip the ceremony unless the domain is large:
- One use case per class with `execute()`, request/response models, presenters and interactors triple
  the file count. In Python/TS, a use case is a function; its input is a typed dataclass/pydantic
  model; its output is a return value.
- "Screaming architecture": top-level folders name the domain (`billing`, `shipping`), not the framework.

## Onion architecture (Palermo, 2008)

Same concentric idea with domain model at the center, domain services, application services, then
infrastructure/UI/tests outside. Treat hexagonal/onion/clean as one family.

## Frontend note (React/Next)

The dependency rule still applies, lighter:
- Pure domain logic in plain `.ts` modules (`lib/pricing.ts`), no React imports, unit-tested with Vitest.
- Data access in one place per feature (TanStack Query hooks or Server Component loaders calling a typed
  API client); components don't call `fetch` ad hoc.
- UI components depend on hooks/props, never on the API client directly.
- Feature folders (`features/cart/{components,hooks,api.ts,model.ts}`), shared primitives in `components/ui`.

## Comparison

| Aspect | Layered | Hexagonal | Clean |
|---|---|---|---|
| Domain depends on DB? | Yes (unless inverted) | No | No |
| Test core without I/O | Hard | Easy | Easy |
| Files per feature (typical) | 3 | 5-7 | 8+ |
| Best for | CRUD | Most services with logic | Large domains, long-lived systems |

Sources:
- https://blog.cleancoder.com/uncle-bob/2012/08/13/the-clean-architecture.html
- https://alistair.cockburn.us/hexagonal-architecture/
- https://jeffreypalermo.com/2008/07/the-onion-architecture-part-1/
- https://martinfowler.com/bliki/PresentationDomainDataLayering.html
- https://docs.sqlalchemy.org/en/20/orm/mapping_styles.html#imperative-mapping
- https://fastapi.tiangolo.com/tutorial/bigger-applications/
