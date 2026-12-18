"""Academic year rollover routes (API-053, API-054, REQ-003, REQ-004, REQ-009, REQ-015)."""

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_roles
from app.models.user import User
from app.schemas.rollover import (
    RolloverExecuteRequest,
    RolloverExecuteResponse,
    RolloverPreviewRequest,
    RolloverPreviewResponse,
)
from app.services.rollover_service import execute_rollover, preview_rollover

router = APIRouter(prefix="/rollover", tags=["Academic Rollover"])


@router.post("/preview", response_model=RolloverPreviewResponse, status_code=status.HTTP_200_OK)
async def post_rollover_preview(
    payload: RolloverPreviewRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> RolloverPreviewResponse:
    """Dry-run academic year rollover preview (admin-only, no DB mutations) (API-053)."""
    return await preview_rollover(db, payload, institute_id=current_user.institute_id)


@router.post("/execute", response_model=RolloverExecuteResponse, status_code=status.HTTP_200_OK)
async def post_rollover_execute(
    payload: RolloverExecuteRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> RolloverExecuteResponse:
    """Execute idempotent academic year rollover (admin-only) (API-054)."""
    return await execute_rollover(db, payload, current_user)
