"""Service layer for institute type toggle, fee_heads, and student_fee_overrides (API-055..API-061)."""

from datetime import date
from decimal import Decimal
from typing import cast
from uuid import UUID

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.utils import normalize_name, normalize_whitespace, now_ist, today_ist
from app.models.batch import Batch
from app.models.fee_head import FeeHead
from app.models.fee_receipt import FeeReceipt
from app.models.institute import Institute
from app.models.student import Student
from app.models.student_fee_history import StudentFeeHistory
from app.models.student_fee_override import StudentFeeOverride
from app.models.teacher_assignment import TeacherFeeHeadPermission
from app.models.user import User
from app.schemas.common import InstituteType
from app.schemas.v3 import (
    FeeHeadCreateRequest,
    FeeHeadCreateResponse,
    FeeHeadListItem,
    FeeHeadListResponse,
    FeeHeadUpdateRequest,
    FeeHeadUpdateResponse,
    InstituteTypeUpdateRequest,
    InstituteTypeUpdateResponse,
    StudentFeeOverrideCreateRequest,
    StudentFeeOverrideCreateResponse,
    StudentFeeOverrideListItem,
    StudentFeeOverrideListResponse,
    StudentFeeOverrideUpdateRequest,
    StudentFeeOverrideUpdateResponse,
)
from app.services.audit_service import add_audit_log
from app.services.fee_service import academic_session_bounds

TWO_PLACES = Decimal("0.01")


def _q(val: Decimal) -> Decimal:
    return val.quantize(TWO_PLACES)


async def update_institute_type(
    db: AsyncSession,
    institute_id: UUID,
    payload: InstituteTypeUpdateRequest,
    actor: User,
) -> InstituteTypeUpdateResponse:
    """Super-admin switch of institutes.institute_type between 'tuition' and 'school' (API-055)."""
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

        if (
            getattr(institute, "institute_type", "tuition") == "school"
            and payload.institute_type == "tuition"
        ):
            non_system_heads = (
                await db.execute(
                    select(func.count(FeeHead.id)).where(
                        FeeHead.institute_id == institute_id,
                        FeeHead.is_system_default.is_(False),
                    )
                )
            ).scalar_one()
            non_tuition_receipts = (
                await db.execute(
                    select(func.count(FeeReceipt.id))
                    .join(FeeHead, FeeReceipt.fee_head_id == FeeHead.id)
                    .where(
                        FeeReceipt.institute_id == institute_id,
                        FeeHead.is_system_default.is_(False),
                    )
                )
            ).scalar_one()
            if non_system_heads > 0 or non_tuition_receipts > 0:
                raise AppException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Cannot downgrade from school to tuition while non-system fee heads or non-Tuition receipts exist.",
                    error_code="INSTITUTE_TYPE_DOWNGRADE_BLOCKED",
                )
            zero_batches = (
                await db.execute(
                    select(func.count(Batch.id)).where(
                        Batch.institute_id == institute_id,
                        Batch.default_monthly_fee == Decimal("0.00"),
                    )
                )
            ).scalar_one()
            zero_students = (
                await db.execute(
                    select(func.count(Student.id)).where(
                        Student.institute_id == institute_id,
                        Student.monthly_fee_amount == Decimal("0.00"),
                    )
                )
            ).scalar_one()
            zero_history = (
                await db.execute(
                    select(func.count(StudentFeeHistory.id)).where(
                        StudentFeeHistory.institute_id == institute_id,
                        StudentFeeHistory.effective_to.is_(None),
                        StudentFeeHistory.monthly_fee_amount == Decimal("0.00"),
                    )
                )
            ).scalar_one()
            zero_tuition_head = (
                await db.execute(
                    select(func.count(FeeHead.id)).where(
                        FeeHead.institute_id == institute_id,
                        FeeHead.is_system_default.is_(True),
                        FeeHead.default_amount == Decimal("0.00"),
                    )
                )
            ).scalar_one()
            if (
                zero_batches > 0
                or zero_students > 0
                or zero_history > 0
                or zero_tuition_head > 0
            ):
                raise AppException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Cannot downgrade from school to tuition while 0.00 tuition fees exist.",
                    error_code="INSTITUTE_TYPE_DOWNGRADE_BLOCKED",
                )

        institute.institute_type = payload.institute_type
        institute.updated_by = actor.id
        institute.updated_at = now
        await db.flush()

        add_audit_log(
            db,
            actor=actor,
            institute_id=institute.id,
            entity_type="institute",
            entity_id=institute.id,
            action="INSTITUTE_TYPE_UPDATED",
            metadata={"institute_type": payload.institute_type},
        )

    return InstituteTypeUpdateResponse(
        id=institute.id,
        institute_name=institute.institute_name,
        institute_type=cast(InstituteType, institute.institute_type),
        updated_by=institute.updated_by,
        updated_at=institute.updated_at,
    )


