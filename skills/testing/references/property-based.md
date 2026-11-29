# Property-based testing: Hypothesis (Python) and fast-check (TS)

Example tests check the cases you thought of. Property tests generate hundreds of inputs,
find a failure, then **shrink** it to a minimal counterexample. Use them for parsers,
serializers, data transforms, numeric code, validators, state machines, and anything with
"for all inputs" rules.

Versions: Hypothesis 6.x (6.170 late 2026); fast-check 4.x stable (5.x in preview).

## 1. Properties that are easy to state

| Pattern | Property | Example |
|---|---|---|
| Round-trip | `decode(encode(x)) == x` | JSON/msgpack, pydantic `model_validate(m.model_dump())`, URL builder/parser |
| Oracle / reference | `fast_impl(x) == simple_impl(x)` | polars rewrite vs pandas original, optimized SQL vs Python loop |
| Invariant | Some fact always holds | sorted output is ordered and a permutation; totals never negative |
| Idempotence | `f(f(x)) == f(x)` | normalize, dedupe, slugify, `upsert` |
| Metamorphic | Relation between outputs | `search(q, limit=10)` is a prefix of `search(q, limit=20)` |
| No crash | Only documented errors | `parse(text)` raises `ParseError` or returns, never `IndexError` |

Never re-implement the function inside the test as the oracle; that duplicates the bug.

## 2. Hypothesis

```python
from decimal import Decimal

from hypothesis import example, given, settings, strategies as st


@given(st.text())
def test_slugify_is_idempotent(s: str):
    assert slugify(slugify(s)) == slugify(s)


@given(st.lists(st.integers()))
def test_sort_returns_ordered_permutation(xs: list[int]):
    out = my_sort(xs)
    assert all(a <= b for a, b in zip(out, out[1:]))
    assert sorted(out) == sorted(xs)


@given(
    amount=st.decimals(min_value=0, max_value=10**9, places=2, allow_nan=False, allow_infinity=False),
    rate=st.decimals(min_value=0, max_value=1, places=4),
)
@example(amount=Decimal("0.01"), rate=Decimal("0.5"))     # pin a known edge case
def test_tax_is_never_more_than_amount(amount: Decimal, rate: Decimal):
    assert 0 <= tax(amount, rate) <= amount
```

### Strategies you will use

```python
st.integers(min_value=0), st.floats(allow_nan=False), st.text(min_size=1, max_size=50)
st.sampled_from(Status)                       # enums
st.one_of(st.none(), st.integers())           # Optional
st.lists(st.integers(), unique=True, max_size=20)
st.dictionaries(st.text(), st.integers())
st.datetimes(timezones=st.timezones())        # tz-aware datetimes (needs tzdata on Windows)
st.from_regex(r"[A-Z]{3}-\d{4}", fullmatch=True)
st.builds(User, email=st.emails())            # build a class/dataclass/pydantic model
st.from_type(OrderIn)                         # infer from type hints (pydantic v2 supported)
```

Composite strategies for valid domain objects:

```python
@st.composite
def date_ranges(draw) -> tuple[date, date]:
    start = draw(st.dates(min_value=date(2000, 1, 1), max_value=date(2100, 1, 1)))
    length = draw(st.integers(min_value=0, max_value=365))
    return start, start + timedelta(days=length)

@given(date_ranges())
def test_nights_is_non_negative(r):
    assert nights(*r) >= 0
```

Prefer constructing valid data directly over filtering. `assume()` / `.filter()` that rejects most
inputs triggers a `FailedHealthCheck` (too slow / filter_too_much).

### DataFrames and arrays

```python
from hypothesis.extra.numpy import arrays
import numpy as np

@given(arrays(np.float64, shape=st.integers(1, 100), elements=st.floats(-1e6, 1e6)))
def test_normalize_has_unit_max(a):
    out = normalize(a)
    assert np.all(np.abs(out) <= 1 + 1e-12)
```

`hypothesis.extra.pandas` provides `data_frames()` / `column()`. For polars, use
`polars.testing.parametric` (`dataframes`, `column`), which is built on Hypothesis.

### Stateful testing (state machines, caches, repositories)

