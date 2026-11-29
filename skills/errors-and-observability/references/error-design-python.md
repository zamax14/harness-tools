# Error design in Python (3.12+)

## 1. Exceptions vs return values

Default: raise exceptions for failures; return `None` or a small union only when "no result"
is a normal outcome the caller must branch on.

```python
# GOOD: a miss is expected; the type forces the caller to handle it
def find_user(email: str) -> User | None:
    return session.scalar(select(User).where(User.email == email))

# GOOD: a broken invariant is exceptional
def get_user(user_id: int) -> User:
    user = session.get(User, user_id)
    if user is None:
        raise UserNotFound(user_id)
    return user
```

```python
# BAD: sentinel values that look like data
def get_price(sku: str) -> float:
    try:
        return lookup(sku)
    except KeyError:
        return -1.0  # caller sums -1.0 into an invoice
```

Rule of thumb: if every caller would immediately write `if result is error: raise`, it should
have been an exception. If most callers handle the miss locally, return a value.

A full `Result[T, E]` type is rarely worth it in Python: no `?` operator, no exhaustiveness
for most checkers on custom classes. If you need typed outcomes for several cases, use a
small union of dataclasses and `match`:

```python
from dataclasses import dataclass

@dataclass(frozen=True, slots=True)
class Parsed:
    value: int

@dataclass(frozen=True, slots=True)
class Invalid:
    reason: str

def parse_qty(raw: str) -> Parsed | Invalid:
    if not raw.isdigit():
        return Invalid(f"not a number: {raw!r}")
    return Parsed(int(raw))

match parse_qty(form["qty"]):
    case Parsed(value=n):
        add_to_cart(n)
    case Invalid(reason=r):
        show_error(r)
```

## 2. A domain error hierarchy

Group errors by what the caller (and the HTTP boundary) does differently. Keep the tree flat:
one base, 4-8 categories, concrete leaves only where a caller catches them specifically.

```python
# app/errors.py
class AppError(Exception):
    """Base for every error the application raises on purpose."""

    code: str = "app_error"          # stable machine-readable id, part of the API contract
    def __init__(self, message: str, **context: object) -> None:
        super().__init__(message)
        self.context = context        # structured data for logs and problem details

class NotFound(AppError):
    code = "not_found"

class Conflict(AppError):
    code = "conflict"

class InvalidInput(AppError):
    code = "invalid_input"

class PermissionDenied(AppError):
    code = "permission_denied"

class DependencyUnavailable(AppError):
    """An upstream (DB, API, queue) failed in a way that may be transient."""
    code = "dependency_unavailable"

# leaves only where something catches them specifically
class OrderNotFound(NotFound):
    code = "order_not_found"
    def __init__(self, order_id: int) -> None:
        super().__init__(f"order {order_id} not found", order_id=order_id)

class InsufficientStock(Conflict):
    code = "insufficient_stock"
```

Anti-patterns:

- `class MyError(Exception): pass` per function: nobody catches them, the hierarchy is noise.
- Inheriting from `ValueError`/`KeyError` for domain errors: a stray `except KeyError` around
  a dict lookup will then silently catch your domain error.
- Putting HTTP status codes in the domain layer. The boundary maps `NotFound -> 404`.
- Error messages with user-facing copy baked in; keep the message for developers and map
  `code` to user copy at the edge (and i18n there).

## 3. Never swallow

```python
# BAD: the failure vanishes; the job "succeeds" with missing rows
for row in rows:
    try:
        import_row(row)
    except Exception:
        pass

# BAD: logged, then continues as if fine, with no signal upstream
try:
    charge(card)
except Exception as e:
    print(e)

# GOOD: catch only what you can handle, record it, and surface the outcome
failed: list[tuple[int, str]] = []
for i, row in enumerate(rows):
    try:
        import_row(row)
    except InvalidInput as exc:
        failed.append((i, str(exc)))
if failed:
    log.warning("import.partial_failure", failed=len(failed), first=failed[:5])
```

Allowed broad catches, all of which must log with the traceback and either re-raise or
convert to a well-defined failure:

- the request/exception handler of a web framework;
- the per-message loop of a worker (log, nack/dead-letter, continue with the next message);
- `main()` of a CLI (log, exit non-zero).

`contextlib.suppress(FileNotFoundError)` is fine when "absent" is truly a non-event
(e.g. deleting a temp file). It is not a general-purpose silencer.

## 4. Wrap with context: `raise ... from`

```python
# BAD: original cause lost, or chained implicitly as "During handling ... another exception"
try:
    resp = client.get(f"/orders/{order_id}")
    resp.raise_for_status()
except httpx.HTTPStatusError:
    raise OrderNotFound(order_id)

# GOOD: explicit chain preserved in __cause__ and in the traceback
try:
    resp = client.get(f"/orders/{order_id}")
    resp.raise_for_status()
except httpx.HTTPStatusError as exc:
    if exc.response.status_code == 404:
        raise OrderNotFound(order_id) from exc
    raise DependencyUnavailable("orders api failed", status=exc.response.status_code) from exc
```

