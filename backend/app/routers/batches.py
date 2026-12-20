"""Batch / Class master routes (API-008..API-010, REQ-003)."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_roles
from app.models.user import User
from app.schemas.batch import (
    BatchCreateRequest,
    BatchCreateResponse,
    BatchListResponse,
    BatchUpdateRequest,
    BatchUpdateResponse,
    TeacherBatchListResponse,
)
from app.services.batch_service import create_batch, list_batches, update_batch

router = APIRouter(prefix="/batches", tags=["Batches"])


@router.get("", response_model=BatchListResponse, status_code=status.HTTP_200_OK)
async def get_batches(
    is_active: bool | None = Query(default=None),
    academic_year: str | None = Query(default=None, pattern=r"^[0-9]{4}-[0-9]{2}$"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer", "teacher")),
) -> BatchListResponse | JSONResponse:
    """List tuition batches with active student counts (REQ-003, REQ-017, API-008)."""
    assert current_user.institute_id is not None
    teacher_id = current_user.id if current_user.role == "teacher" else None
    result = await list_batches(
        db,
        institute_id=current_user.institute_id,
        is_active=is_active,
        academic_year=academic_year,
        teacher_id=teacher_id,
    )
    if isinstance(result, TeacherBatchListResponse):
        return JSONResponse(content=jsonable_encoder(result))
    return result


@router.post("", response_model=BatchCreateResponse, status_code=status.HTTP_201_CREATED)
async def post_batch(
    payload: BatchCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> BatchCreateResponse:
    """Create a new tuition batch (admin-only) (REQ-003, REQ-015, API-009)."""
    return await create_batch(db, payload, current_user)


@router.patch("/{batch_id}", response_model=BatchUpdateResponse, status_code=status.HTTP_200_OK)
async def patch_batch(
    batch_id: UUID,
    payload: BatchUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> BatchUpdateResponse:
    """Update or archive a tuition batch (admin-only) (REQ-003, REQ-015, API-010)."""
    return await update_batch(db, batch_id, payload, current_user)
