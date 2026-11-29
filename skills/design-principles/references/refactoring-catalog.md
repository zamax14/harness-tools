# Refactoring catalog (Fowler, 2nd edition) and safe mechanics

Refactoring = changing structure without changing observable behavior, in small steps, each leaving the
tests green. If tests are red at any point for more than a minute, revert the step instead of debugging.

## Before you start

1. Tests cover the behavior you are about to touch. If not, write characterization tests first: call the
   code with real-looking inputs and assert on whatever it returns today (pytest snapshot via
   `syrupy`, Vitest `toMatchSnapshot()`/`toMatchInlineSnapshot()`).
2. Commit or stash unrelated work. One refactoring per commit, message `refactor(scope): ...`.
3. Use the tool: IDE/LSP rename and move (Pyright/Pylance, tsserver) beat search-and-replace.
4. Separate "make the change easy" from "make the easy change" (Kent Beck): preparatory refactor first,
   then the feature in its own commit.

## The 66 refactorings grouped by purpose

Composing / decomposing functions:
- Extract Function / Inline Function
- Extract Variable / Inline Variable
- Change Function Declaration (rename, add/remove params)
- Replace Temp with Query, Split Variable
- Replace Inline Code with Function Call, Slide Statements
- Move Statements into Function / Move Statements to Callers
- Split Loop, Replace Loop with Pipeline, Split Phase
- Substitute Algorithm, Remove Dead Code

Encapsulation:
- Encapsulate Variable, Encapsulate Record, Encapsulate Collection
- Replace Primitive with Object, Replace Derived Variable with Query
- Extract Class / Inline Class, Hide Delegate / Remove Middle Man
- Combine Functions into Class, Combine Functions into Transform
- Change Reference to Value / Change Value to Reference

Moving features:
- Move Function, Move Field, Rename Field, Rename Variable

Simplifying conditionals:
- Decompose Conditional, Consolidate Conditional Expression
- Replace Nested Conditional with Guard Clauses
- Replace Conditional with Polymorphism
- Introduce Special Case (Null Object), Introduce Assertion
- Replace Control Flag with Break

APIs:
- Separate Query from Modifier, Parameterize Function, Remove Flag Argument
- Preserve Whole Object, Introduce Parameter Object
- Replace Parameter with Query / Replace Query with Parameter
- Remove Setting Method, Replace Constructor with Factory Function
- Replace Function with Command / Replace Command with Function
- Return Modified Value, Replace Error Code with Exception, Replace Exception with Precheck
- Replace Magic Literal

Inheritance:
- Pull Up Method / Field / Constructor Body, Push Down Method / Field
- Extract Superclass, Collapse Hierarchy, Remove Subclass
- Replace Type Code with Subclasses
- Replace Subclass with Delegate, Replace Superclass with Delegate

## Mechanics of the most-used ones

### Extract Function
1. Create a new function named for *what* the fragment does (intent, not how).
2. Copy the fragment in; variables read but not written become parameters; one written variable becomes
   the return value (more than one: return a tuple/dataclass or extract smaller pieces).
3. Replace the fragment with the call. Run tests.

### Inline Function (the cure for the wrong abstraction)
1. Check it is not polymorphic (overridden).
2. Replace each call with the body, adapting params. Delete the function. Run tests.
3. In each inlined copy, delete branches that this caller never takes.

### Replace Nested Conditional with Guard Clauses

```python
# Before
def pay_amount(emp: Employee) -> Decimal:
    if emp.is_separated:
        result = Decimal(0)
    else:
        if emp.is_retired:
            result = emp.pension
        else:
            result = emp.salary
    return result

# After
def pay_amount(emp: Employee) -> Decimal:
    if emp.is_separated:
        return Decimal(0)
    if emp.is_retired:
        return emp.pension
    return emp.salary
```

### Introduce Parameter Object

```ts
// Before
function readings(stationId: string, min: Date, max: Date) { /* ... */ }
// After
type DateRange = { readonly start: Date; readonly end: Date };
const contains = (r: DateRange, d: Date) => d >= r.start && d <= r.end;
function readings(stationId: string, range: DateRange) { /* ... */ }
```

The new object often attracts behavior (`contains`), which is the real payoff.

### Remove Flag Argument

```python
# Before
def book_concert(customer: Customer, is_premium: bool) -> Booking: ...
book_concert(c, True)

# After
def book_premium_concert(customer: Customer) -> Booking: ...
def book_regular_concert(customer: Customer) -> Booking: ...
```

Keep the flag if it is plain data forwarded unchanged (`dry_run`, `verbose`).

### Split Phase
When code does two things in sequence (parse then compute, fetch then transform), separate them with an
intermediate data structure:

```python
# Before: parsing and pricing interleaved
def price_order(text: str, catalog: Catalog) -> Decimal:
    total = Decimal(0)
    for line in text.splitlines():
        sku, qty = line.split()
        total += catalog[sku].price * int(qty)
    return total

# After: phase 1 parse -> OrderLines; phase 2 price
def parse_order(text: str) -> list[OrderLine]:
    return [OrderLine(sku, int(qty)) for sku, qty in (l.split() for l in text.splitlines())]

def price(lines: Iterable[OrderLine], catalog: Catalog) -> Decimal:
    return sum((catalog[l.sku].price * l.qty for l in lines), Decimal(0))
```

### Replace Loop with Pipeline

```python
# Before
names = []
for p in people:
    if p.city == "GDL":
        names.append(p.name)
# After
names = [p.name for p in people if p.city == "GDL"]
```

Polars: replace `for` over rows / `df.apply` with expressions
(`df.filter(pl.col("city") == "GDL").select("name")`) - faster and declarative.

### Replace Conditional with Polymorphism
Use only when the same switch appears in several places. In Python/TS prefer a union + exhaustive match
(one place, checked by the type checker) or a dict of functions over a class hierarchy.

### Change Function Declaration safely (public API)
Migration mechanics when callers are outside your control:
1. Add the new function; make the old one call it and emit `warnings.warn(..., DeprecationWarning,
   stacklevel=2)` (Python 3.13+: `@warnings.deprecated("use new_name")` from PEP 702; earlier:
   `typing_extensions.deprecated`). TS: JSDoc `/** @deprecated use newName */`.
2. Migrate callers. 3. Remove the old function in the next major version.

## Large refactors

- Strangler fig: build the new path beside the old, route traffic/callers gradually, delete the old.
- Branch by abstraction: introduce a seam (Protocol), move callers to it, swap the implementation behind
  it, remove the seam if it has only one implementation left.
- Parallel change (expand / migrate / contract) for schemas and APIs: add the new column/field, write
  both, backfill, read new, stop writing old, drop old. One deploy per step.
- Keep each PR reviewable (< ~400 changed lines); a mechanical rename can be bigger if it is the only
  change in the PR.

## When not to refactor

- Code that works, is rarely read, and is not about to change.
- Right before a deadline without tests.
- When a rewrite is cheaper (small, isolated, well-specified module) - but rewrites of large systems
  almost always cost more than estimated; prefer strangler fig.

Sources:
- https://refactoring.com/catalog/
- https://martinfowler.com/books/refactoring.html
- https://martinfowler.com/bliki/StranglerFigApplication.html
- https://martinfowler.com/bliki/BranchByAbstraction.html
- https://martinfowler.com/bliki/ParallelChange.html
- https://peps.python.org/pep-0702/
- https://vitest.dev/guide/snapshot
- https://github.com/syrupy-project/syrupy
