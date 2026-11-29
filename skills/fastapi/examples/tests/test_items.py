from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.db import get_session, make_sessionmaker
from app.main import app
from app.models import Base


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def client(tmp_path: Path) -> AsyncIterator[AsyncClient]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/test.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessionmaker = make_sessionmaker(engine)

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with sessionmaker() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_session] = override_session
    # ASGITransport does not run lifespan, so the Postgres engine is never created here.
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()
    await engine.dispose()


@pytest.mark.anyio
async def test_create_get_and_conflict(client: AsyncClient) -> None:
    r = await client.post("/items", json={"name": "Widget", "price_cents": 1999})
    assert r.status_code == 201, r.text
    item = r.json()
    assert (await client.get(f"/items/{item['id']}")).json()["name"] == "Widget"

    dup = await client.post("/items", json={"name": "Widget", "price_cents": 1})
    assert dup.status_code == 409
    assert dup.headers["content-type"] == "application/problem+json"


@pytest.mark.anyio
async def test_validation_and_not_found(client: AsyncClient) -> None:
    bad = await client.post("/items", json={"name": "", "price_cents": -1})
    assert bad.status_code == 422
    assert {e["loc"][-1] for e in bad.json()["errors"]} == {"name", "price_cents"}
    assert (await client.get("/items/999")).status_code == 404


@pytest.mark.anyio
async def test_keyset_pagination(client: AsyncClient) -> None:
    for i in range(3):
        await client.post("/items", json={"name": f"n{i}", "price_cents": i})
    first = (await client.get("/items", params={"limit": 2})).json()
    assert len(first["items"]) == 2 and first["next_cursor"] is not None
    second = (await client.get("/items", params={"limit": 2, "after": first["next_cursor"]})).json()
    assert [i["name"] for i in second["items"]] == ["n2"] and second["next_cursor"] is None
