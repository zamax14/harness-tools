# Idioms and anti-patterns

Everyday Python that reviewers expect. Each section: the default, then what to avoid and why.

## Files and paths: pathlib

```python
from pathlib import Path

ROOT = Path(__file__).resolve().parent          # module-relative, not cwd-relative

config = ROOT / "config" / "app.toml"
text = config.read_text(encoding="utf-8")       # always pass encoding (UTF-8 is only the
                                                # default from 3.15, PEP 686)
for csv_path in sorted(ROOT.glob("data/**/*.csv")):
    ...
out = ROOT / "out" / f"{config.stem}.json"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text("{}", encoding="utf-8")

tmp = out.with_suffix(".tmp")
tmp.write_bytes(b"...")
tmp.replace(out)                                # atomic rename on the same filesystem
```

Avoid `os.path.join`, string concatenation of paths, and `open()` without `encoding` for text.
Use `tempfile.TemporaryDirectory()` / pytest `tmp_path`, never hardcoded `/tmp/x`.

## Resources: context managers

```python
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, suppress
import sqlite3


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Cursor]:
    cur = conn.cursor()
    try:
        yield cur
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        cur.close()


with open("a.txt", encoding="utf-8") as a, open("b.txt", "w", encoding="utf-8") as b:
    b.write(a.read())

with ExitStack() as stack:                       # dynamic number of resources
    files = [stack.enter_context(open(p, encoding="utf-8")) for p in ["x", "y"]]

with suppress(FileNotFoundError):                # explicit, narrow "ignore this error"
    Path("stale.lock").unlink()
```

- Every file, socket, lock, DB connection, HTTP client: `with` / `async with`.
- `@contextmanager` generator: put `yield` inside `try/finally` or cleanup is skipped on error.
- Async versions: `contextlib.asynccontextmanager`, `AsyncExitStack`.

## Iteration: generators, itertools, comprehensions

```python
import itertools
from collections import Counter, defaultdict, deque
from collections.abc import Iterable, Iterator


def read_records(path: Path) -> Iterator[dict[str, str]]:     # lazy: constant memory
    with path.open(encoding="utf-8") as f:
        header = next(f).rstrip("\n").split(",")
        for line in f:
            yield dict(zip(header, line.rstrip("\n").split(","), strict=True))


for batch in itertools.batched(range(10_000), 500):          # 3.12+: tuples of up to 500
    ...

pairs = list(itertools.pairwise([1, 2, 4, 7]))               # [(1,2),(2,4),(4,7)]
flat = list(itertools.chain.from_iterable([[1, 2], [3]]))
for key, grp in itertools.groupby(sorted(rows, key=k), key=k):   # groupby needs sorted input
    ...
counts = Counter(words).most_common(10)
by_user: defaultdict[str, list[int]] = defaultdict(list)
last_100 = deque(maxlen=100)

for i, (a, b) in enumerate(zip(xs, ys, strict=True)):        # strict=True: length mismatch raises
    ...
```

- Comprehensions for building collections; a plain `for` loop when there are side effects or
  more than one `if`/`for` clause.
- `any()` / `all()` / `next((x for x in xs if pred(x)), None)` instead of flag variables.
- `sum`, `min`, `max` take generators directly: `sum(x.size for x in files)`.
- Generators are single-use; materialize with `list()` if you iterate twice.
- `yield from` to delegate to a sub-generator.

## functools

```python
from functools import cache, cached_property, lru_cache, partial, reduce, singledispatch, wraps


@lru_cache(maxsize=1024)            # bounded; arguments must be hashable
def parse_rule(text: str) -> Rule: ...


@cache                              # unbounded: only for small, finite input domains
def fib(n: int) -> int:
    return n if n < 2 else fib(n - 1) + fib(n - 2)


class Report:
    @cached_property                # computed once per instance (needs __dict__, not slots)
    def summary(self) -> str: ...


@singledispatch
def render(obj: object) -> str:
    raise TypeError(type(obj))

@render.register
def _(obj: int) -> str:
    return f"int:{obj}"
```

Pitfalls: `lru_cache` on methods keeps `self` alive (memory leak) - cache a module-level function
or use `cached_property`; caching functions with side effects or that depend on time/IO state.

## Exceptions

```python
# BAD
try:
    data = load(path)
except:                             # catches KeyboardInterrupt/SystemExit too (E722)
    pass

try:
    user = repo.get(uid)
except Exception:                   # hides bugs (BLE001); and swallowing = silent data loss
    user = None

# GOOD
class ConfigError(Exception):
    """Raised when configuration cannot be loaded."""


def load_config(path: Path) -> Config:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ConfigError(f"config not found: {path}") from exc    # keep the cause
    try:
        return Config.model_validate_json(raw)
    except ValidationError as exc:
        raise ConfigError(f"invalid config {path}: {exc}") from exc
```

