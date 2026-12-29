"""Platform Super Admin service for Flow A provisioning & institute lifecycle (REQ-018, REQ-019, REQ-021)."""

from datetime import timedelta
from decimal import Decimal
from uuid import UUID

from fastapi import status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.security import hash_password_async
from app.core.utils import (
    escape_ilike,
    normalize_indian_phone,
    normalize_whitespace,
    now_ist,
)
from app.models.fee_head import FeeHead
from app.models.fee_receipt import FeeReceipt
from app.models.institute import Institute
from app.models.student import Student
from app.models.user import User
from app.schemas.auth import AuthUserSummary
from app.schemas.super_admin import (
    SuperAdminCreateInstituteRequest,
    SuperAdminCreateInstituteResponse,
    SuperAdminExtendTrialRequest,
    SuperAdminExtendTrialResponse,
    SuperAdminInstituteItem,
    SuperAdminInstituteListResponse,
    SuperAdminInstituteStatusRequest,
    SuperAdminInstituteStatusResponse,
    SuperAdminProvisionedInstitute,
)
from app.services.audit_service import add_audit_log


def _build_institute_whatsapp_url(phone: str) -> str:
    try:
        digits = normalize_indian_phone(phone)
    except ValueError:
        digits = "".join(ch for ch in phone if ch.isdigit())[-10:]
    return f"https://wa.me/91{digits}"


async def list_super_admin_institutes(
    db: AsyncSession,
    *,
    plan_status: str | None,
    is_active: bool | None,
    search: str | None,
    page: int,
    page_size: int,
) -> SuperAdminInstituteListResponse:
    """List enrolled institutes with privacy-safe aggregated counts only (API-035)."""
    conditions = []
    if plan_status is not None:
        conditions.append(Institute.plan_status == plan_status)
    if is_active is not None:
        conditions.append(Institute.is_active == is_active)
    if search:
        term = f"%{escape_ilike(search.strip())}%"
        conditions.append(
            or_(
                Institute.institute_name.ilike(term, escape="\\"),
                Institute.phone.ilike(term, escape="\\"),
            )
        )

    total = (await db.execute(select(func.count(Institute.id)).where(*conditions))).scalar_one()

    student_counts_subq = (
        select(Student.institute_id, func.count(Student.id).label("active_student_count"))
        .where(Student.status == "Active")
        .group_by(Student.institute_id)
        .subquery()
    )
    staff_counts_subq = (
        select(User.institute_id, func.count(User.id).label("staff_user_count"))
        .where(User.institute_id.is_not(None))
        .group_by(User.institute_id)
        .subquery()
    )
    receipt_counts_subq = (
        select(FeeReceipt.institute_id, func.count(FeeReceipt.id).label("total_receipt_count"))
        .group_by(FeeReceipt.institute_id)
        .subquery()
    )

    stmt = (
        select(
            Institute,
            func.coalesce(student_counts_subq.c.active_student_count, 0),
            func.coalesce(staff_counts_subq.c.staff_user_count, 0),
            func.coalesce(receipt_counts_subq.c.total_receipt_count, 0),
        )
        .outerjoin(
            student_counts_subq, Institute.id == student_counts_subq.c.institute_id
        )
        .outerjoin(staff_counts_subq, Institute.id == staff_counts_subq.c.institute_id)
        .outerjoin(
            receipt_counts_subq, Institute.id == receipt_counts_subq.c.institute_id
        )
        .where(*conditions)
        .order_by(Institute.created_at.desc(), Institute.institute_name.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = (await db.execute(stmt)).all()

    items = [
        SuperAdminInstituteItem(
            id=inst.id,
            institute_name=inst.institute_name,
            phone=inst.phone,
            whatsapp_contact_url=_build_institute_whatsapp_url(inst.phone),
            plan_status=inst.plan_status,
            trial_ends_at=inst.trial_ends_at,
            is_active=inst.is_active,
            institute_type=inst.institute_type,
            active_student_count=int(stu_cnt),
            staff_user_count=int(staff_cnt),
            total_receipt_count=int(rcpt_cnt),
            created_at=inst.created_at,
            updated_at=inst.updated_at,
        )
        for inst, stu_cnt, staff_cnt, rcpt_cnt in rows
    ]
    return SuperAdminInstituteListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )


async def create_institute_with_admin(
    db: AsyncSession, payload: SuperAdminCreateInstituteRequest, actor: User
) -> SuperAdminCreateInstituteResponse:
    """Flow A: Atomically provision an institute and its initial admin user (API-036)."""
    normalized_email = payload.admin_email.strip().lower()
    now = now_ist()
    trial_ends_at = (
        now + timedelta(days=payload.trial_days) if payload.plan_status == "Trial" else None
    )

    try:
        async with db.begin():
            existing_user = (
                await db.execute(
                    select(User.id).where(func.lower(User.email) == normalized_email)
                )
            ).scalar_one_or_none()
            if existing_user is not None:
                raise AppException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A user with this email already exists.",
                    error_code="EMAIL_ALREADY_EXISTS",
                )

            institute = Institute(
                institute_name=normalize_whitespace(payload.institute_name),
                address=normalize_whitespace(payload.address),
                phone=payload.phone.strip(),
                upi_id=payload.upi_id.strip(),
                plan_status=payload.plan_status,
                trial_ends_at=trial_ends_at,
                is_active=True,
                created_by=actor.id,
                updated_by=actor.id,
                created_at=now,
                updated_at=now,
            )
            db.add(institute)
            await db.flush()

            admin_user = User(
                institute_id=institute.id,
                full_name=normalize_whitespace(payload.admin_full_name),
                email=normalized_email,
                password_hash=await hash_password_async(payload.admin_password),
                role="admin",
                is_active=True,
                token_version=1,
                created_by=actor.id,
                updated_by=actor.id,
                created_at=now,
                updated_at=now,
            )
            db.add(admin_user)
            await db.flush()

            db.add(
                FeeHead(
                    institute_id=institute.id,
                    head_name="Tuition Fee",
                    default_amount=Decimal("1000.00"),
                    is_monthly=True,
                    is_system_default=True,
                    is_active=True,
                    created_by=actor.id,
                    updated_by=actor.id,
                    created_at=now,
                    updated_at=now,
                )
            )
            await db.flush()

            add_audit_log(
                db,
                actor=actor,
                institute_id=institute.id,
                entity_type="institute",
                entity_id=institute.id,
                action="INSTITUTE_PROVISIONED",
                metadata={
                    "institute_name": institute.institute_name,
                    "plan_status": institute.plan_status,
                    "admin_email": admin_user.email,
                },
            )
    except IntegrityError as exc:
        raise AppException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists.",
            error_code="EMAIL_ALREADY_EXISTS",
        ) from exc

    return SuperAdminCreateInstituteResponse(
        institute=SuperAdminProvisionedInstitute.model_validate(institute),
        admin_user=AuthUserSummary.model_validate(admin_user),
    )


