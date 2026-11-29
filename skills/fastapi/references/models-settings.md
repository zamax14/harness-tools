# Pydantic v2 models and pydantic-settings

Pydantic 2.14 / pydantic-settings 2.16. FastAPI dropped `pydantic.v1` support in 0.128; any
`class Config:`, `.dict()`, `.parse_obj()`, `@validator`, `orm_mode` is wrong code to generate.

## v1 -> v2 quick map

| v1 (never write) | v2 |
|---|---|
| `class Config: orm_mode = True` | `model_config = ConfigDict(from_attributes=True)` |
| `.dict()`, `.json()` | `.model_dump()`, `.model_dump_json()` |
| `Model.parse_obj(d)`, `parse_raw(s)` | `Model.model_validate(d)`, `model_validate_json(s)` |
| `Model.from_orm(obj)` | `Model.model_validate(obj)` with `from_attributes=True` |
| `@validator("x")` | `@field_validator("x")` (classmethod) |
| `@root_validator` | `@model_validator(mode="before" | "after")` |
| `Field(..., regex=)` | `Field(pattern=)` |
| `.copy(update=)` | `.model_copy(update=)` |
| `__fields__` | `Model.model_fields` (on the class) |
| `parse_obj_as(list[X], data)` | `TypeAdapter(list[X]).validate_python(data)` |
| `from pydantic import BaseSettings` | `from pydantic_settings import BaseSettings` |

## Schema families per resource

```python
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")  # typos in client payloads become 422, not silent drops

    email: EmailStr
    name: Name
    password: Annotated[str, Field(min_length=12, max_length=128)]


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    # PATCH: apply only what the client sent
    # changes = body.model_dump(exclude_unset=True)


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    name: str
    created_at: datetime
```

Why separate classes: `UserRead` never has `password`; `UserCreate` never accepts `id`. One shared
`User` model with optional fields leaks data or accepts fields clients must not set.

PATCH semantics: `model_dump(exclude_unset=True)` distinguishes "omitted" from "sent null". Since
FastAPI 0.151 an explicit JSON `null` is validated as `None` even if a default exists, so
non-nullable fields reject `null`; clients wanting the default must omit the field.

```python
# BAD: overwrites every column with None for fields the client did not send
for k, v in body.model_dump().items():
    setattr(user, k, v)

# GOOD
for k, v in body.model_dump(exclude_unset=True).items():
    setattr(user, k, v)
```

## Validators

```python
from typing import Self

from pydantic import BaseModel, field_validator, model_validator


class DateRange(BaseModel):
    start: date
    end: date

    @field_validator("start", "end", mode="after")
    @classmethod
    def not_ancient(cls, v: date) -> date:
        if v.year < 2000:
            raise ValueError("dates before 2000 are not supported")
        return v

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.end < self.start:
            raise ValueError("end must be on or after start")
        return self
```

- Raise `ValueError` (or `PydanticCustomError`) inside validators, never `HTTPException`; FastAPI
  turns validation errors into 422 with the field location.
- Prefer declarative constraints (`Field(ge=0)`, `StringConstraints`, `Literal[...]`) over
  validators: they appear in OpenAPI, validators do not.
- Reusable constrained types belong in `Annotated` aliases (`PositiveCents = Annotated[int, Field(ge=0)]`).
- Defaults are not validated unless `Field(validate_default=True)`; FastAPI 0.148 aligned
  query/header/form defaults with this rule.

## Serialization

```python
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, computed_field, field_serializer


class Money(BaseModel):
    cents: int
    currency: Literal["USD", "EUR", "MXN"]
    as_of: datetime

    @computed_field  # included in output and in the OpenAPI response schema
    @property
    def display(self) -> str:
        return f"{self.cents / 100:.2f} {self.currency}"

    @field_serializer("as_of", when_used="json")
    def iso_utc(self, v: datetime) -> str:
        return v.astimezone(UTC).isoformat()
```

- Use `Decimal` (not `float`) for money if not storing integer minor units; Pydantic serializes
  `Decimal` as a string in JSON mode.
- Aliases for camelCase APIs: `model_config = ConfigDict(alias_generator=to_camel,
  populate_by_name=True)` (`from pydantic.alias_generators import to_camel`). FastAPI uses
  `by_alias=True` for responses by default.
