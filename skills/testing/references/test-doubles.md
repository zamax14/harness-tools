# Test doubles: mock only at boundaries, prefer fakes

## 1. Vocabulary (use the precise word)

| Double | What it is | Typical use |
|---|---|---|
| Dummy | Passed but never used | Filling a required argument |
| Stub | Returns canned answers | "The rates API returns 1.1" |
| Fake | Working, simplified implementation | In-memory repository, fake clock, fake LLM |
| Spy | Records calls for later assertions | "An email was sent to x" |
| Mock | Pre-programmed with expectations, verifies interactions | Rarely needed; use a spy or fake |

## 2. The rule: double the boundary, run the core for real

Boundary = anything that leaves the process or is non-deterministic:

- Network: third-party HTTP APIs, payment/email/SMS providers, LLM providers.
- Time and randomness: `datetime.now()`, `time.monotonic()`, `uuid4()`, `random`.
- The OS when it is slow or destructive: real filesystem outside `tmp_path`, subprocesses that
  call other tools, GPUs.
- Message brokers and cloud services you cannot run locally.

**Not** boundaries (use the real thing):

- Your own classes and functions. Mocking them couples the test to the implementation.
- Your database: run real Postgres (testcontainers) with transaction rollback. SQLite instead of
  Postgres and mocked sessions both hide real bugs (constraints, JSONB, locking, dialect SQL).
- pydantic models, dataclasses, pure functions.
- The filesystem inside `tmp_path`.

```python
# Bad: mocks an internal collaborator; asserts on calls, not results
def test_place_order(mocker):
    repo = mocker.Mock()
    pricing = mocker.Mock()
    pricing.total.return_value = 42
    OrderService(repo, pricing).place(cart)
    repo.save.assert_called_once()                  # passes even if the saved order is wrong


# Good: real pricing, fake repository, assert on the observable outcome
def test_place_order_persists_priced_order():
    repo = InMemoryOrderRepo()
    service = OrderService(repo, Pricing(tax_rate=Decimal("0.21")))

    order_id = service.place(Cart(items=[Item("book", Decimal("10"))]))

    assert repo.get(order_id).total == Decimal("12.10")
```

## 3. Design for substitution (dependency injection)

Doubles are easy when dependencies are parameters, hard when they are imported globals.

```python
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class FixedClock:
    def __init__(self, at: datetime) -> None:
        self.at = at

    def now(self) -> datetime:
        return self.at


def is_expired(token: Token, clock: Clock = SystemClock()) -> bool:
    return token.expires_at <= clock.now()


def test_token_expiring_now_counts_as_expired():
    at = datetime(2026, 3, 1, tzinfo=UTC)
    assert is_expired(Token(expires_at=at), clock=FixedClock(at))
```

- Define the port as a `typing.Protocol` (structural; the fake needs no inheritance).
- In FastAPI, the port is a dependency; swap it with `app.dependency_overrides` (see
  `fastapi-and-databases.md`).
- For time in legacy code: `time-machine` (`@time_machine.travel("2026-01-31 12:00Z")`) is the
  fast, C-level choice; freezegun is slower and misses some C calls.

## 4. Fakes worth writing once

```python
class InMemoryOrderRepo:
    """Fake for OrderRepo. Keep it behaviourally identical: same errors, same ordering."""

    def __init__(self) -> None:
        self._rows: dict[int, Order] = {}
        self._next = 1

    def add(self, order: Order) -> int:
        order_id, self._next = self._next, self._next + 1
        self._rows[order_id] = order
        return order_id

    def get(self, order_id: int) -> Order:
        try:
            return self._rows[order_id]
        except KeyError:
            raise OrderNotFound(order_id) from None
```

Keep fakes honest with a **contract test** that runs against both the fake and the real adapter:

```python
@pytest.fixture(params=["fake", "sql"])
def repo(request, db_session):
    return InMemoryOrderRepo() if request.param == "fake" else SqlOrderRepo(db_session)

def test_get_missing_order_raises_not_found(repo):
    with pytest.raises(OrderNotFound):
        repo.get(999)
```

### Fake LLM / chat model

LangChain ships fakes; use them instead of patching the provider client.

