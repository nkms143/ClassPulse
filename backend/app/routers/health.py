"""Health check endpoint (API-032, REQ-001)."""

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import AppException

router = APIRouter(tags=["Health"])


class HealthResponse(BaseModel):
    """GET /api/v1/health response schema."""

    status: str
    database: str


@router.get("/health", response_model=HealthResponse, status_code=status.HTTP_200_OK)
async def health_check(db: AsyncSession = Depends(get_db)) -> HealthResponse:
    """Verify API and PostgreSQL connectivity (REQ-001, API-032)."""
    try:
        await db.execute(text("SELECT 1"))
    except Exception as exc:
        raise AppException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable.",
            error_code="DATABASE_UNAVAILABLE",
        ) from exc
    return HealthResponse(status="ok", database="connected")