- Catch the narrowest exception you can handle. Let the rest propagate to one top-level handler
  that logs with `logger.exception(...)`.
- Keep `try` bodies minimal; use `else:` for code that should run only on success.
- One project exception base (`class AcmeError(Exception)`) with specific subclasses; callers can
  catch the base.
- `raise ... from exc` to chain, `from None` only to deliberately hide an irrelevant cause.
- `ExceptionGroup` / `except*` for errors from `TaskGroup` (see async reference).
- Add context without wrapping: `exc.add_note(f"while processing {row_id}")`.
- 3.14 allows `except A, B:` without parentheses (PEP 758) when there is no `as`; keep the
  parentheses if you support 3.12/3.13.
- Never use `assert` for runtime validation of input: `python -O` strips asserts.

## Logging

```python
import logging

logger = logging.getLogger(__name__)


def process(order_id: int) -> None:
    logger.info("processing order %s", order_id)        # lazy formatting; not f-strings
    try:
        ...
    except PaymentError:
        logger.exception("payment failed for order %s", order_id)   # includes traceback
        raise


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
```

Libraries never call `basicConfig` or add handlers; applications configure logging once at startup.

## Time

```python
import time
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

now = datetime.now(UTC)                                  # BAD: datetime.utcnow() (naive, deprecated)
local = now.astimezone(ZoneInfo("America/Mexico_City"))
deadline = now + timedelta(hours=2)
elapsed_start = time.monotonic()                         # durations: monotonic, not wall clock
```

Store and compute in UTC; convert to local only for display.

## Common anti-patterns

| Anti-pattern | Problem | Fix |
|--------------|---------|-----|
| `def f(items=[])` | default shared across calls (B006) | `items: list[str] \| None = None` then `if items is None: items = []`, or a dataclass `default_factory` |
| `def f(ts=datetime.now())` | evaluated once at import (B008) | default `None`, compute inside |
| `if x == None` / `if x == True` | wrong for overloaded `__eq__` | `if x is None`, `if x` |
| `type(x) == Foo` | breaks subclasses | `isinstance(x, Foo)` |
| `for i in range(len(xs))` | index noise | `for x in xs` / `enumerate(xs)` |
| `d.keys()` membership / `if k in d.keys()` | redundant | `if k in d` |
| `try: d[k] except KeyError` for defaults | noisy | `d.get(k, default)` / `setdefault` |
| `s = ""` + `s += ...` in loop | quadratic | `"".join(parts)` |
| `from x import *` | namespace pollution, breaks tools | explicit imports |
| global mutable state | hidden coupling, test bleed | pass dependencies explicitly |
| `subprocess.run(cmd, shell=True)` with input | command injection (S602) | list args: `subprocess.run(["git", "log", ref], check=True)` |
| `pickle.load` / `yaml.load` on untrusted data | arbitrary code execution | `json`, `yaml.safe_load` |
| `random` for tokens | predictable | `secrets.token_urlsafe(32)` |
| `eval` / `exec` on input | code execution | `ast.literal_eval` or a parser |
| catching and returning `None` | caller cannot tell failure from absence | raise, or return a typed result |
| long `if/elif` on type or string | brittle | `match`, dict dispatch, `singledispatch` |

## Structural pattern matching

```python
match event:
    case {"type": "click", "x": int(x), "y": int(y)}:
        handle_click(x, y)
    case {"type": "key", "key": str(k)} if k.isprintable():
        handle_key(k)
    case Point(x=0, y=0):
        origin()
    case _:
        raise ValueError(f"unknown event {event!r}")
```

Use `match` for destructuring shapes; for simple value dispatch a dict is often clearer.

## Module layout

- `if __name__ == "__main__":` only calls `main()`; logic lives in importable functions.
- No work at import time (network, file reads, heavy computation); 3.15 `lazy import` (PEP 810)
  helps startup of CLIs that import heavy optional modules.
- Keep `__init__.py` small; re-export the public API explicitly with `__all__` in libraries.
- Constants in `UPPER_CASE`; "private" helpers prefixed `_`.

Sources:
- https://docs.python.org/3/library/pathlib.html
- https://docs.python.org/3/library/contextlib.html
- https://docs.python.org/3/library/itertools.html
- https://docs.python.org/3/library/functools.html
- https://docs.python.org/3/tutorial/errors.html
- https://docs.python.org/3/howto/logging.html
- https://peps.python.org/pep-0686/
- https://peps.python.org/pep-0758/
- https://peps.python.org/pep-0810/
- https://docs.astral.sh/ruff/rules/
