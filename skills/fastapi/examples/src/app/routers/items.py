from typing import Annotated

from fastapi import APIRouter, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db import SessionDep
from app.errors import ConflictError, NotFoundError
from app.models import Item
from app.schemas import ItemCreate, ItemRead, Page

router = APIRouter(prefix="/items", tags=["items"])


@router.post(
    "", status_code=status.HTTP_201_CREATED, responses={409: {"description": "Name taken"}}
)
async def create_item(body: ItemCreate, session: SessionDep) -> ItemRead:
    item = Item(**body.model_dump())
    session.add(item)
    try:
        await session.flush()  # surface constraint errors here, not at commit after the response
    except IntegrityError as exc:
        raise ConflictError(f"Item {body.name!r} already exists") from exc
    await session.refresh(item)  # load server_default created_at
    return ItemRead.model_validate(item)


@router.get("/{item_id}", responses={404: {"description": "Not found"}})
async def get_item(item_id: int, session: SessionDep) -> ItemRead:
    item = await session.get(Item, item_id)
    if item is None:
        raise NotFoundError(f"Item {item_id} not found")
    return ItemRead.model_validate(item)


@router.get("")
async def list_items(
    session: SessionDep,
    after: Annotated[int | None, Query(description="Cursor from the previous page")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[ItemRead]:
    stmt = select(Item).order_by(Item.id).limit(limit + 1)
    if after is not None:
        stmt = stmt.where(Item.id > after)
    rows = list((await session.scalars(stmt)).all())
    has_more = len(rows) > limit
    rows = rows[:limit]
    return Page[ItemRead](
        items=[ItemRead.model_validate(r) for r in rows],
        next_cursor=rows[-1].id if has_more else None,
    )