```python
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

class CacheMachine(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        self.cache = LRUCache(capacity=3)
        self.model: dict[str, int] = {}

    @rule(k=st.sampled_from("abcde"), v=st.integers())
    def put(self, k, v):
        self.cache.put(k, v)
        self.model[k] = v

    @rule(k=st.sampled_from("abcde"))
    def get(self, k):
        got = self.cache.get(k)
        if got is not None:
            assert got == self.model[k]

    @invariant()
    def size_bounded(self):
        assert len(self.cache) <= 3

TestCache = CacheMachine.TestCase
```

### Settings and profiles

```python
# tests/conftest.py
from hypothesis import HealthCheck, settings

settings.register_profile("ci", max_examples=500, deadline=None, print_blob=True)
settings.register_profile("dev", max_examples=50)
settings.load_profile(os.getenv("HYPOTHESIS_PROFILE", "dev"))
```

- `deadline=None` in CI avoids flaky `DeadlineExceeded` on slow runners; keep the default
  deadline locally to notice slow code.
- `print_blob=True` prints `@reproduce_failure(...)` so a CI failure can be replayed locally.
- Since 6.146, settings accept string names: `suppress_health_check=["too_slow"]`,
  `verbosity="verbose"`. Integer enum construction is deprecated.
- The example database lives in `.hypothesis/`; Hypothesis writes its own `.gitignore` there.
  Persist it in CI (cache action) so found failures are retried first.
- Function-scoped pytest fixtures are **not** reset between generated examples
  (`HealthCheck.function_scoped_fixture`). Create per-example state inside the test, or use
  a context manager per example.

### When a property fails

1. Read the shrunk falsifying example in the output.
2. Copy it into an `@example(...)` (or a plain unit test) so it is a permanent regression test.
3. Fix the code. Rerun; Hypothesis replays the stored failure first.

## 3. fast-check (TypeScript)

```ts
import fc from "fast-check";
import { describe, expect, it } from "vitest";

describe("slugify", () => {
  it("is idempotent", () => {
    fc.assert(
      fc.property(fc.string(), (s) => {
        expect(slugify(slugify(s))).toBe(slugify(s));
      }),
    );
  });

  it("round-trips through JSON", () => {
    fc.assert(
      fc.property(fc.record({ id: fc.uuid(), qty: fc.nat(), tags: fc.array(fc.string()) }), (o) => {
        expect(JSON.parse(JSON.stringify(o))).toEqual(o);
      }),
    );
  });
});
```

- `@fast-check/vitest` adds `test.prop([fc.string()])("name", (s) => {...})` with seed reporting
  integrated into Vitest.
- Async properties: `await fc.assert(fc.asyncProperty(arb, async (x) => {...}))`.
- Replay: failures print `{ seed, path }`; pass them back via `fc.assert(prop, { seed, path })`.
- Pin edge cases: `fc.assert(prop, { examples: [[""], ["  "]] })`.
- Zod schemas: generate valid inputs by building arbitraries that mirror the schema (or a
  community zod-fast-check adapter), then assert `schema.safeParse(x).success`.
- Model-based testing: `fc.commands(...)` + `fc.modelRun(...)`, the analogue of Hypothesis
  stateful testing.

## 4. Pitfalls

| Pitfall | Fix |
|---|---|
| Asserting `f(x) == expected_impl(x)` where impl is copy-pasted | Use a structurally different oracle or an invariant |
| Over-filtering (`assume(len(x) > 5 and ...)`) | Build valid values with `min_size`, composites |
| Floats with NaN/inf break equality | `allow_nan=False, allow_infinity=False`, or assert with `math.isclose` |
| Property test that calls the network/DB per example | Keep properties on pure code; it multiplies cost by `max_examples` |
| Non-deterministic code under test | Inject seed / clock; Hypothesis flags flakiness (`Flaky`) |
| Hiding a found bug by narrowing the strategy | Narrow only to the documented input domain; otherwise fix the code |

Sources:
- https://hypothesis.readthedocs.io/en/latest/
- https://hypothesis.readthedocs.io/en/latest/changelog.html
- https://hypothesis.readthedocs.io/en/latest/reference/strategies.html
- https://hypothesis.readthedocs.io/en/latest/stateful.html
- https://docs.pola.rs/api/python/stable/reference/testing.html
- https://fast-check.dev/docs/introduction/getting-started/
- https://github.com/dubzzz/fast-check/tree/main/packages/vitest
