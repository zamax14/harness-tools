# Data modeling: dataclasses, pydantic, attrs, TypedDict, enums

Rule of thumb: validate at the edges (pydantic), use plain typed objects inside (dataclasses).
Versions: pydantic 2.14, attrs 26.

## Choosing

| Tool | Validation | Speed to construct | Use for |
|------|-----------|--------------------|---------|
| `@dataclass(frozen=True, slots=True)` | none (types not enforced) | fastest, stdlib | domain objects, value objects, internal results |
| pydantic `BaseModel` | full, with coercion | fast (Rust core), slower than dataclass | HTTP bodies, config, JSON/CSV/LLM output, anything untrusted |
| pydantic `TypeAdapter(T)` | full | - | validating a `list[Dataclass]`, `TypedDict`, union without a wrapper model |
| attrs `@define` | optional validators/converters | fast | libraries wanting validators without pydantic, `__slots__` by default |
| `TypedDict` | none | it is a dict | typing JSON-like dicts, `**kwargs` |
| `NamedTuple` | none | fast | tuple-compatible records (unpacking, legacy APIs) |
| msgspec `Struct` | full | fastest decode | hot-path JSON/msgpack decoding of trusted schemas |

Do not mix: one model type per layer. Converting at the boundary is cheap and explicit.

## Dataclasses

```python
from dataclasses import KW_ONLY, dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class Money:
    amount: Decimal
    currency: str

    def __post_init__(self) -> None:          # cheap invariants only
        if len(self.currency) != 3:
            raise ValueError(f"bad currency {self.currency!r}")

    def __add__(self, other: "Money") -> "Money":
        if other.currency != self.currency:
            raise ValueError("currency mismatch")
        return Money(self.amount + other.amount, self.currency)


@dataclass(slots=True, kw_only=True)
class Order:
    id: int
    items: list[str] = field(default_factory=list)         # never `items: list[str] = []`
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    note: str | None = None


order = Order(id=1)
shipped = replace(order, note="shipped")      # copy with changes; works on frozen too
```

- `frozen=True` for value objects: hashable, safe as dict keys, no aliasing bugs.
- `slots=True`: less memory, attribute typos raise `AttributeError`.
- `kw_only=True` (or `_: KW_ONLY` marker) for classes with more than ~3 fields: call sites stay
  readable and field reordering is safe.
- `field(default_factory=...)` for any mutable or time-dependent default.
- Dataclasses do not validate types. `Money(amount="10", currency="USD")` succeeds. If the data
  is untrusted, validate with pydantic first.
- `dataclasses.asdict` deep-copies recursively and is slow; for serialization at an API edge use
  pydantic.

## Pydantic v2

```python
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, EmailStr, Field, TypeAdapter, field_validator, model_validator


class UserIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)

    email: EmailStr                                 # needs `pydantic[email]`
    name: Annotated[str, Field(min_length=1, max_length=100)]
    age: Annotated[int, Field(ge=0, le=150)] | None = None
    role: Literal["admin", "member"] = "member"
    tags: list[str] = []                            # safe in pydantic: defaults are copied

    @field_validator("name")
    @classmethod
    def no_digits(cls, v: str) -> str:
        if any(c.isdigit() for c in v):
            raise ValueError("name must not contain digits")
        return v

    @model_validator(mode="after")
    def admin_has_age(self) -> Self:
        if self.role == "admin" and self.age is None:
            raise ValueError("admins must declare age")
        return self


user = UserIn.model_validate({"email": "a@b.co", "name": " Ana "})
payload = user.model_dump(mode="json", exclude_none=True)      # JSON-safe dict
raw = user.model_dump_json()                                   # straight to str, fastest

events = TypeAdapter(list[UserIn]).validate_json(b'[{"email":"a@b.co","name":"x"}]')
```

v1 -> v2 names (v1 API is gone from FastAPI and deprecated in pydantic):

