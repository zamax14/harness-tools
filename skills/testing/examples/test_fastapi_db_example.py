"""Self-contained template: FastAPI + SQLAlchemy 2.0 + real Postgres with per-test rollback.

Run (needs Docker):
    uv run --no-project --with fastapi --with httpx2 --with "sqlalchemy>=2" --with "psycopg[binary]" \
        --with testcontainers --with email-validator --with pytest pytest -q test_fastapi_db_example.py

In a real project split it: app code in src/, fixtures in tests/conftest.py, and replace
Base.metadata.create_all with `alembic upgrade head` (see fastapi-and-databases.md).
"""

from collections.abc import Iterator
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel, EmailStr
from sqlalchemy import String, create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

# --- application code (normally in src/myapp/) -------------------------------------------


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)


class UserIn(BaseModel):
    email: EmailStr


class UserOut(BaseModel):
    id: int
    email: str


def get_session() -> Iterator[Session]:  # real dependency; overridden in tests
    raise RuntimeError("configure a sessionmaker in create_app")


def create_app() -> FastAPI:
    app = FastAPI()
    SessionDep = Annotated[Session, Depends(get_session)]

    @app.post("/users", status_code=201, response_model=UserOut)
    def create_user(body: UserIn, session: SessionDep) -> User:
        user = User(email=body.email)
        session.add(user)
        try:
            session.commit()  # app commits; the test's outer transaction still rolls back
        except IntegrityError:
            session.rollback()
            raise HTTPException(status_code=409, detail="email already registered") from None
        return user

    @app.get("/users/{user_id}", response_model=UserOut)
    def get_user(user_id: int, session: SessionDep) -> User:
        user = session.get(User, user_id)
        if user is None:
            raise HTTPException(status_code=404, detail=f"user {user_id} not found")
        return user

    return app


# --- fixtures (normally in tests/conftest.py) --------------------------------------------


@pytest.fixture(scope="session")
def engine():
    tc = pytest.importorskip("testcontainers.postgres")
    try:
        container = tc.PostgresContainer("postgres:17-alpine", driver="psycopg").start()
    except Exception as exc:  # no Docker daemon: skip instead of erroring the whole run
        pytest.skip(f"Docker unavailable: {exc}")
    eng = create_engine(container.get_connection_url())
    Base.metadata.create_all(eng)  # ponytail: use alembic upgrade head in real projects
    yield eng
    eng.dispose()
    container.stop()


@pytest.fixture
def db_session(engine) -> Iterator[Session]:
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()


@pytest.fixture
def client(db_session) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_session] = lambda: db_session
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


# --- tests --------------------------------------------------------------------------------


def test_create_user_returns_201_and_persists(client: TestClient, db_session: Session):
    resp = client.post("/users", json={"email": "ann@example.com"})

    assert resp.status_code == 201
    body = resp.json()
    assert body["email"] == "ann@example.com"
    assert db_session.scalar(select(User.email).where(User.id == body["id"])) == "ann@example.com"


def test_create_user_with_duplicate_email_returns_409(client: TestClient):
    client.post("/users", json={"email": "dup@example.com"})

    resp = client.post("/users", json={"email": "dup@example.com"})

    assert resp.status_code == 409
    assert resp.json() == {"detail": "email already registered"}


def test_rollback_isolates_tests(db_session: Session):
    # Rows created by the previous tests were rolled back.
    assert db_session.scalars(select(User)).all() == []


@pytest.mark.parametrize("email", ["not-an-email", "", "a@"])
def test_create_user_with_invalid_email_returns_422(client: TestClient, email: str):
    assert client.post("/users", json={"email": email}).status_code == 422


def test_get_missing_user_returns_404(client: TestClient):
    resp = client.get("/users/999999")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "user 999999 not found"}
