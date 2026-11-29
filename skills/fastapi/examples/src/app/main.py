from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute

from app.config import get_settings
from app.db import make_engine, make_sessionmaker
from app.errors import register_error_handlers
from app.routers import items


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    engine = make_engine(str(get_settings().database_url))
    app.state.sessionmaker = make_sessionmaker(engine)
    yield
    await engine.dispose()


def unique_id(route: APIRoute) -> str:
    # Stable operationIds (items-create_item) give generated clients readable method names.
    return f"{route.tags[0]}-{route.name}" if route.tags else route.name


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Example API",
        version="0.1.0",
        lifespan=lifespan,
        generate_unique_id_function=unique_id,
        max_body_size=1024 * 1024,
        debug=settings.debug,
    )
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    register_error_handlers(app)
    app.include_router(items.router)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
