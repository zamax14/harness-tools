# Pattern anti-patterns and design debates

Patterns fail in two directions: too little structure (god objects, globals everywhere) and too
much (interfaces for everything, layers that forward calls). This file is the checklist for both,
with the signal that gives each one away and the fix.

---

## God object

**What it is.** One class or module that knows and does everything: `AppManager`, `utils.py`
with 3,000 lines, a `Service` class with 40 methods touching unrelated tables.

**Signals.**
- The file is the top hit in `git log --format= --name-only | sort | uniq -c | sort -rn` (most
  changed), and most merge conflicts happen there.
- Methods share few or no fields (low cohesion): half use `self.db`, half use `self.http`.
- Tests for it need a dozen mocks to construct.
- Its name is generic: `Manager`, `Helper`, `Handler`, `Processor`, `Utils`, `Common`.

```python
# Bad: one class, many reasons to change.
class OrderManager:
    def create_order(self, *args): ...
    def send_confirmation_email(self, *args): ...
    def generate_invoice_pdf(self, *args): ...
    def sync_to_erp(self, *args): ...
    def compute_tax(self, *args): ...
```

**Fix.** Split by reason to change, not by layer. Move each cohesive group into its own module
of functions (`tax.py`, `invoices.py`, `notifications.py`). Extract along the seams the tests
already reveal (the mocks each test needs). Do it incrementally: move one function, keep a
re-export, update callers, delete the re-export.

---

## Anemic domain model (the debate)

