# Type hints for Python 3.12+ (with 3.13/3.14/3.15 notes)

Goal: annotations that a strict checker (pyright strict / mypy strict) verifies, written in the
modern syntax. Annotations are documentation that cannot go stale.

## Syntax baseline

```python
# BAD (pre-3.9/3.10 style; ruff UP006/UP007/UP035/UP040 flag these)
from typing import Dict, List, Optional, Union, TypeVar, Generic, TypeAlias
T = TypeVar("T")
JsonValue: TypeAlias = Union[str, int, None]
def first(xs: List[T]) -> Optional[T]: ...

# GOOD
type JsonValue = str | int | float | bool | None | list[JsonValue] | dict[str, JsonValue]

def first[T](xs: list[T]) -> T | None:
    return xs[0] if xs else None
```

- Builtin generics: `list[int]`, `dict[str, int]`, `tuple[int, ...]`, `type[Base]`.
- Abstract types from `collections.abc`: `Iterable`, `Iterator`, `Sequence`, `Mapping`,
  `Callable`, `Awaitable`, `AsyncIterator`, `Generator`.
- Accept the most general type, return the most specific: take `Iterable[str]` /
  `Mapping[str, int]`, return `list[str]` / `dict[str, int]`.
- `type X = ...` (PEP 695) is lazily evaluated, so recursive and forward references work without quotes.
- Python 3.14 (PEP 649/749) evaluates all annotations lazily: no more `from __future__ import
  annotations` or quoted forward references in new 3.14+ code. On 3.12/3.13, use quotes or the
  future import only where a forward reference is needed.

## Generics with PEP 695

```python
from collections.abc import Callable, Hashable, Iterable


def group_by[K: Hashable, V](items: Iterable[V], key: Callable[[V], K]) -> dict[K, list[V]]:
    out: dict[K, list[V]] = {}
    for item in items:
        out.setdefault(key(item), []).append(item)
    return out


class Stack[T]:
    def __init__(self) -> None:
        self._items: list[T] = []

    def push(self, item: T) -> None:
        self._items.append(item)

    def pop(self) -> T:
        return self._items.pop()


def clamp[N: (int, float)](x: N, lo: N, hi: N) -> N:   # constrained: exactly int or float
    return max(lo, min(x, hi))


class Registry[T = object]:                              # 3.13+: type parameter default (PEP 696)
    ...
```

- `[T: Bound]` = upper bound; `[T: (A, B)]` = constrained to exactly A or B.
- Variance is inferred for PEP 695 parameters; do not declare `covariant=True` by hand.
- `[**P]` is a ParamSpec, `[*Ts]` a TypeVarTuple.

## Protocol: structural interfaces

```python
from typing import Protocol, runtime_checkable


class SupportsClose(Protocol):
    def close(self) -> None: ...


class Repository[T](Protocol):
    def get(self, id: int) -> T | None: ...
    def add(self, item: T) -> None: ...


def shutdown(resources: list[SupportsClose]) -> None:
    for r in resources:
        r.close()          # any object with close() works; no inheritance needed
```

- Use Protocol when the consumer defines what it needs (dependency inversion, test fakes).
- Keep protocols small (1-3 methods). Big protocols mean you actually want a concrete type.
- `@runtime_checkable` only if you must `isinstance` against it; it checks method names, not signatures.

## TypedDict: typing dicts you do not own

```python
from typing import NotRequired, Required, TypedDict, ReadOnly, Unpack


class Movie(TypedDict):
    title: str
    year: int
    rating: NotRequired[float]          # key may be absent


class Options(TypedDict, total=False):
    timeout: float
    retries: int
    url: Required[str]


class Frozen(TypedDict):
    id: ReadOnly[int]                   # 3.13+: checker forbids assignment


def fetch(**kwargs: Unpack[Options]) -> None:   # typed **kwargs
    ...


fetch(url="https://x", timeout=3.0)
```

- A TypedDict is a plain dict at runtime: no validation. Validate external JSON with pydantic
  (`TypeAdapter(Movie).validate_python(data)` works on TypedDicts too).
- Python 3.15 adds PEP 728 `closed=True` / `extra_items=` to forbid or type extra keys.
- For data you create and own, prefer a dataclass.

## Literal, enums, LiteralString

```python
from typing import Literal, LiteralString, assert_never

type Mode = Literal["r", "w", "a"]


def open_log(mode: Mode) -> None: ...


def handle(status: Literal["ok", "error"]) -> int:
    match status:
        case "ok":
            return 0
        case "error":
            return 1
        case _:
            assert_never(status)        # checker errors if a new literal is added and not handled


def run_query(sql: LiteralString, *params: object) -> None: ...  # rejects f-strings built from user input
```