async def list_fee_heads(
    db: AsyncSession,
    *,
    actor: User,
    is_active: bool | None = None,
) -> FeeHeadListResponse:
    """List institute-scoped fee heads; teachers require can_collect_fees=True and see only permitted active heads (API-056)."""
    if actor.role == "teacher":
        if not getattr(actor, "can_collect_fees", False):
            raise AppException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to view or collect fees.",
                error_code="FORBIDDEN",
            )
        perm_ids = (
            await db.execute(
                select(TeacherFeeHeadPermission.fee_head_id).where(
                    TeacherFeeHeadPermission.institute_id == actor.institute_id,
                    TeacherFeeHeadPermission.user_id == actor.id,
                )
            )
        ).scalars().all()
        if not perm_ids:
            return FeeHeadListResponse(items=[])
        rows = (
            await db.execute(
                select(FeeHead)
                .where(
                    FeeHead.institute_id == actor.institute_id,
                    FeeHead.is_active.is_(True),
                    FeeHead.id.in_(list(perm_ids)),
                )
                .order_by(FeeHead.is_system_default.desc(), FeeHead.head_name.asc())
            )
        ).scalars().all()
    else:
        conditions = [FeeHead.institute_id == actor.institute_id]
        if is_active is not None:
            conditions.append(FeeHead.is_active == is_active)
        rows = (
            await db.execute(
                select(FeeHead)
                .where(*conditions)
                .order_by(FeeHead.is_system_default.desc(), FeeHead.head_name.asc())
            )
        ).scalars().all()

    return FeeHeadListResponse(
        items=[
            FeeHeadListItem(
                id=fh.id,
                head_name=fh.head_name,
                default_amount=fh.default_amount,
                is_monthly=fh.is_monthly,
                is_system_default=fh.is_system_default,
                is_active=fh.is_active,
                created_at=fh.created_at,
                updated_at=fh.updated_at,
            )
            for fh in rows
        ]
    )


async def create_fee_head(
    db: AsyncSession, payload: FeeHeadCreateRequest, actor: User
) -> FeeHeadCreateResponse:
    """Create a configurable fee head (school mode only) (API-057)."""
    cleaned_name = normalize_whitespace(payload.head_name)
    norm_target = normalize_name(cleaned_name)
    now = now_ist()

    try:
        async with db.begin():
            institute = (
                await db.execute(select(Institute).where(Institute.id == actor.institute_id))
            ).scalar_one()
            if getattr(institute, "institute_type", "tuition") == "tuition":
                raise AppException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Institute is in tuition mode; only the system Tuition Fee head is allowed.",
                    error_code="TUITION_MODE_ONLY",
                )

            existing_heads = (
                await db.execute(
                    select(FeeHead).where(FeeHead.institute_id == actor.institute_id)
                )
            ).scalars().all()
            if any(normalize_name(h.head_name) == norm_target for h in existing_heads):
                raise AppException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A fee head with this name already exists.",
                    error_code="DUPLICATE_FEE_HEAD",
                )

            fh = FeeHead(
                institute_id=actor.institute_id,
                head_name=cleaned_name,
                default_amount=_q(payload.default_amount),
                is_monthly=payload.is_monthly,
                is_system_default=False,
                is_active=True,
                created_by=actor.id,
                updated_by=actor.id,
                created_at=now,
                updated_at=now,
            )
            db.add(fh)
            await db.flush()

            add_audit_log(
                db,
                actor=actor,
                entity_type="fee_head",
                entity_id=fh.id,
                action="CREATE",
                metadata={
                    "head_name": fh.head_name,
                    "default_amount": str(fh.default_amount),
                    "is_monthly": fh.is_monthly,
                },
            )
    except IntegrityError as exc:
        raise AppException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A fee head with this name already exists.",
            error_code="DUPLICATE_FEE_HEAD",
        ) from exc

    return FeeHeadCreateResponse(
        id=fh.id,
        head_name=fh.head_name,
        default_amount=fh.default_amount,
        is_monthly=fh.is_monthly,
        is_system_default=fh.is_system_default,
        is_active=fh.is_active,
        created_by=fh.created_by,
        updated_by=fh.updated_by,
        created_at=fh.created_at,
        updated_at=fh.updated_at,
    )


