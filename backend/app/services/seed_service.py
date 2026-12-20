"""Startup seeding service for super_admin and optional bootstrap institute/admin."""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.security import hash_password_async
from app.core.utils import normalize_whitespace, now_ist
from app.models.fee_head import FeeHead
from app.models.institute import Institute
from app.models.user import User


async def seed_startup_data(session_factory: async_sessionmaker[AsyncSession]) -> None:
    """Seed platform super_admin and optional bootstrap institute/admin on startup."""
    settings = get_settings()
    settings.pdf_storage_path.mkdir(parents=True, exist_ok=True)

    async with session_factory() as db:
        async with db.begin():
            now = now_ist()

            # 1. Seed platform super_admin from SUPER_ADMIN_EMAIL / SUPER_ADMIN_PASSWORD
            if settings.SUPER_ADMIN_EMAIL and settings.SUPER_ADMIN_PASSWORD:
                super_email = settings.SUPER_ADMIN_EMAIL.strip().lower()
                existing_super = (
                    await db.execute(select(User).where(func.lower(User.email) == super_email))
                ).scalar_one_or_none()
                if existing_super is None:
                    super_admin = User(
                        institute_id=None,
                        full_name=normalize_whitespace(
                            settings.SUPER_ADMIN_NAME or "Platform Super Admin"
                        ),
                        email=super_email,
                        password_hash=await hash_password_async(settings.SUPER_ADMIN_PASSWORD),
                        role="super_admin",
                        is_active=True,
                        created_by=None,
                        updated_by=None,
                        created_at=now,
                        updated_at=now,
                    )
                    db.add(super_admin)

            # 2. Optional bootstrap institute + admin for local/dev convenience
            if settings.BOOTSTRAP_ADMIN_EMAIL and settings.BOOTSTRAP_ADMIN_PASSWORD:
                bootstrap_email = settings.BOOTSTRAP_ADMIN_EMAIL.strip().lower()
                existing_bootstrap = (
                    await db.execute(
                        select(User).where(func.lower(User.email) == bootstrap_email)
                    )
                ).scalar_one_or_none()
                if existing_bootstrap is None:
                    institute = (
                        await db.execute(
                            select(Institute).order_by(Institute.created_at.asc()).limit(1)
                        )
                    ).scalar_one_or_none()
                    if institute is None:
                        institute = Institute(
                            institute_name=settings.DEFAULT_INSTITUTE_NAME,
                            address=settings.DEFAULT_INSTITUTE_ADDRESS,
                            phone=settings.DEFAULT_INSTITUTE_PHONE,
                            upi_id=settings.DEFAULT_INSTITUTE_UPI_ID,
                            plan_status="Active",
                            trial_ends_at=None,
                            is_active=True,
                            created_by=None,
                            updated_by=None,
                            created_at=now,
                            updated_at=now,
                        )
                        db.add(institute)
                        await db.flush()

                    admin_name = normalize_whitespace(
                        settings.BOOTSTRAP_ADMIN_NAME or "Institute Admin"
                    )
                    admin = User(
                        institute_id=institute.id,
                        full_name=admin_name,
                        email=bootstrap_email,
                        password_hash=await hash_password_async(settings.BOOTSTRAP_ADMIN_PASSWORD),
                        role="admin",
                        is_active=True,
                        created_by=None,
                        updated_by=None,
                        created_at=now,
                        updated_at=now,
                    )
                    db.add(admin)
                    await db.flush()

                    existing_default_head = (
                        await db.execute(
                            select(FeeHead.id).where(
                                FeeHead.institute_id == institute.id,
                                FeeHead.is_system_default.is_(True),
                            )
                        )
                    ).scalar_one_or_none()
                    if existing_default_head is None:
                        db.add(
                            FeeHead(
                                institute_id=institute.id,
                                head_name="Tuition Fee",
                                default_amount=Decimal("1000.00"),
                                is_monthly=True,
                                is_system_default=True,
                                is_active=True,
                                created_by=admin.id,
                                updated_by=admin.id,
                                created_at=now,
                                updated_at=now,
                            )
                        )
