"""Startup seeding service for singleton institute_settings and optional bootstrap admin."""

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.security import hash_password
from app.core.utils import normalize_whitespace, now_ist
from app.models.institute_settings import InstituteSettings
from app.models.user import User


async def seed_startup_data(session_factory: async_sessionmaker[AsyncSession]) -> None:
    """Ensure singleton institute_settings exists and seed bootstrap admin if configured and users empty."""
    settings = get_settings()
    settings.pdf_storage_path.mkdir(parents=True, exist_ok=True)

    async with session_factory() as db:
        async with db.begin():
            now = now_ist()
            stmt = (
                pg_insert(InstituteSettings)
                .values(
                    singleton_key="default",
                    institute_name=settings.DEFAULT_INSTITUTE_NAME,
                    address=settings.DEFAULT_INSTITUTE_ADDRESS,
                    phone=settings.DEFAULT_INSTITUTE_PHONE,
                    upi_id=settings.DEFAULT_INSTITUTE_UPI_ID,
                    created_by=None,
                    updated_by=None,
                    created_at=now,
                    updated_at=now,
                )
                .on_conflict_do_nothing(index_elements=["singleton_key"])
            )
            await db.execute(stmt)

            if settings.BOOTSTRAP_ADMIN_EMAIL and settings.BOOTSTRAP_ADMIN_PASSWORD:
                user_count = (await db.execute(select(func.count(User.id)))).scalar_one()
                if user_count == 0:
                    admin_name = normalize_whitespace(
                        settings.BOOTSTRAP_ADMIN_NAME or "Institute Admin"
                    )
                    admin_email = settings.BOOTSTRAP_ADMIN_EMAIL.strip().lower()
                    admin = User(
                        full_name=admin_name,
                        email=admin_email,
                        password_hash=hash_password(settings.BOOTSTRAP_ADMIN_PASSWORD),
                        role="admin",
                        is_active=True,
                        created_by=None,
                        updated_by=None,
                        created_at=now,
                        updated_at=now,
                    )
                    db.add(admin)