async def update_institute_status(
    db: AsyncSession,
    institute_id: UUID,
    payload: SuperAdminInstituteStatusRequest,
    actor: User,
) -> SuperAdminInstituteStatusResponse:
    """Activate, suspend, or update lifecycle plan_status and is_active for an institute (API-037)."""
    now = now_ist()
    async with db.begin():
        institute = (
            await db.execute(
                select(Institute).where(Institute.id == institute_id).with_for_update()
            )
        ).scalar_one_or_none()
        if institute is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Institute not found.",
                error_code="INSTITUTE_NOT_FOUND",
            )

        institute.plan_status = payload.plan_status
        institute.is_active = payload.is_active
        institute.updated_by = actor.id
        institute.updated_at = now
        await db.flush()

        action = (
            "INSTITUTE_SUSPENDED"
            if (payload.plan_status == "Suspended" or not payload.is_active)
            else "INSTITUTE_ACTIVATED"
        )
        add_audit_log(
            db,
            actor=actor,
            institute_id=institute.id,
            entity_type="institute",
            entity_id=institute.id,
            action=action,
            reason=payload.reason,
            metadata={
                "plan_status": institute.plan_status,
                "is_active": institute.is_active,
            },
        )

    return SuperAdminInstituteStatusResponse.model_validate(institute)


async def extend_institute_trial(
    db: AsyncSession,
    institute_id: UUID,
    payload: SuperAdminExtendTrialRequest,
    actor: User,
) -> SuperAdminExtendTrialResponse:
    """Extend trial_ends_at by extend_days from max(NOW(), existing trial_ends_at) (API-038)."""
    now = now_ist()
    async with db.begin():
        institute = (
            await db.execute(
                select(Institute).where(Institute.id == institute_id).with_for_update()
            )
        ).scalar_one_or_none()
        if institute is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Institute not found.",
                error_code="INSTITUTE_NOT_FOUND",
            )

        if institute.plan_status == "Suspended":
            raise AppException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot extend trial for a Suspended institute; reactivate first.",
                error_code="CANNOT_EXTEND_SUSPENDED_TRIAL",
            )

        base_dt = (
            max(now, institute.trial_ends_at)
            if institute.trial_ends_at is not None
            else now
        )
        new_trial_ends_at = base_dt + timedelta(days=payload.extend_days)
        institute.plan_status = "Trial"
        institute.trial_ends_at = new_trial_ends_at
        institute.updated_by = actor.id
        institute.updated_at = now
        await db.flush()

        add_audit_log(
            db,
            actor=actor,
            institute_id=institute.id,
            entity_type="institute",
            entity_id=institute.id,
            action="TRIAL_EXTENDED",
            reason=payload.reason,
            metadata={
                "extend_days": payload.extend_days,
                "trial_ends_at": new_trial_ends_at.isoformat(),
            },
        )

    return SuperAdminExtendTrialResponse.model_validate(institute)
