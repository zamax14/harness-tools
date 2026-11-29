# Code smells (Fowler & Beck, Refactoring 2nd ed.) with fixes

A smell is a hint that a refactoring may help, not proof of a bug. For each: how to spot it, why it
hurts, and the refactorings that usually fix it (names from the catalog in `refactoring-catalog.md`).

## The catalog

| Smell | Spot it | Why it hurts | Usual refactorings |
|---|---|---|---|
| Mysterious Name | You must read the body to know what it does | Every reader pays | Rename Variable/Field, Change Function Declaration |
| Duplicated Code | Same logic in 2+ places that must change together | Fixes miss a copy | Extract Function, Slide Statements, Pull Up Method |
| Long Function | Doesn't fit on screen; comments mark sections | Hard to read/test | Extract Function, Decompose Conditional, Split Loop, Replace Temp with Query |
| Long Parameter List | > 4 params, many optional | Call sites unreadable | Introduce Parameter Object, Preserve Whole Object, Remove Flag Argument |
| Global Data | Module-level mutable state, singletons | Any code can break it | Encapsulate Variable, pass as parameter |
| Mutable Data | Values changed in place by several parties | Action at a distance | Encapsulate Variable, Split Variable, Separate Query from Modifier, frozen dataclasses |
| Divergent Change | One module edited for unrelated reasons | Two concerns entangled | Split Phase, Extract Class, Move Function |
| Shotgun Surgery | One change edits many modules | Missed edits | Move Function/Field, Combine Functions into Class, Inline Class |
| Feature Envy | Function uses another object's data more than its own | Logic in wrong place | Move Function, Extract Function then Move |
| Data Clumps | Same 3 fields travel together (`lat, lon, crs`) | Implicit concept | Introduce Parameter Object, Extract Class (value object) |
| Primitive Obsession | `str` for email/currency, `float` for money, `dict` for records | No validation, no behavior | Replace Primitive with Object, Replace Type Code with Subclasses |
| Repeated Switches | Same `if/match` on a type code in several places | Every new case edits all | Replace Conditional with Polymorphism, union + exhaustive match |
| Loops | Manual accumulate loops for map/filter | Intent buried | Replace Loop with Pipeline (comprehension, `.map/.filter`, polars expr) |
| Lazy Element | Class/function adding no value | Indirection | Inline Function, Inline Class, Collapse Hierarchy |
| Speculative Generality | Hooks, params, ABCs for imagined cases | Cost of carry | Collapse Hierarchy, Inline, Remove Dead Code, Change Function Declaration |
| Temporary Field | Field set only in some code paths | Confusing state | Extract Class, Introduce Special Case |
| Message Chains | `a.b().c().d()` across objects | Coupled to structure | Hide Delegate, Extract Function, Move Function |
| Middle Man | Class that only forwards | Indirection | Remove Middle Man, Inline Function |
| Insider Trading | Modules swapping private data | Hidden coupling | Move Function/Field, Hide Delegate, Replace Subclass with Delegate |
| Large Class | Many fields/methods, disjoint groups | Low cohesion | Extract Class, Extract Superclass, Replace Type Code with Subclasses |
| Alternative Classes with Different Interfaces | Two classes do the same with different method names | Can't swap | Change Function Declaration, Move Function, Extract Superclass |
| Data Class | Only fields + getters, logic elsewhere | Feature envy elsewhere | Move behavior in (Move Function), Encapsulate Record (fine for DTOs) |
| Refused Bequest | Subclass ignores/overrides parent to no-op | LSP broken | Push Down Method/Field, Replace Subclass/Superclass with Delegate |
| Comments | Comment explaining *what* a block does | Code not self-explanatory | Extract Function, Rename, Introduce Assertion |

## Extra smells common in Python/TS codebases

| Smell | Spot it | Fix |
|---|---|---|
| Boolean trap | `f(x, True, False)` | Keyword-only args / options object, or split function |
| Stringly typed | `status == "pendng"` typos, no autocomplete | `Enum`/`StrEnum`, `Literal`, TS string-literal unions |
| Dict-as-object | `user["adress"]` KeyErrors deep in code | `dataclass`, pydantic model, `TypedDict` at boundaries |
| `Any`/`as` escape hatches | `cast`, `# type: ignore`, `as unknown as T` | Parse at boundary (pydantic/Zod), narrow with guards |
| Swallowed errors | `except Exception: pass`, `catch {}`, `.catch(() => {})` | Catch narrow, log + re-raise or handle |
| Import-time side effects | DB/network/config read at module import | Move into `main()`/lifespan/factory |
| God `utils` module | 50 unrelated helpers | Move each next to its user or into a named module |
| Mixed sync/async | `asyncio.run` inside async code; blocking I/O in `async def` | Keep async end to end; `anyio.to_thread.run_sync` for blocking calls |
| useEffect for derived state | `useEffect(() => setFull(a + b), [a, b])` | Compute during render: `const full = a + b` |
| Prop drilling 4+ levels | Same prop threaded through components | Composition (children), context, or a query hook |
| Notebook-shaped module | Top-level script code with globals | Functions + `if __name__ == "__main__":` |

## Worked examples

Primitive obsession -> value object:

```python
# Before
def convert(amount: float, currency: str, to: str) -> float: ...

# After
from decimal import Decimal
from enum import StrEnum

class Currency(StrEnum):
    MXN = "MXN"
    USD = "USD"

@dataclass(frozen=True, slots=True)
class Money:
    amount: Decimal
    currency: Currency

    def __add__(self, other: "Money") -> "Money":
        if other.currency is not self.currency:
            raise ValueError(f"cannot add {other.currency} to {self.currency}")
        return Money(self.amount + other.amount, self.currency)
```

Repeated switches -> discriminated union + one exhaustive match:

```python
from dataclasses import dataclass
from typing import assert_never

@dataclass(frozen=True)
class Card:
    last4: str

@dataclass(frozen=True)
class Transfer:
    clabe: str

Payment = Card | Transfer

def describe(p: Payment) -> str:
    match p:
        case Card(last4=l4):
            return f"card ****{l4}"
        case Transfer(clabe=c):
            return f"transfer to {c[-4:]}"
        case _:
            assert_never(p)    # type checker error when a new variant is added
```

useEffect derived state (React 19):

```tsx
// Smell
const [fullName, setFullName] = useState("");
useEffect(() => setFullName(`${first} ${last}`), [first, last]);

// Fix: derive during render (useMemo only if measured expensive)
const fullName = `${first} ${last}`;
```

## Review procedure

1. Read the diff once for behavior. Then scan with the table above.
2. Name the smell and the refactoring in the review comment ("Feature Envy: move `calc_fee` to `Account`").
3. Prioritize smells on code that changes often (`git log --format= --name-only | sort | uniq -c | sort -rn | head`).
   Smells in stable, untouched code are cheap - leave them.
4. Never request a refactor and a behavior change in the same PR; ask for a preparatory refactor PR.

Sources:
- https://martinfowler.com/books/refactoring.html
- https://refactoring.com/catalog/
- https://martinfowler.com/bliki/CodeSmell.html
- https://docs.python.org/3/library/typing.html#typing.assert_never
- https://react.dev/learn/you-might-not-need-an-effect
- https://anyio.readthedocs.io/en/stable/threads.html