- Avoid `Any` and bare `dict` in schemas: OpenAPI shows nothing useful and nothing is validated.

## Generics (PEP 695)

```python
class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None


@router.get("")
async def list_items(...) -> Page[ItemRead]: ...
```

Works with Pydantic 2.14 on Python 3.12+; OpenAPI shows `Page_ItemRead_`. Parametrize at the use
site (`Page[ItemRead](items=..., next_cursor=...)`) so validation applies the inner type.

## Discriminated unions

```python
class Card(BaseModel):
    kind: Literal["card"]
    last4: str

class Bank(BaseModel):
    kind: Literal["bank"]
    iban: str

Payment = Annotated[Card | Bank, Field(discriminator="kind")]
```

The discriminator gives O(1) dispatch, a precise error ("kind: input should be 'card' or 'bank'")
and a `oneOf` + `discriminator` in OpenAPI. Undiscriminated unions try each member left to right.

## Settings (pydantic-settings)

```python
from functools import lru_cache

from pydantic import Field, PostgresDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="APP_",
        env_file=".env",            # dev convenience; real envs use env vars / secrets
        env_nested_delimiter="__",  # APP_SMTP__HOST -> settings.smtp.host
        extra="ignore",
    )

    database_url: PostgresDsn
    jwt_secret: SecretStr
    access_token_minutes: int = Field(default=15, ge=1)
    cors_origins: list[str] = []    # env value is JSON: APP_CORS_ORIGINS='["https://a.com"]'
    debug: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()  # pyright: ignore[reportCallIssue] if required fields have no default
```

Rules:
- One `Settings` instance per process via `@lru_cache`. Access it with `get_settings()` (or a
  `SettingsDep = Annotated[Settings, Depends(get_settings)]`) so tests can override it with
  `app.dependency_overrides[get_settings] = lambda: Settings(...)` or `get_settings.cache_clear()`.
- Required secrets have no default; startup fails fast if they are missing. Do not default
  `jwt_secret` to a real-looking value in production code.
- `SecretStr` keeps secrets out of `repr()`, logs and tracebacks; read with `.get_secret_value()`
  only at the point of use.
- Never commit `.env`; commit `.env.example` with dummy values.
- Docker/Kubernetes secrets as files: `SettingsConfigDict(secrets_dir="/run/secrets")`.
- `PostgresDsn` validates the URL; pass `str(settings.database_url)` to SQLAlchemy.

## Pitfalls

- Mutable defaults are safe in Pydantic (`tags: list[str] = []` is copied per instance), unlike
  dataclasses - but prefer `Field(default_factory=list)` for clarity in shared code.
- `model_validate(orm_obj)` on a lazy relationship in async SQLAlchemy raises `MissingGreenlet`:
  eager-load what the schema needs (see the `databases` skill) or exclude the field.
- `extra="forbid"` on a response model does not reject extra ORM attributes: with
  `from_attributes` only declared fields are read. It does reject extra keys in returned dicts.
- `datetime` without tz: declare `AwareDatetime` for inputs that must carry an offset.
- Re-validating responses costs CPU: returning an already-built `ItemRead` from a handler typed
  `-> ItemRead` is cheap; returning a dict forces full validation.

## Checklist

- [ ] No v1 API anywhere (`grep -rE "orm_mode|\.dict\(|@validator|parse_obj"`).
- [ ] Input models `extra="forbid"`; output models `from_attributes=True`.
- [ ] PATCH uses `exclude_unset=True`.
- [ ] Constraints declared with `Field`/`Annotated`, so they show in OpenAPI.
- [ ] Settings: one cached instance, secrets as `SecretStr`, no secret defaults, `.env` ignored.

Sources:
- https://docs.pydantic.dev/latest/migration/
- https://docs.pydantic.dev/latest/concepts/validators/
- https://docs.pydantic.dev/latest/concepts/models/#generic-models
- https://docs.pydantic.dev/latest/concepts/unions/#discriminated-unions
- https://docs.pydantic.dev/latest/concepts/pydantic_settings/
- https://fastapi.tiangolo.com/advanced/settings/
- https://fastapi.tiangolo.com/tutorial/body-updates/
- https://fastapi.tiangolo.com/release-notes/