| v1 | v2 |
|----|----|
| `class Config:` | `model_config = ConfigDict(...)` |
| `.dict()` / `.json()` | `.model_dump()` / `.model_dump_json()` |
| `parse_obj` / `parse_raw` | `model_validate` / `model_validate_json` |
| `@validator` / `@root_validator` | `@field_validator` / `@model_validator` |
| `orm_mode = True` | `from_attributes=True` |
| `Field(regex=...)` | `Field(pattern=...)` |
| `__fields__` | `model_fields` (on the class) |
| `parse_obj_as(T, x)` | `TypeAdapter(T).validate_python(x)` |

Pydantic practices:

- `extra="forbid"` on input models so typos in client payloads fail loudly.
- `model_validate_json(bytes)` is faster than `json.loads` + `model_validate`.
- Strict mode (`ConfigDict(strict=True)` or `Field(strict=True)`) when coercion (`"1"` -> `1`)
  is wrong for your domain.
- Use `Annotated[...]` type aliases to reuse constraints: `type Slug = Annotated[str, Field(pattern=r"^[a-z0-9-]+$")]`.
- Settings: `pydantic-settings` `BaseSettings` (see the fastapi skill's models-settings reference).
- Do not put business logic or I/O in validators; they run on every construction.

## attrs

```python
import attrs


@attrs.define(frozen=True)              # slots=True by default
class Point:
    x: float = attrs.field(converter=float)
    y: float = attrs.field(converter=float, validator=attrs.validators.ge(0))
```

Pick attrs over dataclasses when you need converters/validators but not pydantic's parsing and
serialization; otherwise stdlib dataclasses avoid a dependency.

## Enums

```python
from enum import Enum, IntFlag, StrEnum, auto


class Status(StrEnum):
    PENDING = auto()        # value "pending"
    PAID = auto()
    REFUNDED = auto()


class Perm(IntFlag):
    READ = auto()
    WRITE = auto()
    ADMIN = READ | WRITE


assert Status("paid") is Status.PAID
assert f"{Status.PAID}" == "paid"             # StrEnum formats as its value
```

- `StrEnum` (3.11+) for anything serialized to JSON/DB: values are real strings.
- Compare with `is` or `==` against members, never against raw strings scattered in code.
- `match status: case Status.PAID: ...` plus `assert_never` gives exhaustiveness checks.
- `Literal["a", "b"]` is lighter when the set is only used in type hints and never iterated.
- Plain `Enum` with arbitrary values when values are not meaningful outside Python.

## NamedTuple

```python
from typing import NamedTuple


class Row(NamedTuple):
    name: str
    score: float
```

Only when tuple behavior is required (unpacking, indexing, `csv.writer`). Otherwise a frozen
dataclass avoids accidental `row[0]` coupling and tuple equality surprises
(`Row("a", 1) == ("a", 1)` is True).

## Anti-patterns

```python
# BAD: dict soup - typos are runtime KeyErrors, no IDE help, no checker help
def total(order: dict) -> float:
    return sum(i["price"] * i["qty"] for i in order["items"])

# GOOD
@dataclass(frozen=True, slots=True)
class Line:
    price: Decimal
    qty: int

def total(lines: Sequence[Line]) -> Decimal:
    return sum((ln.price * ln.qty for ln in lines), start=Decimal(0))
```

- Pydantic models as domain entities with methods that do I/O: couples validation to
  persistence. Keep them as DTOs.
- One giant model reused for create, update and read: split `UserCreate`, `UserUpdate`
  (all fields optional), `UserRead` so each has correct required fields.
- `float` for money: use `Decimal` (or integer cents).
- Mutable class attributes on regular classes (`class A: items = []`) are shared across
  instances (ruff RUF012).

Sources:
- https://docs.python.org/3/library/dataclasses.html
- https://docs.python.org/3/library/enum.html
- https://docs.pydantic.dev/latest/concepts/models/
- https://docs.pydantic.dev/latest/concepts/validators/
- https://docs.pydantic.dev/latest/migration/
- https://www.attrs.org/en/stable/
- https://jcristharif.com/msgspec/
