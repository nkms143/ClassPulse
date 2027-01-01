"""FastAPI application entry point for ClassPulse."""

import logging
import time
from contextlib import asynccontextmanager
from collections.abc import AsyncGenerator, Awaitable, Callable

from fastapi import FastAPI, Request, Response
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
    exams,
    fee_heads,
    fees,
    health,
    messages,
    notifications,
    reports,
    rollover,
    settings as settings_router,
    students,
    super_admin,
    teachers,
    users,
)
from app.services.seed_service import seed_startup_data

logger = logging.getLogger("classpulse")


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    """Initialize startup seed data and dispose database engine on shutdown."""
    await seed_startup_data(get_session_factory())
    yield
    await get_engine().dispose()


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application."""
    app_settings = get_settings()
    is_prod = app_settings.ENVIRONMENT.lower() == "production"

    app = FastAPI(
        title=app_settings.APP_NAME,
        version="1.0.0",
        docs_url=None if is_prod else "/api/docs",
        redoc_url=None if is_prod else "/api/redoc",
        openapi_url=None if is_prod else "/api/openapi.json",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def add_security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        start = time.perf_counter()
        response = await call_next(request)
        duration_ms = (time.perf_counter() - start) * 1000.0
        institute_id = getattr(request.state, "auth_institute_id", "anonymous")
        user_id = getattr(request.state, "auth_user_id", "anonymous")
        role = getattr(request.state, "auth_role", "anonymous")
        logger.info(
            "http_request method=%s path=%s status=%s duration_ms=%.2f institute_id=%s user_id=%s role=%s",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
            institute_id,
            user_id,
            role,
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if request.url.path.startswith(("/api/v1/auth", "/api/v1/fees", "/api/v1/reports")):
            response.headers["Cache-Control"] = "no-store"
        return response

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
    app.include_router(super_admin.router, prefix=prefix)
    app.include_router(messages.router, prefix=prefix)
    app.include_router(exams.router, prefix=prefix)
    app.include_router(rollover.router, prefix=prefix)
    app.include_router(fee_heads.router, prefix=prefix)
    app.include_router(teachers.router, prefix=prefix)
    app.include_router(notifications.router, prefix=prefix)

    return app


app = create_app()
