# SQLAlchemy 2.x ORM (2.0 style, 2.1 current)

Current: SQLAlchemy 2.1 (requires Python 3.11+). Everything here is valid 2.0 style; 2.1-only
behavior is flagged.

## Install

```bash
uv add "sqlalchemy[asyncio]" "psycopg[binary]"   # 2.1: greenlet is no longer installed by default
# alternative async driver: uv add asyncpg
```

Without the `asyncio` extra, `create_async_engine` fails at runtime because greenlet is missing.

URLs: `postgresql+psycopg://user:pass@host/db` (sync and async with psycopg 3),
`postgresql+asyncpg://...` (async only). In 2.1 a bare `postgresql://` URL uses psycopg 3, not
psycopg2. Be explicit anyway.

## Declarative models

```python
import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Identity, MetaData, String, func
from sqlalchemy.ext.asyncio import AsyncAttrs
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

class Base(AsyncAttrs, DeclarativeBase):
    metadata = MetaData(naming_convention={
        "ix": "ix_%(column_0_label)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    })

class Author(Base):
    __tablename__ = "authors"

    # Without Identity(), SQLAlchemy renders SERIAL for integer PKs on Postgres.
    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))             # NOT NULL from the annotation
    bio: Mapped[str | None]                                     # nullable from the annotation
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    books: Mapped[list["Book"]] = relationship(back_populates="author", lazy="raise")

class Book(Base):
    __tablename__ = "books"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)  # Python 3.14+
    author_id: Mapped[int] = mapped_column(ForeignKey("authors.id", ondelete="CASCADE"), index=True)
    title: Mapped[str]
    author: Mapped[Author] = relationship(back_populates="books", lazy="raise")
```

Make `datetime` map to `timestamptz` and `int` to `bigint` everywhere (then the PK above renders
`BIGINT GENERATED ALWAYS AS IDENTITY`):

```python
from sqlalchemy import BigInteger, DateTime

class Base(AsyncAttrs, DeclarativeBase):
    type_annotation_map = {
        datetime: DateTime(timezone=True),
        int: BigInteger,
    }
```

Rules:
- `Mapped[X]` drives type and nullability; `Mapped[X | None]` is nullable.
- Never use legacy `Column()` attributes on ORM classes or `declarative_base()`.
- `default=` is Python-side, `server_default=` is DDL. 2.1: `default` and `insert_default` are
  mutually exclusive on `mapped_column`.
- Dataclass mapping (`MappedAsDataclass`) is optional; in 2.1 defaults are delivered via
  descriptors and `relationship(default=...)` only accepts `None`. Read the 2.1 migration notes
  before adopting it.

## Querying: 2.0 style

```python
from sqlalchemy import select, func

# Many ORM objects
books = (await session.scalars(select(Book).where(Book.author_id == author_id))).all()

# One or None / exactly one
book = await session.scalar(select(Book).where(Book.id == book_id))          # first column of first row or None
book = (await session.scalars(stmt)).one()                                   # raises if 0 or >1
book = await session.get(Book, book_id)                                      # by PK, uses identity map

# Columns / tuples
rows = (await session.execute(select(Author.name, func.count(Book.id))
        .join(Author.books).group_by(Author.name))).all()
for name, n in rows: ...

# Exists
has_books = await session.scalar(select(select(Book.id).where(Book.author_id == aid).exists()))
```

Bad (legacy 1.x API, removed from 2.x style):

```python
session.query(Book).filter_by(author_id=1).all()      # legacy Query
engine.execute("SELECT ...")                           # removed
```

2.1 typing: `Select` uses PEP 646 variadic generics, so `select(Author.name, Author.id)` is typed
`Select[str, int]` (formerly `Select[Tuple[str, int]]`). Annotate accordingly if you annotate at all.

2.1 change: `Select.filter_by()` searches all FROM entities and raises `AmbiguousColumnError` when
a name exists in more than one. Prefer explicit `where(Model.col == x)`.

## The N+1 problem

