# Coupling, cohesion, separation of concerns, composition, Law of Demeter

Goal: things that change together live together (high cohesion); things that change independently can
change without touching each other (low coupling).

## Cohesion

A module is cohesive when its parts serve one purpose and are used together.
Strongest to weakest (Stevens/Myers/Constantine): functional > sequential > communicational >
procedural > temporal > logical > coincidental.

Smells of low cohesion:
- `utils.py`, `helpers.ts`, `common/`, `misc` - coincidental cohesion. Move each function next to its
  only caller, or into a module named after the concept (`money.py`, `dates.ts`).
- A class whose methods split into two groups that each use a disjoint half of the fields: two classes.
- Files organized by technical kind (`models/`, `services/`, `controllers/`) where one feature change
  touches all folders. Prefer feature folders (`billing/`, `users/`) each with its own model/service/routes.

## Coupling

Kinds, worst first:
- Content: reaching into another module's private state (`obj._cache`, monkeypatching in prod code).
- Common/global: shared mutable globals, module-level singletons mutated at runtime.
- Control: passing a flag that tells the callee which branch to run (`render(x, is_admin=True)`).
- Stamp: passing a big object when only one field is used (`send(user)` but only `user.email` read).
- Data: passing exactly the primitive/value needed. Best.

Also watch for:
- Temporal coupling: `obj.init(); obj.load(); obj.run()` must be called in order. Make the constructor or
  a single function produce a ready object.
- Connascence of meaning: both sides agree that `2` means "archived". Use an enum.
- Connascence of position: `create(name, True, None, 3)`. Use keyword-only args (`def create(name, *, ...)`)
  or an options object in TS.

```python
# Bad: control + stamp coupling
def notify(user: User, kind: int) -> None:
    if kind == 1: send_email(user.email, "Welcome")
    elif kind == 2: send_sms(user.phone, "Code")

# Good: data coupling, intention-revealing functions
def send_welcome(email: str) -> None: send_email(email, "Welcome")
def send_code(phone: str, code: str) -> None: send_sms(phone, f"Your code is {code}")
```

```ts
// Bad: positional booleans
createUser("ana", true, false);
// Good: named options
createUser({ name: "ana", admin: true, sendInvite: false });
```

Measure it cheaply: count import edges. A module imported by everything must be very stable (few
changes); a module that imports everything should be a thin composition root. Cycles between modules are
always a defect - break them by moving the shared type down or inverting with a Protocol. Tools:
`import-linter` (Python contracts), `madge --circular` / `dependency-cruiser` (TS).

## Separation of concerns

Keep different kinds of decisions in different places:

| Concern | Lives in | Must not contain |
|---|---|---|
| Transport (HTTP, CLI, queue) | routes/handlers/commands | business rules, SQL |
| Application flow (use case) | service/use-case functions | HTTP types, SQL strings, rendering |
| Domain rules | pure functions, entities, value objects | I/O of any kind |
| Persistence | repositories/queries | business decisions |
| Presentation | templates/components | data fetching rules beyond binding |

React-specific: separate data fetching (TanStack Query hooks, Server Components), state, and markup.
A component that fetches, transforms, and renders 300 lines of JSX is three concerns: extract a
`useOrders()` hook and a pure `summarizeOrders(orders)` function.

## Composition over inheritance

Inheritance couples the child to every implementation detail of the parent (fragile base class). Use
composition by default.

```python
# Bad: inheritance for code reuse
class JsonLogger(FileWriter):
    def log(self, event: dict) -> None:
        self.write(json.dumps(event))   # now JsonLogger IS-A FileWriter, exposing seek(), truncate()...

# Good: compose
@dataclass
class JsonLogger:
    sink: TextIO
    def log(self, event: dict) -> None:
        self.sink.write(json.dumps(event) + "\n")
```

```ts
// Good: compose behaviors as functions/objects instead of class hierarchies
type Clock = { now(): Date };
function makeTokenIssuer(clock: Clock, ttlMs: number) {
  return {
    issue(sub: string) {
      return { sub, exp: clock.now().getTime() + ttlMs };
    },
  };
}
```

When inheritance is correct:
- Framework extension points that require it: `pydantic.BaseModel`, SQLAlchemy `DeclarativeBase`,
  `Exception` subclasses, `unittest.TestCase`. Keep these trees shallow.
- Exception hierarchies: one base per package (`class BillingError(Exception)`) with specific subclasses;
  callers catch the base.
- A true is-a with shared invariants and LSP holding.

Mixins: avoid stateful mixins; MRO order bugs are hard to see. Prefer a helper function or a composed
object.

## Law of Demeter (principle of least knowledge)

A method should call methods only on: itself, its parameters, objects it creates, its direct fields.
"Use only one dot" is a heuristic about *navigating object graphs*, not about fluent APIs.

```python
# Bad: the caller knows the internal structure of three objects
discount = order.customer.membership.tier.discount_rate

# Good: ask the object that owns the knowledge
discount = order.discount_rate()       # Order asks its customer; customer asks its membership
```

Not violations:
- Fluent builders and pipelines that return the same kind of object: `df.filter(...).group_by(...).agg(...)`
  (polars), `select(User).where(...).order_by(...)` (SQLAlchemy), `arr.map().filter()`.
- Navigating plain data/DTOs (`payload.address.city` on a pydantic model or a JSON response). Demeter is
  about behavior-bearing objects. Still, if many callers dig the same path, add a property.

Fix options: Hide Delegate (add a forwarding method), or pass the needed value directly (`city: str`)
instead of the whole graph.

## Quick diagnostics

| Symptom | Likely cause | Move |
|---|---|---|
| Changing feature X edits 6 folders | Organized by layer, not feature | Feature folders |
| Every test needs a big fixture | Stamp coupling, too many deps | Narrow params, split class |
| Circular imports | Shared type in wrong module | Move type down / Protocol |
| `if isinstance(...)` chains on your own types | Missing polymorphism or union | Union + `match`, or method |
| Changing parent class breaks a child | Inheritance for reuse | Compose |

Sources:
- https://martinfowler.com/ieeeSoftware/coupling.pdf
- https://connascence.io/
- https://en.wikipedia.org/wiki/Law_of_Demeter
- https://import-linter.readthedocs.io/
- https://github.com/sverweij/dependency-cruiser
- https://docs.pydantic.dev/latest/concepts/models/