Use `from None` only when the cause is noise for the reader *and* contains nothing useful
(e.g. translating a `KeyError` from your own dict lookup into a clean error message).

Translate at module boundaries: the `orders` client module raises `OrderNotFound` /
`DependencyUnavailable`; callers never see `httpx` exceptions. This is what lets you swap
the transport without touching business code.

## 5. `add_note` for context without a new type (3.11+)

```python
def load_all(paths: list[Path]) -> list[Config]:
    out = []
    for p in paths:
        try:
            out.append(parse_config(p.read_text()))
        except ValueError as exc:
            exc.add_note(f"while parsing {p}")
            raise
    return out
```

The note is printed with the traceback and is available on `exc.__notes__`. Prefer it over
re-wrapping when the type is already right and you only need to add *where*.

## 6. `ExceptionGroup` and `except*`

`asyncio.TaskGroup` raises an `ExceptionGroup` if any child fails. Handle by type with
`except*` (each clause sees the sub-group of matching exceptions):

```python
import asyncio

async def refresh_all(ids: list[int]) -> None:
    try:
        async with asyncio.TaskGroup() as tg:
            for i in ids:
                tg.create_task(refresh(i))
    except* DependencyUnavailable as eg:
        log.warning("refresh.upstream_down", count=len(eg.exceptions))
        raise
    except* InvalidInput as eg:
        for exc in eg.exceptions:
            log.info("refresh.skipped", reason=str(exc), **exc.context)
```

Raise your own group when reporting several independent failures at once (batch validation):

```python
errors = [InvalidInput(f"row {i}: {msg}") for i, msg in problems]
if errors:
    raise ExceptionGroup("batch rejected", errors)
```

Pitfall: a plain `except DependencyUnavailable:` does **not** match an `ExceptionGroup`
containing one. Code that awaits a `TaskGroup` must use `except*`.

## 7. Cleanup and resources

- Use `with` / `async with` for anything that must be released; `try/finally` only when no
  context manager exists.
- Never `return` inside `finally` — it silently discards the in-flight exception
  (3.14 emits a `SyntaxWarning` for this, PEP 765).
- Do not catch `BaseException` (or `asyncio.CancelledError`, `KeyboardInterrupt`) unless you
  re-raise. Swallowing `CancelledError` breaks task cancellation and timeouts.

```python
# BAD: swallows cancellation; asyncio.timeout() around this never fires properly
try:
    await work()
except BaseException:
    log.error("failed")

# GOOD
try:
    await work()
except asyncio.CancelledError:
    await cleanup()
    raise
```

## 8. Assertions vs errors

`assert` is for internal invariants in development and tests; it is stripped by `python -O`.
Never use it to validate input or enforce authorization.

```python
# BAD
assert user.is_admin, "forbidden"

# GOOD
if not user.is_admin:
    raise PermissionDenied("admin required", user_id=user.id)
```

## 9. Validation errors from pydantic

Let `pydantic.ValidationError` happen at the edge (FastAPI does this for request bodies and
returns 422). Inside services, when you construct models from external data (files, queues,
third-party APIs), catch it once and translate:

```python
from pydantic import ValidationError

try:
    event = OrderEvent.model_validate_json(raw)
except ValidationError as exc:
    raise InvalidInput("bad order event", errors=exc.errors(include_url=False)) from exc
```

## 10. Testing error paths

```python
import pytest

def test_get_user_missing_raises():
    with pytest.raises(UserNotFound) as info:
        get_user(999)
    assert info.value.context == {"user_id": 999}

def test_chain_preserved(httpx_mock):  # fixture from the pytest-httpx plugin
    httpx_mock.add_response(status_code=503)
    with pytest.raises(DependencyUnavailable) as info:
        fetch_order(1)
    assert isinstance(info.value.__cause__, httpx.HTTPStatusError)
```

For groups, use `pytest.RaisesGroup` (pytest 8.4+):

```python
with pytest.RaisesGroup(InvalidInput, InvalidInput):
    validate_batch(bad_rows)
```

## Checklist

- [ ] No bare `except:` / `except Exception: pass` anywhere (`ruff` rules `E722`, `BLE001`, `S110`, `TRY` family).
- [ ] Every `raise` inside `except` uses `from exc` (ruff `B904`).
- [ ] Domain errors inherit from one `AppError`; none inherit from builtin `ValueError`/`KeyError`.
- [ ] No HTTP or framework imports in domain modules.
- [ ] `CancelledError` is never swallowed.
- [ ] Broad catches exist only at top-level boundaries, and they log with traceback.

Sources:
- https://docs.python.org/3/tutorial/errors.html
- https://docs.python.org/3/library/exceptions.html#exception-groups
- https://docs.python.org/3/library/exceptions.html#BaseException.add_note
- https://peps.python.org/pep-0654/
- https://peps.python.org/pep-0765/
- https://docs.pytest.org/en/stable/how-to/assert.html#assertions-about-expected-exceptions
- https://docs.astral.sh/ruff/rules/raise-without-from-inside-except/
