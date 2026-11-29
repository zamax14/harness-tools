# Naming and size heuristics

## Naming rules

1. Use the domain's words. If users say "shipment", do not call it `Delivery` in code. Keep a short
   glossary in the README when terms are ambiguous (ubiquitous language - see `software-architecture`).
2. Name by intent, not type or implementation: `active_users`, not `user_list` or `filtered_data`.
3. Length proportional to scope: `i` in a 3-line loop is fine; a module-level name must stand alone.
4. Functions are verbs or verb phrases: `parse_invoice`, `send_reminder`, `computeTotal`.
   - Queries that return a value without side effects: noun or `get_`/`find_` (`find_` may return None,
     `get_` raises if missing - pick one convention and keep it).
   - Commands that change state: imperative verb (`archive_order`).
   - Never both (Command-Query Separation): `pop()`-style exceptions should be rare and obvious.
5. Booleans are predicates: `is_paid`, `has_children`, `can_edit`, `should_retry`. Avoid negatives
   (`is_not_disabled`) - double negation in `if not is_not_disabled`.
6. Units in names when the type does not carry them: `timeout_s`, `size_bytes`, `delay_ms`; or use types
   (`timedelta`, `Decimal`, branded TS types).
7. Collections are plurals (`orders`); maps say key and value (`price_by_sku`, `usersById`).
8. Avoid noise words: `Manager`, `Processor`, `Handler`, `Data`, `Info`, `Helper`, `Util`, `Base`,
   `Impl`. They signal an unclear responsibility. `OrderManager` -> what does it do? `OrderPricer`.
9. Do not encode types or scope: no Hungarian (`strName`), no `I` prefix on TS interfaces, no `m_`.
10. Consistent pairs: `start/stop`, `open/close`, `begin/end`, `get/set`, `add/remove`, `create/delete`,
    `source/target`, `min/max`. Do not mix `fetch`/`get`/`retrieve` for the same concept.
11. Language conventions:
    - Python (PEP 8): `snake_case` functions/vars/modules, `PascalCase` classes, `UPPER_SNAKE` constants,
      leading `_` for module-private. Ruff `N` rules (pep8-naming) enforce it.
    - TS: `camelCase` values/functions, `PascalCase` types/components/classes, `UPPER_SNAKE` or
      `camelCase` for constants (pick one), kebab-case or camelCase file names consistently;
      React components in `PascalCase.tsx`.

Bad -> good:

| Bad | Good | Why |
|---|---|---|
| `data`, `res`, `tmp`, `obj` | `invoice`, `response_body`, `pending_rows` | Says what it is |
| `process()` | `deduplicate_contacts()` | Says what it does |
| `flag` | `include_archived` | Says what it controls |
| `getUserData()` that writes cache | `loadUser()` + `cacheUser()` | CQS |
| `check(x)` returning bool | `is_valid_iban(x)` | Predicate name |
| `timeout = 30` | `timeout_s = 30` or `timedelta(seconds=30)` | Unit explicit |
| `utils.format()` | `money.format_mxn()` | Cohesive module |

Rename freely: with LSP-aware editors and type checkers a rename is cheap; a bad name is paid on every read.

## Comments

- Comment *why* (constraints, trade-offs, links to the bug/spec), never *what* the next line does.
- A comment explaining what a block does = extract a function named after the comment.
- Docstrings on public functions/classes: one line of purpose, then args/raises only if non-obvious.
- Delete commented-out code; git has it.
- `TODO` must say what and why (and ideally a tracked issue link), or it never gets done.

## Size heuristics

These are triggers to look, not rules to enforce mechanically.

| Unit | Investigate when | Typical fix |
|---|---|---|
| Function body | > 30-40 lines, or doesn't fit on screen | Extract Function along comment/blank-line boundaries |
| Nesting | > 3 levels | Guard clauses, extract inner loop body |
| Parameters | > 4, or several booleans | Introduce Parameter Object, split function |
| Cyclomatic complexity | > 10 (ruff `C901`, ESLint `complexity`) | Decompose Conditional, table lookup |
| Class | > ~7 public methods or > ~7 fields, or fields used by disjoint method groups | Extract Class |
| Module/file | > ~400-500 lines, or several unrelated concepts | Split by concept (not by size) |
| Package | > ~15 modules flat | Group into subpackages by feature |
| Line | > 88-120 chars | Formatter (ruff format, prettier) decides; don't fight it |

Ruff config to make these visible (pyproject.toml):

```toml
[tool.ruff.lint]
select = ["E", "F", "W", "I", "N", "B", "UP", "SIM", "C90", "PL"]

[tool.ruff.lint.mccabe]
max-complexity = 10

[tool.ruff.lint.pylint]
max-args = 5
max-branches = 12
max-statements = 50
```

ESLint (flat config) equivalents: `complexity: ["warn", 10]`, `max-depth: ["warn", 3]`,
`max-params: ["warn", 4]`, `max-lines-per-function: ["warn", 60]`.

When long is fine:
- A flat `match`/`switch` mapping cases to results.
- A declarative table/config/schema.
- A linear script with numbered steps and no branching (a migration, a notebook-turned-script).
- Test files.

When short is bad: splitting a 20-line function into five 4-line functions that are each called once
and must be read together. Extract only when the piece has a nameable purpose or is reused.

## Function shape

- One level of abstraction per function: either it orchestrates named steps, or it does the low-level
  work, not both (Stepdown rule).
- Prefer returning early over `else` after `return`.
- Keep the happy path un-indented.

```python
# Bad: mixed levels, nested
def import_file(path: Path) -> int:
    if path.exists():
        with path.open() as f:
            rows = []
            for line in f:
                if line.strip() and not line.startswith("#"):
                    parts = line.split(",")
                    rows.append(Row(parts[0], int(parts[1])))
            save(rows)
            return len(rows)
    else:
        raise FileNotFoundError(path)

# Good: orchestration reads like the spec
def import_file(path: Path) -> int:
    rows = [parse_row(line) for line in read_data_lines(path)]
    save(rows)
    return len(rows)

def read_data_lines(path: Path) -> Iterator[str]:
    with path.open() as f:           # open() already raises FileNotFoundError
        for line in f:
            if line.strip() and not line.startswith("#"):
                yield line

def parse_row(line: str) -> Row:
    name, qty = line.rstrip("\n").split(",", 1)
    return Row(name, int(qty))
```

Sources:
- https://peps.python.org/pep-0008/#naming-conventions
- https://docs.astral.sh/ruff/rules/#pep8-naming-n
- https://docs.astral.sh/ruff/settings/#lint_mccabe_max-complexity
- https://docs.astral.sh/ruff/settings/#lint_pylint_max-args
- https://eslint.org/docs/latest/rules/complexity
- https://martinfowler.com/bliki/CommandQuerySeparation.html
- https://google.github.io/styleguide/tsguide.html#naming