async def update_fee_head(
    db: AsyncSession, fee_head_id: UUID, payload: FeeHeadUpdateRequest, actor: User
) -> FeeHeadUpdateResponse:
    """Update or soft-deactivate a fee head (system head cannot be deactivated) (API-058)."""
    now = now_ist()
    try:
        async with db.begin():
            fh = (
                await db.execute(
                    select(FeeHead)
                    .where(FeeHead.id == fee_head_id, FeeHead.institute_id == actor.institute_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if fh is None:
                raise AppException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Fee head not found.",
                    error_code="FEE_HEAD_NOT_FOUND",
                )

            if fh.is_system_default and payload.is_active is False:
                raise AppException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="System 'Tuition Fee' head cannot be deactivated.",
                    error_code="SYSTEM_FEE_HEAD_IMMUTABLE",
                )

            changed: list[str] = []
            action = "UPDATE"
            if payload.head_name is not None:
                cleaned_name = normalize_whitespace(payload.head_name)
                norm_target = normalize_name(cleaned_name)
                others = (
                    await db.execute(
                        select(FeeHead).where(
                            FeeHead.institute_id == actor.institute_id,
                            FeeHead.id != fh.id,
                        )
                    )
                ).scalars().all()
                if any(normalize_name(o.head_name) == norm_target for o in others):
                    raise AppException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="A fee head with this name already exists.",
                        error_code="DUPLICATE_FEE_HEAD",
                    )
                fh.head_name = cleaned_name
                changed.append("head_name")

            if payload.default_amount is not None:
                if not fh.is_system_default and payload.default_amount <= Decimal("0.00"):
                    raise AppException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail="Custom fee head default_amount must be greater than 0.",
                        error_code="VALIDATION_ERROR",
                    )
                fh.default_amount = _q(payload.default_amount)
                changed.append("default_amount")

            if payload.is_active is not None and payload.is_active != fh.is_active:
                action = "DEACTIVATE" if payload.is_active is False else "REACTIVATE"
                fh.is_active = payload.is_active
                changed.append("is_active")

            fh.updated_by = actor.id
            fh.updated_at = now
            await db.flush()

            add_audit_log(
                db,
                actor=actor,
                entity_type="fee_head",
                entity_id=fh.id,
                action=action,
                metadata={"changed_fields": changed, "is_active": fh.is_active},
            )
    except IntegrityError as exc:
        raise AppException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A fee head with this name already exists.",
            error_code="DUPLICATE_FEE_HEAD",
        ) from exc

    return FeeHeadUpdateResponse(
        id=fh.id,
        head_name=fh.head_name,
        default_amount=fh.default_amount,
        is_monthly=fh.is_monthly,
        is_system_default=fh.is_system_default,
        is_active=fh.is_active,
        updated_by=fh.updated_by,
        updated_at=fh.updated_at,
    )


async def list_student_fee_overrides(
    db: AsyncSession,
    *,
    institute_id: UUID,
    student_id: UUID | None = None,
    fee_head_id: UUID | None = None,
    is_enrolled: bool | None = None,
) -> StudentFeeOverrideListResponse:
    """List effective-dated student_fee_overrides scoped to institute_id (API-059)."""
    conditions = [StudentFeeOverride.institute_id == institute_id]
    if student_id is not None:
        conditions.append(StudentFeeOverride.student_id == student_id)
    if fee_head_id is not None:
        conditions.append(StudentFeeOverride.fee_head_id == fee_head_id)
    if is_enrolled is not None:
        conditions.append(StudentFeeOverride.is_enrolled == is_enrolled)

    rows = (
        await db.execute(
            select(StudentFeeOverride, FeeHead.head_name)
            .join(FeeHead, StudentFeeOverride.fee_head_id == FeeHead.id)
            .where(*conditions)
            .order_by(StudentFeeOverride.effective_from.desc(), FeeHead.head_name.asc())
        )
    ).all()

    return StudentFeeOverrideListResponse(
        items=[
            StudentFeeOverrideListItem(
                id=ov.id,
                student_id=ov.student_id,
                fee_head_id=ov.fee_head_id,
                head_name=head_name,
                is_enrolled=ov.is_enrolled,
                amount=ov.amount,
                effective_from=ov.effective_from,
                created_by=ov.created_by,
                updated_by=ov.updated_by,
                created_at=ov.created_at,
                updated_at=ov.updated_at,
            )
            for ov, head_name in rows
        ]
    )