```python
# Bad: 1 query for authors + 1 per author for books (sync lazy load)
for author in session.scalars(select(Author)):
    print(len(author.books))
```

In async code the implicit lazy load is not just slow, it fails: accessing an unloaded relationship
raises `MissingGreenlet`. Either way, the fix is to declare what you load.

Detect it:
- `create_engine(url, echo=True)` in dev and count queries per request.
- Set `lazy="raise"` on every relationship (as above). Any implicit load raises
  `InvalidRequestError` immediately, in tests, instead of silently issuing queries.
  `lazy="raise_on_sql"` allows loads satisfied from the identity map.
- Or per query: `.options(raiseload("*"))`.

## Loader strategies

| Strategy | SQL | Use for | Avoid when |
|---|---|---|---|
| `selectinload(A.children)` | 2nd query `WHERE parent_id IN (...)` | Collections (one-to-many, many-to-many). Default choice | Composite PK on very old DBs only |
| `joinedload(A.parent)` | `LEFT OUTER JOIN` in the same query | Many-to-one / one-to-one scalars | Collections: multiplies rows; needs `.unique()` |
| `joinedload(A.parent, innerjoin=True)` | `INNER JOIN` | Non-null FKs | Nullable FKs (drops rows) |
| `subqueryload` | 2nd query re-running the original as subquery | Legacy; superseded by selectinload | Almost always |
| `contains_eager(A.children)` | Uses your own explicit JOIN | Filtering or sorting by the related table in the same query | You did not join |
| `raiseload("*")` | none | Forbid anything not explicitly loaded | |
| `load_only(A.col1, A.col2)` / `defer(A.big)` | Fewer columns | Wide rows, big text/jsonb columns | |

```python
from sqlalchemy.orm import contains_eager, joinedload, raiseload, selectinload

# Authors with their books, and each book's publisher (chained)
stmt = (
    select(Author)
    .options(
        selectinload(Author.books).joinedload(Book.publisher),
        raiseload("*"),
    )
    .order_by(Author.id)
)
authors = (await session.scalars(stmt)).all()

# Books with their author in one query
stmt = select(Book).options(joinedload(Book.author, innerjoin=True))

# Filter on the child AND populate the collection with only matching children
stmt = (
    select(Author)
    .join(Author.books)
    .where(Book.title.ilike("%sql%"))
    .options(contains_eager(Author.books))
)
authors = (await session.scalars(stmt)).unique().all()
```

Pitfalls:
- `joinedload` on a collection requires `.unique()` on the result (SQLAlchemy raises otherwise)
  and multiplies parent rows over the wire; `LIMIT` then applies to the wrapped subquery.
- `contains_eager` with a filtered join produces partially populated collections; do not reuse
  those objects later in the session as if they were complete (use `populate_existing()` when
  reloading).
- 2.1: when the same object is reached at multiple depths, the shallowest loader path now wins.

## Async rules

```python
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

engine = create_async_engine(
    "postgresql+psycopg://app:secret@db/app",
    pool_size=10, max_overflow=5, pool_pre_ping=True,
)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)

async def create_author(name: str) -> Author:
    async with SessionLocal() as session, session.begin():
        author = Author(name=name)
        session.add(author)
    return author          # attributes still readable: expire_on_commit=False
```

- `expire_on_commit=False` is required in async: otherwise every attribute access after commit
  triggers a refresh, which is implicit I/O and raises `MissingGreenlet`.
- No implicit lazy loads. Eager load in the query, or for a one-off
  `await session.refresh(obj, ["books"])` (works even with `lazy="raise"`).
  `await obj.awaitable_attrs.books` (from `AsyncAttrs`) only works on relationships that allow
  lazy loading; with `lazy="raise"` it raises `InvalidRequestError` (verified on 2.1.9).
- One `AsyncSession` per task. Never `asyncio.gather` several queries on the same session; it is
  not concurrency-safe. Use separate sessions if you really need parallel queries.
- Server-generated values (`server_default`) are not loaded after flush. Use
  `__mapper_args__ = {"eager_defaults": True}` or `session.refresh(obj)` if you need them.
