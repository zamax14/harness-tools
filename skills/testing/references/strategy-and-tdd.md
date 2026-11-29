# Test strategy, TDD loop, naming and structure

## 1. Pick the shape: pyramid vs trophy

Both shapes agree on one thing: most confidence per second comes from fast, deterministic tests
that exercise real code paths. They differ on where the bulk sits.

| Shape | Bulk of tests | Fits | Example stack |
|---|---|---|---|
| Pyramid (Cohn) | Unit tests of pure logic | Libraries, algorithms, data pipelines, parsers, CLI tools, numeric code | pytest + Hypothesis |
| Trophy (Dodds) | Integration tests through a public seam (HTTP route, rendered component) | Web apps, CRUD APIs, React UIs where most bugs are wiring | FastAPI + httpx + real Postgres; Vitest + Testing Library |
| Both | A thin layer of E2E on top; static analysis (ruff, mypy/pyright, tsc strict) at the base | Everything | Playwright for 3-10 critical journeys |

Default for this stack:

- **Python library / data code (pandas, polars, duckdb, numpy, torch):** pyramid. Unit-test pure
  transforms on tiny in-memory frames; one integration test per pipeline on a small fixture file.
- **FastAPI service:** trophy. Most tests call routes through `httpx.AsyncClient` /
  `TestClient` against a real database in a rolled-back transaction. Unit-test only the domain
  logic that has real branching (pricing, permissions, state machines).
- **React / Next / Astro UI:** trophy. Render components with Testing Library and interact as a
  user; Playwright for the signup/checkout/login journeys only.
- **LLM / agent code (LangChain, LangGraph, FastMCP):** unit-test the deterministic glue (prompt
  assembly, tool argument parsing, graph routing functions) with a fake model; keep a small,
  separately-marked eval suite for model behaviour (never in the default CI run; it is slow,
  costs money, and is non-deterministic).

## 2. What to test (and what not to)

Test:

- **Behaviour at a public seam**: return values, raised errors, HTTP responses, rendered output,
  rows written. A test that survives a refactor is the goal.
- **Every branch with business meaning**: boundaries (0, 1, max, max+1), empty input, None/null,
  unicode, timezone edges (DST, UTC vs local), duplicate keys.
- **Error paths**: invalid input -> the documented error type/status, not a 500.
- **Contracts with other systems**: request shape you send to a third-party API (assert on the
  recorded request), schema you expose (OpenAPI snapshot or pydantic model test).
- **Every fixed bug** (see section 6).

Do not test:

- Framework or library behaviour (that pydantic validates `int`, that React renders a `div`).
- Private helpers directly. If a private function is complex enough to want its own tests,
  promote it to a module with a public API.
- Trivial getters, dataclass fields, constants.
- Implementation details: call counts of internal functions, internal state of a component,
  CSS class names. These tests break on every refactor and catch nothing.

Coverage is a smell detector, not a target. Use it to find untested *branches* in code you
care about (`--cov-branch`). A 100 % target produces assertion-free tests.

## 3. The TDD loop (red, green, refactor)

Use TDD when the behaviour is specifiable up front: bug fixes, parsers, domain rules, API
contracts. Skip strict TDD for exploratory spikes and UI layout; write the tests once the shape
settles.

1. **Red** - write one failing test for the next smallest behaviour. Run it and *watch it fail
   for the right reason* (assertion error, not ImportError / typo). A test you never saw fail may
   be testing nothing.
2. **Green** - write the minimum code to pass. Hard-coding is allowed; the next test forces
   generalisation (triangulation).
3. **Refactor** - with the bar green, remove duplication in code *and* tests. Run the suite after
   each step.
4. Repeat. Commit at green.

Fast-loop commands:

```bash
uv run pytest -x --lf -q                 # stop at first failure, rerun last failures first
uv run pytest tests/test_pricing.py::test_discount_caps_at_50_percent -q
uv run pytest -k "discount and not slow"
npx vitest                               # watch mode, reruns affected tests
npx vitest run src/cart.test.ts -t "applies coupon"
```

Agent workflow when asked to implement a feature with tests: write the test first, run it,
paste the failure, then implement. When asked to fix a bug: reproduce with a failing test
before touching the code.

## 4. Naming

A test name is the failure message the next person reads in CI. Name the behaviour, not the
method.

```python
# Bad: says nothing when it fails
def test_calculate():
def test_user_1():
def test_process_works():

# Good: test_<unit>_<condition>_<expected>
def test_discount_above_cap_is_clamped_to_50_percent(): ...
def test_create_user_with_duplicate_email_returns_409(): ...
def test_parse_date_rejects_month_13(): ...
```

