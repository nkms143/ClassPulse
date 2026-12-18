"""Exams & exam scores routes (API-044..API-048, REQ-015, REQ-022)."""

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_roles
from app.models.user import User
from app.schemas.exam import (
    ExamCreateRequest,
    ExamCreateResponse,
    ExamListResponse,
    ExamScoreAlertResponse,
    ExamScoresBulkRequest,
    ExamScoresBulkResponse,
    ExamScoresResponse,
)
from app.services.exam_service import (
    bulk_upsert_exam_scores,
    create_exam,
    get_exam_scores,
    list_exams,
    mark_exam_score_alert_sent,
)

router = APIRouter(prefix="/exams", tags=["Exams & Scores"])


@router.get("", response_model=ExamListResponse, status_code=status.HTTP_200_OK)
async def get_exams(
    batch_id: UUID | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer")),
) -> ExamListResponse:
    """List institute-scoped exams with optional batch and date range filters (REQ-016, REQ-022, API-044)."""
    return await list_exams(
        db,
        institute_id=current_user.institute_id,
        batch_id=batch_id,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
    )


@router.post("", response_model=ExamCreateResponse, status_code=status.HTTP_201_CREATED)
async def post_exam(
    payload: ExamCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator")),
) -> ExamCreateResponse:
    """Create an institute-scoped exam for an active batch (REQ-015, REQ-022, API-045)."""
    return await create_exam(db, payload, current_user)


@router.get("/{exam_id}/scores", response_model=ExamScoresResponse, status_code=status.HTTP_200_OK)
async def get_scores_for_exam(
    exam_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer")),
) -> ExamScoresResponse:
    """Fetch exam metadata and all student score entries (REQ-022, API-046)."""
    return await get_exam_scores(db, exam_id, institute_id=current_user.institute_id)


@router.put(
    "/{exam_id}/scores/bulk",
    response_model=ExamScoresBulkResponse,
    status_code=status.HTTP_200_OK,
)
async def put_exam_scores_bulk(
    exam_id: UUID,
    payload: ExamScoresBulkRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator")),
) -> ExamScoresBulkResponse:
    """Atomically upsert bulk student scores for an exam (REQ-015, REQ-022, API-047)."""
    return await bulk_upsert_exam_scores(db, exam_id, payload, current_user)


@router.patch(
    "/{exam_id}/scores/{student_id}/alert-sent",
    response_model=ExamScoreAlertResponse,
    status_code=status.HTTP_200_OK,
)
async def patch_exam_score_alert_sent(
    exam_id: UUID,
    student_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator")),
) -> ExamScoreAlertResponse:
    """Mark exam score parent WhatsApp alert as sent (REQ-015, REQ-022, API-048)."""
    return await mark_exam_score_alert_sent(db, exam_id, student_id, current_user)