- Dispose the engine on shutdown: `await engine.dispose()` (e.g. in the FastAPI lifespan).
- Streaming large results: `async for row in await session.stream_scalars(stmt):`.
- Calling sync-only code that needs a session: `await session.run_sync(fn)`.

## Writes

```python
from sqlalchemy import delete, insert, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

# Bulk insert many rows efficiently (executemany / insertmanyvalues), returning objects
books = (await session.scalars(
    insert(Book).returning(Book), [{"author_id": 1, "title": "A"}, {"author_id": 1, "title": "B"}]
)).all()

# Bulk UPDATE by primary key (list of dicts including the PK)
await session.execute(update(Book), [{"id": b1, "title": "New A"}, {"id": b2, "title": "New B"}])

# Set-based UPDATE / DELETE with criteria
await session.execute(update(Book).where(Book.author_id == 1).values(title=func.upper(Book.title)))
await session.execute(delete(Book).where(Book.author_id == 1))

# Upsert (Postgres)
stmt = pg_insert(Author).values([{"id": 1, "name": "Ann"}, {"id": 2, "name": "Bo"}])
stmt = stmt.on_conflict_do_update(
    index_elements=[Author.id],
    set_={"name": stmt.excluded.name},
    where=Author.name.is_distinct_from(stmt.excluded.name),   # skip no-op updates
).returning(Author)
authors = (await session.scalars(stmt)).all()
```

- Bad: `for row in rows: session.add(Model(**row)); await session.flush()` for thousands of rows.
  Flushing per row is one round trip per row. Use `insert()` with a list of dicts.
- ORM-enabled `update()/delete()` with criteria do not run Python-side cascades or events; they
  use `synchronize_session="auto"` to update loaded objects.
- For millions of rows use `COPY` (psycopg `cursor.copy()`), not the ORM.

## Session lifecycle pitfalls

- After an exception during flush, the session is unusable until `rollback()`.
- `session.merge()` issues a SELECT per object; avoid it for bulk work.
- Long-lived sessions accumulate objects in the identity map (memory) and stale data. Scope
  sessions to a request or a unit of work.
- Do not pass ORM objects between threads/tasks with different sessions; pass IDs.

## Testing

- Run tests against real Postgres (testcontainers or a CI service), not SQLite, when you use
  Postgres features (jsonb, `ON CONFLICT`, partial indexes, timestamptz semantics).
- Per-test isolation: open a connection, begin a transaction, bind the session with
  `join_transaction_mode="create_savepoint"`, roll back at the end.

```python
@pytest.fixture
async def session(engine):
    async with engine.connect() as conn:
        trans = await conn.begin()
        async with AsyncSession(bind=conn, expire_on_commit=False,
                                join_transaction_mode="create_savepoint") as s:
            yield s
        await trans.rollback()
```

## Checklist

- [ ] `DeclarativeBase` + `Mapped[]` + `mapped_column`; no `Column` attributes, no `Query`.
- [ ] Every relationship declares `lazy="raise"` (or queries use `raiseload("*")`).
- [ ] Collections loaded with `selectinload`, scalars with `joinedload`.
- [ ] Async: `sqlalchemy[asyncio]` installed, `expire_on_commit=False`, one session per task.
- [ ] Bulk writes use `insert()/update()` with lists of dicts, not per-row flushes.
- [ ] Engine disposed on shutdown.

Sources:
- https://docs.sqlalchemy.org/en/21/changelog/migration_21.html
- https://docs.sqlalchemy.org/en/21/orm/quickstart.html
- https://docs.sqlalchemy.org/en/21/orm/queryguide/relationships.html
- https://docs.sqlalchemy.org/en/21/orm/extensions/asyncio.html
- https://docs.sqlalchemy.org/en/21/orm/queryguide/dml.html
- https://docs.sqlalchemy.org/en/21/dialects/postgresql.html
- https://docs.sqlalchemy.org/en/21/orm/session_transaction.html