## Self, override, final

```python
from typing import Self, final, override


class Builder:
    def __init__(self) -> None:
        self.parts: list[str] = []

    def add(self, part: str) -> Self:   # subclasses keep their own type when chaining
        self.parts.append(part)
        return self

    @classmethod
    def empty(cls) -> Self:
        return cls()


class HtmlBuilder(Builder):
    @override                            # checker errors if the base method is renamed
    def add(self, part: str) -> Self:
        return super().add(f"<p>{part}</p>")


@final
class Config: ...                        # cannot be subclassed
```

## Overloads

Use `@overload` when the return type depends on argument values/types and a union would force
callers to narrow.

```python
from typing import Literal, overload


@overload
def load(path: str, *, raw: Literal[True]) -> bytes: ...
@overload
def load(path: str, *, raw: Literal[False] = ...) -> str: ...
def load(path: str, *, raw: bool = False) -> str | bytes:
    with open(path, "rb") as f:
        data = f.read()
    return data if raw else data.decode("utf-8")
```

Do not overload when a generic `[T]` expresses the relation.

## Callables and decorators (ParamSpec)

```python
import functools
import time
from collections.abc import Awaitable, Callable


def timed[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    @functools.wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        start = time.perf_counter()
        try:
            return fn(*args, **kwargs)
        finally:
            print(f"{fn.__name__}: {time.perf_counter() - start:.3f}s")
    return wrapper


def retry[**P, R](times: int) -> Callable[[Callable[P, Awaitable[R]]], Callable[P, Awaitable[R]]]:
    def deco(fn: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        @functools.wraps(fn)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            for attempt in range(times):
                try:
                    return await fn(*args, **kwargs)
                except ConnectionError:
                    if attempt == times - 1:
                        raise
            raise AssertionError("unreachable")
        return wrapper
    return deco
```

## Narrowing: TypeIs over TypeGuard

```python
from typing import TypeGuard, TypeIs


class Cat: ...
class Dog: ...


def is_cat(pet: Cat | Dog) -> TypeIs[Cat]:      # true branch: Cat, else branch: Dog
    # must return True exactly when the value is a Cat, or the else-narrowing lies
    return isinstance(pet, Cat)


def is_str_list(val: list[object]) -> TypeGuard[list[str]]:
    # list[str] is not a subtype of list[object] (invariance), so TypeIs is rejected here
    return all(isinstance(x, str) for x in val)
```

`TypeIs` (3.13+, `typing_extensions` before) narrows in both branches and is what you usually
want. `TypeGuard` only narrows the true branch and allows non-subtype targets.

Prefer built-in narrowing first: `isinstance`, `is None`, `in` on Literal, `match`.

## Escape hatches, in order of preference

1. Fix the type (better annotation, overload, generic).
2. `cast(T, value)` with a comment why it is true.
3. `# pyright: ignore[reportXxx]` / `# type: ignore[code]` with a reason.
4. `Any` - contagious; it silently disables checking downstream. Use `object` when you mean
   "anything, and I will narrow before use".

## Runtime vs static

- `TYPE_CHECKING` imports avoid import cycles and runtime cost; ruff TC rules manage them.
  Pydantic, FastAPI, SQLAlchemy and dataclass-like libraries need some annotations at runtime:
  keep those imports real (ruff `TC` has `runtime-evaluated-base-classes` settings for this).
- `typing.get_type_hints()` / `annotationlib.get_annotations()` (3.14) to read annotations.
- `typing_extensions` backports new features (`TypeIs`, `ReadOnly`, `override`) to older Pythons.

## Pitfalls

- `def f(x: list[float])` and passing `list[int]`: `list` is invariant -> error. Accept
  `Sequence[float]` (covariant) when you only read.
- `Optional[X]` does not mean "optional argument"; it means "may be None". Default values make
  arguments optional.
- `dict` return types with heterogeneous values (`dict[str, Any]`) - make a dataclass/TypedDict.
- `@property` returning a mutable internal list leaks mutability; return `Sequence[T]` or a tuple.
- Annotating `self` or `cls`: unnecessary; use `Self` for return types.

Sources:
- https://typing.python.org/en/latest/
- https://docs.python.org/3/library/typing.html
- https://peps.python.org/pep-0695/
- https://peps.python.org/pep-0696/
- https://peps.python.org/pep-0742/
- https://peps.python.org/pep-0649/
- https://peps.python.org/pep-0728/
- https://docs.python.org/3/whatsnew/3.14.html
