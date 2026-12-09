"""Executive dashboard summary route (API-028, REQ-013)."""

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_roles
from app.models.user import User
from app.schemas.common import FEE_MONTH_REGEX
from app.schemas.dashboard import DashboardSummaryResponse
from app.services.dashboard_service import get_dashboard_summary

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


@router.get("/summary", response_model=DashboardSummaryResponse, status_code=status.HTTP_200_OK)
async def get_summary(
    fee_month: str | None = Query(default=None, pattern=FEE_MONTH_REGEX),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer")),
) -> DashboardSummaryResponse:
    """Retrieve institute KPIs, unmarked batches, and overdue students list (REQ-013, REQ-016, API-028)."""
    return await get_dashboard_summary(db, fee_month=fee_month, actor=current_user)