```ts
// Good: describe the unit, it/test reads as a sentence
describe("CartSummary", () => {
  it("shows the free-shipping banner when subtotal reaches 50 EUR", () => {});
  it("disables checkout while the cart is empty", () => {});
});
```

File layout mirrors the source: `src/app/pricing.py` -> `tests/unit/test_pricing.py`;
`src/cart/Cart.tsx` -> `src/cart/Cart.test.tsx` (colocated is the TS convention).

## 5. Structure: Arrange, Act, Assert

One behaviour per test, three visible blocks, one act.

```python
# Bad: several acts, assertions interleaved, unclear what failed
def test_cart():
    cart = Cart()
    cart.add(Item("a", 10))
    assert cart.total == 10
    cart.add(Item("b", 5))
    assert cart.total == 15
    cart.apply_coupon("HALF")
    assert cart.total == 7.5


# Good: one behaviour, AAA, exact expected value
def test_half_coupon_halves_the_total():
    # Arrange
    cart = Cart(items=[Item("a", 10), Item("b", 5)])

    # Act
    cart.apply_coupon("HALF")

    # Assert
    assert cart.total == Decimal("7.50")
```

Rules:

- **No logic in tests.** No `if`, no loops computing the expected value. Expected values are
  literals. If you need many inputs, use `@pytest.mark.parametrize` / `test.each`.
- **Assert the whole result when it is small** (`assert resp.json() == {...}`) instead of
  cherry-picking one field; partial asserts hide regressions.
- **Multiple asserts are fine** when they describe one behaviour (status code + body).
- **Floats:** `pytest.approx(0.3)`, `np.testing.assert_allclose`, `expect(x).toBeCloseTo(0.3)`.
- **DataFrames:** `polars.testing.assert_frame_equal`, `pandas.testing.assert_frame_equal`.
- **Exceptions:** assert type *and* message/fields.

```python
def test_withdraw_more_than_balance_raises():
    account = Account(balance=Decimal("10"))
    with pytest.raises(InsufficientFunds, match=r"balance 10 < 25") as exc_info:
        account.withdraw(Decimal("25"))
    assert exc_info.value.shortfall == Decimal("15")
```

- **Given/When/Then** is the same idea; use whichever wording the codebase already uses.
- **Builders over giant fixtures**: a `make_user(**overrides)` factory keeps the arrange block
  to the fields that matter for *this* test.

```python
def make_order(**overrides) -> Order:
    defaults = dict(id=1, status="paid", total=Decimal("20"), items=[])
    return Order(**(defaults | overrides))

def test_refund_of_unpaid_order_is_rejected():
    order = make_order(status="pending")
    with pytest.raises(InvalidTransition):
        order.refund()
```

## 6. One regression test per bug

Every bug fix ships with a test that fails on the old code and passes on the new code.

1. Reproduce the bug as a test at the lowest seam that shows it (unit if possible, route if the
   bug is wiring).
2. Run it; confirm it fails with the reported symptom.
3. Fix the root cause; confirm the test passes and the rest of the suite still passes.
4. Name it after the behaviour, and reference the issue only if the issue lives in the tracker
   linked from the repo.

```python
def test_parse_amount_accepts_comma_decimal_separator():
    # Regression: "1.234,56" was parsed as 1.234 for es-ES locale input.
    assert parse_amount("1.234,56", locale="es_ES") == Decimal("1234.56")
```

If the bug came from an input class rather than one value, add a property test (see
`property-based.md`) so the whole class is covered.

## 7. Test independence and speed budget

- Each test sets up its own state; order must not matter. Keep pytest-randomly installed (shuffles by default)
  and run `vitest --sequence.shuffle.tests` occasionally to prove it.
- Unit tests: milliseconds each. Whole default suite: under ~1 minute locally; parallelise with
  `pytest -n auto` (pytest-xdist) before deleting tests.
- Mark slow / networked / GPU tests (`@pytest.mark.slow`, `@pytest.mark.gpu`) and deselect them
  by default (`addopts = ["-m", "not slow and not gpu"]`), running them in a dedicated CI job.

## 8. Review checklist for a test

- [ ] Fails if the behaviour breaks (would it catch an off-by-one? did you see it red?).
- [ ] Name states condition and expectation.
- [ ] AAA visible; one act.
- [ ] Expected values are literals, no logic.
- [ ] No sleeps, no real clock, no real network, no shared mutable state.
- [ ] Mocks only at process boundaries (see `test-doubles.md`).
- [ ] Runs in isolation and in random order.

Sources:
- https://martinfowler.com/articles/practical-test-pyramid.html
- https://kentcdodds.com/blog/the-testing-trophy-and-testing-classifications
- https://docs.pytest.org/en/stable/how-to/usage.html
- https://docs.pytest.org/en/stable/how-to/assert.html
- https://vitest.dev/guide/cli
