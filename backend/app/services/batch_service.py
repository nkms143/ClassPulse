"""Batch / Class master service (REQ-003, REQ-015)."""

from uuid import UUID

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.utils import normalize_name, normalize_whitespace, now_ist
from app.models.batch import Batch
from app.models.student import Student
from app.models.user import User
from app.schemas.batch import (
    BatchCreateRequest,
    BatchCreateResponse,
    BatchListItem,
    BatchListResponse,
    BatchUpdateRequest,
    BatchUpdateResponse,
)
from app.services.audit_service import add_audit_log


async def list_batches(
    db: AsyncSession, *, institute_id: UUID, is_active: bool | None
) -> BatchListResponse:
    """List batches scoped to current_user.institute_id with active student count (API-008)."""
    active_count_subq = (
        select(Student.batch_id, func.count(Student.id).label("active_count"))
        .where(Student.institute_id == institute_id, Student.status == "Active")
        .group_by(Student.batch_id)
        .subquery()
    )

    stmt = (
        select(
            Batch,
            func.coalesce(active_count_subq.c.active_count, 0).label("active_student_count"),
        )
        .outerjoin(active_count_subq, Batch.id == active_count_subq.c.batch_id)
        .where(Batch.institute_id == institute_id)
        .order_by(Batch.is_active.desc(), Batch.batch_name.asc())
    )
    if is_active is not None:
        stmt = stmt.where(Batch.is_active == is_active)

    rows = (await db.execute(stmt)).all()
    items = [
        BatchListItem(
            id=batch.id,
            batch_name=batch.batch_name,
            schedule_description=batch.schedule_description,
            default_monthly_fee=batch.default_monthly_fee,
            is_active=batch.is_active,
            active_student_count=int(active_count),
            created_at=batch.created_at,
            updated_at=batch.updated_at,
        )
        for batch, active_count in rows
    ]
    return BatchListResponse(items=items, total=len(items))


async def create_batch(
    db: AsyncSession, payload: BatchCreateRequest, actor: User
) -> BatchCreateResponse:
    """Create a new tuition batch with duplicate-name protection (API-009)."""
    cleaned_name = normalize_whitespace(payload.batch_name)
    norm_name = normalize_name(cleaned_name)
    cleaned_sched = (
        normalize_whitespace(payload.schedule_description)
        if payload.schedule_description is not None and payload.schedule_description.strip()
        else None
    )

    try:
        async with db.begin():
            existing = (
                await db.execute(
                    select(Batch.id).where(
                        Batch.institute_id == actor.institute_id,
                        func.lower(func.regexp_replace(func.btrim(Batch.batch_name), r"\s+", " ", "g"))
                        == norm_name,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                raise AppException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A batch with this name already exists.",
                    error_code="DUPLICATE_BATCH_NAME",
                )

            now = now_ist()
            batch = Batch(
                institute_id=actor.institute_id,
                batch_name=cleaned_name,
                schedule_description=cleaned_sched,
                default_monthly_fee=payload.default_monthly_fee,
                is_active=True,
                created_by=actor.id,
                updated_by=actor.id,
                created_at=now,
                updated_at=now,
            )
            db.add(batch)
            await db.flush()

            add_audit_log(
                db,
                actor=actor,
                entity_type="batch",
                entity_id=batch.id,
                action="CREATE",
                metadata={
                    "batch_name": batch.batch_name,
                    "default_monthly_fee": str(batch.default_monthly_fee),
                },
            )
    except IntegrityError as exc:
        raise AppException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A batch with this name already exists.",
            error_code="DUPLICATE_BATCH_NAME",
        ) from exc

    return BatchCreateResponse.model_validate(batch)


async def update_batch(
    db: AsyncSession, batch_id: UUID, payload: BatchUpdateRequest, actor: User
) -> BatchUpdateResponse:
    """Update or archive a batch atomically (API-010)."""
    try:
        async with db.begin():
            batch = (
                await db.execute(
                    select(Batch)
                    .where(Batch.id == batch_id, Batch.institute_id == actor.institute_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if batch is None:
                raise AppException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Batch not found.",
                    error_code="BATCH_NOT_FOUND",
                )

            if payload.is_active is False and batch.is_active is True:
                active_students = (
                    await db.execute(
                        select(func.count(Student.id)).where(
                            Student.batch_id == batch_id,
                            Student.institute_id == actor.institute_id,
                            Student.status == "Active",
                        )
                    )
                ).scalar_one()
                if active_students > 0:
                    raise AppException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Cannot deactivate a batch that currently has Active students assigned.",
                        error_code="BATCH_HAS_ACTIVE_STUDENTS",
                    )

            action = "UPDATE"
            changed_fields: list[str] = []

            if payload.batch_name is not None:
                cleaned_name = normalize_whitespace(payload.batch_name)
                norm_name = normalize_name(cleaned_name)
                conflict = (
                    await db.execute(
                        select(Batch.id).where(
                            Batch.institute_id == actor.institute_id,
                            Batch.id != batch_id,
                            func.lower(
                                func.regexp_replace(func.btrim(Batch.batch_name), r"\s+", " ", "g")
                            )
                            == norm_name,
                        )
                    )
                ).scalar_one_or_none()
                if conflict is not None:
                    raise AppException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="A batch with this name already exists.",
                        error_code="DUPLICATE_BATCH_NAME",
                    )
                batch.batch_name = cleaned_name
                changed_fields.append("batch_name")

            if payload.schedule_description is not None:
                batch.schedule_description = (
                    normalize_whitespace(payload.schedule_description)
                    if payload.schedule_description.strip()
                    else None
                )
                changed_fields.append("schedule_description")

            if payload.default_monthly_fee is not None:
                batch.default_monthly_fee = payload.default_monthly_fee
                changed_fields.append("default_monthly_fee")

            if payload.is_active is not None and payload.is_active != batch.is_active:
                action = "DEACTIVATE" if payload.is_active is False else "REACTIVATE"
                batch.is_active = payload.is_active
                changed_fields.append("is_active")

            batch.updated_by = actor.id
            batch.updated_at = now_ist()
            await db.flush()

            add_audit_log(
                db,
                actor=actor,
                entity_type="batch",
                entity_id=batch.id,
                action=action,
                metadata={"changed_fields": changed_fields, "is_active": batch.is_active},
            )
    except IntegrityError as exc:
        raise AppException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A batch with this name already exists.",
            error_code="DUPLICATE_BATCH_NAME",
        ) from exc

    return BatchUpdateResponse.model_validate(batch)