```python
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

def test_summarizer_returns_model_text():
    llm = GenericFakeChatModel(messages=iter([AIMessage(content="short summary")]))
    assert summarize("long text", llm=llm) == "short summary"
```

For tool-calling graphs, emit `AIMessage(content="", tool_calls=[{...}])` from the fake and
assert the graph routed to the right tool node.

## 5. HTTP boundaries

Do not patch `httpx.Client.get`. Intercept at the transport layer, which exercises your real
request building, headers, timeouts and error handling.

```python
import httpx

def test_rates_client_parses_rate():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/rates"
        assert request.url.params["base"] == "EUR"
        return httpx.Response(200, json={"USD": 1.08})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://rates.test")
    assert RatesClient(client).usd_per_eur() == pytest.approx(1.08)


def test_rates_client_raises_domain_error_on_503():
    client = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(503)),
        base_url="https://rates.test",
    )
    with pytest.raises(RatesUnavailable):
        RatesClient(client).usd_per_eur()
```

Options by need:

| Need | Tool |
|---|---|
| Unit-level, httpx, no deps | `httpx.MockTransport` (sync and async) |
| Route-matching DSL for httpx | `respx` |
| `requests` code | `responses` |
| Record real responses once, replay | `pytest-recording` / vcrpy (scrub auth headers with `filter_headers`) |
| TS fetch in Vitest / browser | MSW (`msw/node` `setupServer` with `http.get(...)` handlers) |

```ts
// TS: MSW at the network boundary
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";

const server = setupServer(
  http.get("https://api.test/users/:id", ({ params }) =>
    HttpResponse.json({ id: params.id, name: "Ann" }),
  ),
);
beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => server.resetHandlers());
afterAll(() => server.close());
```

`onUnhandledRequest: "error"` makes any accidental real request fail the test.

## 6. When you do use `unittest.mock`

- Always `autospec`: `mocker.patch("myapp.mail.send", autospec=True)` (pytest-mock) or
  `create_autospec(Sender)`. A plain `Mock()` accepts any attribute and any signature, so typos
  (`assert_called_once_with` vs `assert_called_once_wiht`) and signature drift pass silently.
- Patch where the name is looked up (`myapp.service.send`, not `myapp.mail.send`, if
  `service.py` did `from myapp.mail import send`).
- Async: `AsyncMock` (autospec of an async function produces one automatically).
- Assert on arguments that matter, not on call counts of incidental calls.

```python
def test_signup_sends_welcome_email(mocker):
    send = mocker.patch("myapp.signup.send_email", autospec=True)
    signup("ann@example.com")
    send.assert_called_once_with(to="ann@example.com", template="welcome")
```

TypeScript equivalents: `vi.fn()`, `vi.spyOn(obj, "method")`, `vi.mock("./module")`. Vitest 5
clears mock call history before each test by default (`clearMocks`); implementations set with
`mockReturnValue` persist unless you enable `mockReset`/`restoreMocks`. Prefer
`vi.spyOn(...)` plus `restoreMocks: true` over module-wide `vi.mock` for single functions.

## 7. Smells

| Smell | Meaning | Fix |
|---|---|---|
| More mock setup lines than assertions | Testing wiring, not behaviour | Use a fake, test through a higher seam |
| `assert_called_once()` with no args check | Proves nothing about correctness | Assert on outcome or arguments |
| Mocking the thing under test | Tautology | Delete the test |
| Mocking pandas/polars/SQLAlchemy calls | Couples to library internals | Use real tiny data / real DB |
| Patching 5 targets in one test | Unit has too many dependencies | Refactor: inject a single port |
| Tests break on every refactor while behaviour unchanged | Over-specified interactions | Assert state, not calls |

Sources:
- https://martinfowler.com/articles/mocksArentStubs.html
- https://docs.python.org/3/library/unittest.mock.html#autospeccing
- https://pytest-mock.readthedocs.io/en/latest/
- https://www.python-httpx.org/advanced/transports/#mock-transports
- https://lundberg.github.io/respx/
- https://python.langchain.com/api_reference/core/language_models/langchain_core.language_models.fake_chat_models.GenericFakeChatModel.html
- https://github.com/adamchainz/time-machine
- https://mswjs.io/docs/integrations/node
- https://vitest.dev/guide/mocking
