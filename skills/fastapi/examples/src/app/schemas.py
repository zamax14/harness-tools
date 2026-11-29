from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100, examples=["Widget"])
    price_cents: int = Field(ge=0, examples=[1999])


class ItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    price_cents: int
    created_at: datetime


class Page[T](BaseModel):
    """Keyset page: pass `next_cursor` back as `after` to get the next page."""

    items: list[T]
    next_cursor: int | None