**The claim (Fowler, 2003).** Domain objects that are only data bags (getters and setters), with
all behavior in service classes, are procedural code dressed as objects: you pay the ORM mapping
cost without getting encapsulation. Invariants ("an order total is never negative", "a shipped
order cannot change lines") get re-checked, or forgotten, in every service.

**The counterpoint.** In Python and TypeScript, data plus functions is idiomatic and often
better: pydantic models and TS types as plain data, pure functions over them, easy to serialize,
test and reason about. Functional-core / imperative-shell designs are deliberately "anemic" and
work well. CRUD apps have little behavior to put on the entity anyway.

**Practical rule.**
- Put an invariant where it cannot be bypassed. If several services mutate the same field and
  must respect the same rule, move the rule onto the entity (a method) or into a single function
  that owns the mutation. That is the real fix, whichever side of the debate you are on.
- Validation of shape belongs in the boundary model (pydantic, Zod). Business invariants belong
  next to the state they protect.
- Do not add methods to entities just to avoid being "anemic". Add them when a rule is duplicated.

```python
# Rule scattered across services (the actual problem):
def add_line(order, line):
    if order.status == "shipped": raise ValueError("shipped")   # repeated in 4 places
    order.lines.append(line)

# Rule owned by the state it protects:
@dataclass
class Order:
    status: str
    lines: list[Line]

    def add_line(self, line: Line) -> None:
        if self.status == "shipped":
            raise ValueError("cannot modify a shipped order")
        self.lines.append(line)
```

---

## Singleton abuse

**What it is.** Using singletons (or module globals that are mutated) as a convenient way to reach
shared state from anywhere.

**Why it hurts.**
- Hidden dependencies: a function's signature says nothing about the database or config it uses.
- Tests leak state into each other and cannot run in parallel; order-dependent test failures.
- Import-time side effects: importing a module opens a connection or reads env vars, so tests
  and tooling (Alembic, pytest collection) trigger it.
- Multiple instances turn out to be needed later (two databases, per-tenant config).

**Fix.**
- Construct at startup in one composition root (FastAPI lifespan, `main()`), pass it down
  (dependency injection, see `enterprise.md`).
- If a global is unavoidable, make it lazy and resettable: `@lru_cache` on a factory
  (`get_settings.cache_clear()` in tests), FastAPI `dependency_overrides`.
- Read-only module-level constants are fine. Mutable module-level state is the smell.

```python
# Bad: connection made at import, impossible to swap.
engine = create_engine(os.environ["DATABASE_URL"])

# Good: created in the lifespan, stored on app state, injected.
@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.engine = create_async_engine(get_settings().database_url)
    yield
    await app.state.engine.dispose()
```

---

## Pattern-itis

**What it is.** Applying patterns because they exist, not because a problem asked for them.
The code reads like a pattern catalog: `AbstractPaymentStrategyFactory`, a Visitor for two node
types, a Builder for a three-field object, an Observer with one listener.

**Signals.**
- Pattern names in class names (`*Factory`, `*Strategy`, `*Visitor`, `*Manager`) where a
  function would do.
- Interfaces or abstract base classes with exactly one implementation and no test fake.
- To follow one feature you open six files that each forward the call one layer down.
- The pattern's "flexibility" has never been used (one strategy, one product, one handler).

```python
# Bad: four types for one behavior.
class DiscountStrategy(ABC):
    @abstractmethod
    def apply(self, price: float) -> float: ...

class TenPercentOff(DiscountStrategy):
    def apply(self, price: float) -> float: return price * 0.9

class DiscountStrategyFactory:
    def create(self, kind: str) -> DiscountStrategy: return TenPercentOff()

class PriceCalculator:
    def __init__(self, factory: DiscountStrategyFactory): self.s = factory.create("ten")
    def total(self, price: float) -> float: return self.s.apply(price)

# Good: the same behavior.
def total(price: float, discount: float = 0.10) -> float:
    return price * (1 - discount)
```

**Fix.** Inline the pattern until a second real variant appears. Name things after the domain
(`pricing.py`), not after the pattern.

---

## Premature abstraction

**What it is.** Generalizing before you have enough examples to know what varies. Usually a
wrapper "in case we switch" (vendor, database, framework) or a shared helper extracted after the
first duplicate.

**Why it hurts.** A wrong abstraction costs more than duplication: every new case bends the
abstraction with flags and parameters until nobody can change it ("prefer duplication over the
wrong abstraction", Sandi Metz). Wrappers around an SDK hide its features (streaming, retries,
types) and must be updated with every SDK release.

**Rules.**
- Rule of three: duplicate once, abstract on the third occurrence, when the variation is visible.
- Wrap a third-party API only for a reason you can name today: a test fake you actually use,
  two implementations that exist now, or translating its errors and types at a boundary.
- A boolean parameter that switches behavior (`process(data, legacy=True)`) means two functions
  were merged; split them.
- If an abstraction now has more parameters than call sites, inline it back into the callers,
  then re-extract what is truly common.

```typescript
// Bad: a "generic" fetch helper after two uses, now growing flags.
async function apiCall(path: string, opts?: { raw?: boolean; noAuth?: boolean; retry?: number; v2?: boolean }) { /* ... */ }

// Good: two small explicit functions; extract the shared part when a third caller shows what it is.
const getUser = (id: string) => http.get(`/users/${id}`).json<User>();
const uploadAvatar = (id: string, f: Blob) => http.put(`/users/${id}/avatar`, { body: f });
```

---

## Other smells worth naming

| Smell | Signal | Fix |
| --- | --- | --- |
| Service locator | `container.get("db")` inside business code | Constructor/function parameters |
| Pass-through layer | `UserService.get()` returns `UserRepo.get()` unchanged | Delete the layer; call the lower one |
| Leaky repository | Repository returns ORM `Query`/`Select` or takes SQL strings | Return domain objects; accept domain arguments |
| Event soup | Five events chained to do one synchronous operation | Call functions directly; events for real fan-out |
| Inheritance for reuse | `class Admin(User, Loggable, Cacheable)` | Composition; mixins only for framework hooks |
| Boolean-trap API | `send(msg, True, False)` | Keyword-only args (`*,`), enums, or two functions |
| Stringly typed state | `status == "shiped"` typo compiles | `StrEnum` / TS literal union |
| Distributed monolith | Microservices that must deploy together, sync calls in chains | Merge services, or make calls async with an outbox |

---

## Review checklist

Before adding a pattern, answer in one line each:
1. What concrete problem in this code does it solve today?
2. What is the simpler alternative (function, dict, Protocol, module, kwargs), and why does it fail here?
3. How many implementations or call sites exist now, not later?
4. Can a newcomer follow one request end to end in three files or fewer?
5. Does the test suite get simpler (fewer mocks) or harder?

If 2 has no answer, use the simpler alternative.

---

Sources:
- https://martinfowler.com/bliki/AnemicDomainModel.html
- https://sandimetz.com/blog/2016/1/20/the-wrong-abstraction
- https://martinfowler.com/articles/injection.html (service locator vs DI)
- https://martinfowler.com/bliki/BeckDesignRules.html
- https://fastapi.tiangolo.com/advanced/events/ (lifespan)
- https://fastapi.tiangolo.com/advanced/testing-dependencies/
- https://docs.python.org/3/library/functools.html#functools.lru_cache