async def create_student_fee_override(
    db: AsyncSession, payload: StudentFeeOverrideCreateRequest, actor: User
) -> StudentFeeOverrideCreateResponse:
    """Create opt-in monthly non-Tuition fee head override for a student (API-060)."""
    now = now_ist()
    try:
        async with db.begin():
            stu = (
                await db.execute(
                    select(Student)
                    .where(
                        Student.id == payload.student_id,
                        Student.institute_id == actor.institute_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if stu is None:
                raise AppException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Student not found.",
                    error_code="STUDENT_NOT_FOUND",
                )

            fh = (
                await db.execute(
                    select(FeeHead).where(
                        FeeHead.id == payload.fee_head_id,
                        FeeHead.institute_id == actor.institute_id,
                    )
                )
            ).scalar_one_or_none()
            if fh is None:
                raise AppException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Fee head not found.",
                    error_code="FEE_HEAD_NOT_FOUND",
                )

            if fh.is_system_default:
                raise AppException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Student fee overrides cannot be created for the system Tuition Fee head.",
                    error_code="INVALID_FEE_HEAD_FOR_OVERRIDE",
                )
            if not fh.is_active:
                raise AppException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Selected fee head is inactive.",
                    error_code="INACTIVE_FEE_HEAD",
                )

            today = today_ist()
            current_month_first = date(today.year, today.month, 1)
            if payload.effective_from < current_month_first:
                raise AppException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Backdated student fee overrides before the current IST month are forbidden.",
                    error_code="BACKDATED_OVERRIDE_FORBIDDEN",
                )

            eff_month = f"{payload.effective_from.year:04d}-{payload.effective_from.month:02d}"
            if not fh.is_monthly:
                s_start, s_end, _, _, _ = academic_session_bounds(eff_month)
                billed_rcpt = (
                    await db.execute(
                        select(FeeReceipt.id)
                        .where(
                            FeeReceipt.institute_id == actor.institute_id,
                            FeeReceipt.student_id == stu.id,
                            FeeReceipt.fee_head_id == fh.id,
                            FeeReceipt.fee_month >= s_start,
                            FeeReceipt.fee_month <= s_end,
                            FeeReceipt.status != "Voided",
                        )
                        .limit(1)
                    )
                ).scalar_one_or_none()
            else:
                billed_rcpt = (
                    await db.execute(
                        select(FeeReceipt.id)
                        .where(
                            FeeReceipt.institute_id == actor.institute_id,
                            FeeReceipt.student_id == stu.id,
                            FeeReceipt.fee_head_id == fh.id,
                            FeeReceipt.fee_month == eff_month,
                            FeeReceipt.status != "Voided",
                        )
                        .limit(1)
                    )
                ).scalar_one_or_none()
            if billed_rcpt is not None:
                raise AppException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Cannot create an override for a period that already has non-voided receipts.",
                    error_code="OVERRIDE_ALREADY_BILLED",
                )

            existing = (
                await db.execute(
                    select(StudentFeeOverride.id).where(
                        StudentFeeOverride.student_id == stu.id,
                        StudentFeeOverride.fee_head_id == fh.id,
                        StudentFeeOverride.effective_from == payload.effective_from,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                raise AppException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="An override for this student, fee head, and effective_from already exists.",
                    error_code="DUPLICATE_STUDENT_FEE_OVERRIDE",
                )

            snapshot_amount = _q(payload.amount if payload.amount is not None else fh.default_amount)
            ov = StudentFeeOverride(
                institute_id=actor.institute_id,
                student_id=stu.id,
                fee_head_id=fh.id,
                is_enrolled=payload.is_enrolled,
                amount=snapshot_amount,
                effective_from=payload.effective_from,
                created_by=actor.id,
                updated_by=actor.id,
                created_at=now,
                updated_at=now,
            )
            db.add(ov)
            await db.flush()

            add_audit_log(
                db,
                actor=actor,
                entity_type="student_fee_override",
                entity_id=ov.id,
                action="OVERRIDE_UPSERTED",
                metadata={
                    "student_id": str(stu.id),
                    "fee_head_id": str(fh.id),
                    "is_enrolled": ov.is_enrolled,
                    "amount": str(ov.amount),
                    "effective_from": ov.effective_from.isoformat(),
                },
            )
    except IntegrityError as exc:
        raise AppException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An override for this student, fee head, and effective_from already exists.",
            error_code="DUPLICATE_STUDENT_FEE_OVERRIDE",
        ) from exc

    return StudentFeeOverrideCreateResponse(
        id=ov.id,
        student_id=ov.student_id,
        fee_head_id=ov.fee_head_id,
        is_enrolled=ov.is_enrolled,
        amount=ov.amount,
        effective_from=ov.effective_from,
        created_by=ov.created_by,
        updated_by=ov.updated_by,
        created_at=ov.created_at,
        updated_at=ov.updated_at,
    )


async def update_student_fee_override(
    db: AsyncSession,
    override_id: UUID,
    payload: StudentFeeOverrideUpdateRequest,
    actor: User,
) -> StudentFeeOverrideUpdateResponse:
    """Update is_enrolled or snapshot amount on an existing student_fee_overrides row (API-061)."""
    now = now_ist()
    async with db.begin():
        # 1. Unlocked lookup to resolve student_id (404 if not found)
        raw_ov_student = (
            await db.execute(
                select(StudentFeeOverride.student_id).where(
                    StudentFeeOverride.id == override_id,
                    StudentFeeOverride.institute_id == actor.institute_id,
                )
            )
        ).scalar_one_or_none()
        if raw_ov_student is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Student fee override not found.",
                error_code="OVERRIDE_NOT_FOUND",
            )
        ov_student_id = getattr(raw_ov_student, "student_id", raw_ov_student)

        # 2. Acquire students ... FOR UPDATE lock FIRST (consistent lock order)
        stu_locked = (
            await db.execute(
                select(Student.id)
                .where(
                    Student.id == ov_student_id,
                    Student.institute_id == actor.institute_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if stu_locked is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Student not found.",
                error_code="STUDENT_NOT_FOUND",
            )

        # 3. Re-read override WITH FOR UPDATE; 404 if it no longer exists
        ov = (
            await db.execute(
                select(StudentFeeOverride)
                .where(
                    StudentFeeOverride.id == override_id,
                    StudentFeeOverride.institute_id == actor.institute_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if ov is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Student fee override not found.",
                error_code="OVERRIDE_NOT_FOUND",
            )

        # 4. Re-run BOTH past-month check and already-billed check on freshly re-read row
        today = today_ist()
        current_month_first = date(today.year, today.month, 1)
        if ov.effective_from < current_month_first:
            raise AppException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot edit an override whose effective_from is in a past IST month.",
                error_code="BACKDATED_OVERRIDE_FORBIDDEN",
            )

        fh = (
            await db.execute(
                select(FeeHead).where(
                    FeeHead.id == ov.fee_head_id,
                    FeeHead.institute_id == actor.institute_id,
                )
            )
        ).scalar_one_or_none()
        ov_month = f"{ov.effective_from.year:04d}-{ov.effective_from.month:02d}"
        if fh is not None and not fh.is_monthly:
            s_start, s_end, _, _, _ = academic_session_bounds(ov_month)
            billed_rcpt = (
                await db.execute(
                    select(FeeReceipt.id)
                    .where(
                        FeeReceipt.institute_id == actor.institute_id,
                        FeeReceipt.student_id == ov.student_id,
                        FeeReceipt.fee_head_id == ov.fee_head_id,
                        FeeReceipt.fee_month >= s_start,
                        FeeReceipt.fee_month <= s_end,
                        FeeReceipt.status != "Voided",
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
        else:
            billed_rcpt = (
                await db.execute(
                    select(FeeReceipt.id)
                    .where(
                        FeeReceipt.institute_id == actor.institute_id,
                        FeeReceipt.student_id == ov.student_id,
                        FeeReceipt.fee_head_id == ov.fee_head_id,
                        FeeReceipt.fee_month == ov_month,
                        FeeReceipt.status != "Voided",
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
        if billed_rcpt is not None:
            raise AppException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot edit an override once non-voided receipts exist for its covered period.",
                error_code="OVERRIDE_ALREADY_BILLED",
            )

        if payload.is_enrolled is not None:
            ov.is_enrolled = payload.is_enrolled
        if payload.amount is not None:
            ov.amount = _q(payload.amount)
        ov.updated_by = actor.id
        ov.updated_at = now
        await db.flush()

        add_audit_log(
            db,
            actor=actor,
            entity_type="student_fee_override",
            entity_id=ov.id,
            action="OVERRIDE_UPSERTED",
            metadata={
                "student_id": str(ov.student_id),
                "fee_head_id": str(ov.fee_head_id),
                "is_enrolled": ov.is_enrolled,
                "amount": str(ov.amount),
            },
        )

    return StudentFeeOverrideUpdateResponse(
        id=ov.id,
        student_id=ov.student_id,
        fee_head_id=ov.fee_head_id,
        is_enrolled=ov.is_enrolled,
        amount=ov.amount,
        effective_from=ov.effective_from,
        updated_by=ov.updated_by,
        updated_at=ov.updated_at,
    )
