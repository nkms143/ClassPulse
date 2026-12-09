"""FastAPI application entry point for ClassPulse."""

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.database import get_engine, get_session_factory
from app.core.exceptions import register_exception_handlers
from app.routers import (
    attendance,
    audit_logs,
    auth,
    batches,
    dashboard,
    fees,
    health,
    reports,
    settings as settings_router,
    students,
    users,
)
from app.services.seed_service import seed_startup_data


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize startup seed data and dispose database engine on shutdown."""
    await seed_startup_data(get_session_factory())
    yield
    await get_engine().dispose()


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application."""
    app_settings = get_settings()

    app = FastAPI(
        title=app_settings.APP_NAME,
        version="1.0.0",
        docs_url="/api/docs",
        redoc_url="/api/redoc",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    register_exception_handlers(app)

    prefix = app_settings.API_V1_PREFIX
    app.include_router(health.router, prefix=prefix)
    app.include_router(auth.router, prefix=prefix)
    app.include_router(users.router, prefix=prefix)
    app.include_router(settings_router.router, prefix=prefix)
    app.include_router(batches.router, prefix=prefix)
    app.include_router(students.router, prefix=prefix)
    app.include_router(attendance.router, prefix=prefix)
    app.include_router(fees.router, prefix=prefix)
    app.include_router(dashboard.router, prefix=prefix)
    app.include_router(reports.router, prefix=prefix)
    app.include_router(audit_logs.router, prefix=prefix)

    return app


app = create_app()
