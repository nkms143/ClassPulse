"""Authentication and Flow B self-service registration service (REQ-001, REQ-020, REQ-021)."""

import secrets
import logging
logger = logging.getLogger(__name__)


from datetime import datetime, timedelta
from decimal import Decimal
from typing import cast

from fastapi import BackgroundTasks, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.dependencies import validate_institute_access
from app.services.whatsapp_service import is_whatsapp_automation_allowed
from app.core.exceptions import AppException
from app.core.security import (
    create_access_token,
    hash_otp,
    hash_password,
    hash_password_async,
    verify_otp,
    verify_password_async,
)
from app.core.utils import normalize_whitespace, now_ist
from app.models.fee_head import FeeHead
from app.models.institute import Institute
from app.models.registration_otp import RegistrationOtp
from app.models.user import User
from app.schemas.auth import (
    AuthMeResponse,
    AuthUserSummary,
    ForgotPasswordResetRequest,
    ForgotPasswordResetResponse,
    ForgotPasswordSendOtpRequest,
    ForgotPasswordSendOtpResponse,
    LoginRequest,
    LoginResponse,
    RegisterInstituteSendOtpRequest,
    RegisterInstituteSendOtpResponse,
    RegisterInstituteSummary,
    RegisterInstituteVerifyRequest,
    RegisterInstituteVerifyResponse,
)
from app.schemas.common import CanonicalRoleType, InstituteType, PlanStatusType
from app.services.audit_service import add_audit_log
from app.services.email_service import (
    send_password_changed_alert,
    send_password_reset_otp_email,
    send_registration_otp_email,
    send_super_admin_signup_alert,
)

DUMMY_BCRYPT_HASH = hash_password("classpulse-constant-time-dummy-password")
OTP_EXPIRY_SECONDS = 600
OTP_COOLDOWN_SECONDS = 60
OTP_MAX_ATTEMPTS = 5
OTP_PURPOSE_REGISTER_INSTITUTE = "register_institute"
OTP_PURPOSE_PASSWORD_RESET = "password_reset"
TRIAL_DAYS = 14


async def authenticate_user(db: AsyncSession, payload: LoginRequest) -> LoginResponse:
    """Authenticate email/password, enforce tenant lockout, and return signed JWT (API-001)."""
    normalized_email = payload.email.strip().lower()
    result = await db.execute(select(User).where(func.lower(User.email) == normalized_email))
    user = result.scalar_one_or_none()

    if user is None or not user.is_active:
        await verify_password_async(payload.password, DUMMY_BCRYPT_HASH)
        raise AppException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            error_code="INVALID_CREDENTIALS",
        )

    if not await verify_password_async(payload.password, user.password_hash):
        raise AppException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            error_code="INVALID_CREDENTIALS",
        )

    institute: Institute | None = None
    if user.institute_id is not None:
        inst_result = await db.execute(
            select(Institute).where(Institute.id == user.institute_id)
        )
        institute = inst_result.scalar_one_or_none()
        validate_institute_access(institute)

    token, expires_in = create_access_token(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        institute_id=user.institute_id,
        token_version=getattr(user, "token_version", 1) or 1,
    )
    user_summary = AuthUserSummary(
        id=user.id,
        full_name=user.full_name,
        email=user.email,
        role=cast(CanonicalRoleType, user.role),
        institute_id=user.institute_id,
        institute_type=cast(InstituteType, getattr(institute, "institute_type", "tuition"))
        if institute is not None
        else None,
        allow_multiple_classes=bool(getattr(user, "allow_multiple_classes", False)),
        can_collect_fees=bool(getattr(user, "can_collect_fees", False)),
        is_active=user.is_active,
    )
    return LoginResponse(
        access_token=token,
        token_type="bearer",
        expires_in=expires_in,
        user=user_summary,
    )


async def get_auth_me(db: AsyncSession, current_user: User) -> AuthMeResponse:
    """Return authenticated user profile enriched with institute lifecycle metadata (API-002)."""
    institute: Institute | None = None
    if current_user.institute_id is not None:
        institute = (
            await db.execute(
                select(Institute).where(Institute.id == current_user.institute_id)
            )
        ).scalar_one_or_none()

    settings = get_settings()
    wa_enabled = (
        False
        if current_user.role == "super_admin" or current_user.institute_id is None
        else is_whatsapp_automation_allowed(current_user.institute_id, settings)
    )
    wa_operator_window = (
        settings.WHATSAPP_OPERATOR_RECEIPT_WINDOW_DAYS
        if (current_user.role == "operator" and wa_enabled)
        else None
    )

    return AuthMeResponse(
        id=current_user.id,
        full_name=current_user.full_name,
        email=current_user.email,
        role=cast(CanonicalRoleType, current_user.role),
        institute_id=current_user.institute_id,
        institute_name=institute.institute_name if institute is not None else None,
        institute_type=cast(InstituteType, getattr(institute, "institute_type", "tuition"))
        if institute is not None
        else None,
        allow_multiple_classes=bool(getattr(current_user, "allow_multiple_classes", False)),
        can_collect_fees=bool(getattr(current_user, "can_collect_fees", False)),
        plan_status=cast(PlanStatusType, institute.plan_status) if institute is not None else None,
        trial_ends_at=institute.trial_ends_at if institute is not None else None,
        is_active=current_user.is_active,
        whatsapp_automation_enabled=wa_enabled,
        whatsapp_operator_receipt_window_days=wa_operator_window,
        created_at=current_user.created_at,
        updated_at=current_user.updated_at,
    )


async def _send_registration_otp_email_safe(
    *,
    to_email: str,
    otp_code: str,
    expires_in_seconds: int,
) -> None:
    """Dispatch registration OTP email without raising unhandled background exceptions."""
    try:
        await send_registration_otp_email(to_email, otp_code, expires_in_seconds)
    except Exception as exc:
        logger.warning(
            "Registration OTP email failed (%s): %s",
            to_email,
            type(exc).__name__,
        )


async def send_registration_otp(
    db: AsyncSession,
    payload: RegisterInstituteSendOtpRequest,
    background_tasks: BackgroundTasks | None = None,
) -> RegisterInstituteSendOtpResponse:
    """Flow B Step 1: Enforce 60s cooldown, store hashed 6-digit OTP (10m expiry), and email OTP (API-033)."""
    normalized_email = payload.email.strip().lower()
    now = now_ist()

    async with db.begin():
        existing_user = (
            await db.execute(select(User.id).where(func.lower(User.email) == normalized_email))
        ).scalar_one_or_none()
        if existing_user is not None:
            raise AppException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email already exists.",
                error_code="EMAIL_ALREADY_EXISTS",
            )

        latest_otp = (
            await db.execute(
                select(RegistrationOtp)
                .where(
                    RegistrationOtp.email == normalized_email,
                    RegistrationOtp.purpose == OTP_PURPOSE_REGISTER_INSTITUTE,
                )
                .order_by(RegistrationOtp.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

        if latest_otp is not None and latest_otp.created_at is not None:
            elapsed = (now - latest_otp.created_at).total_seconds()
            if elapsed < OTP_COOLDOWN_SECONDS:
                raise AppException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Please wait before requesting another verification code.",
                    error_code="OTP_COOLDOWN_ACTIVE",
                )

        otp_code = f"{secrets.randbelow(1_000_000):06d}"
        otp_row = RegistrationOtp(
            email=normalized_email,
            purpose=OTP_PURPOSE_REGISTER_INSTITUTE,
            otp_hash=hash_otp(otp_code),
            attempt_count=0,
            expires_at=now + timedelta(seconds=OTP_EXPIRY_SECONDS),
            verified_at=None,
            created_by=None,
            updated_by=None,
            created_at=now,
            updated_at=now,
        )
        db.add(otp_row)

    if background_tasks is not None:
        background_tasks.add_task(
            _send_registration_otp_email_safe,
            to_email=normalized_email,
            otp_code=otp_code,
            expires_in_seconds=OTP_EXPIRY_SECONDS,
        )
    else:
        await _send_registration_otp_email_safe(
            to_email=normalized_email,
            otp_code=otp_code,
            expires_in_seconds=OTP_EXPIRY_SECONDS,
        )

    return RegisterInstituteSendOtpResponse(
        message="Verification code sent to your email address.",
        email=normalized_email,
        expires_in_seconds=OTP_EXPIRY_SECONDS,
        cooldown_seconds=OTP_COOLDOWN_SECONDS,
    )


async def _send_super_admin_signup_alert_safe(
    *,
    institute_name: str,
    owner_email: str,
    phone: str,
    trial_ends_at: datetime,
) -> None:
    """Dispatch super-admin signup alert without failing the registration flow."""
    try:
        await send_super_admin_signup_alert(
            institute_name=institute_name,
            owner_email=owner_email,
            phone=phone,
            trial_ends_at=trial_ends_at,
        )
    except Exception as exc:
        logger.warning(
            "Super Admin signup alert email failed %s (%s): %s",
            institute_name,
            owner_email,
            type(exc).__name__,
        )


async def verify_and_register_institute(
    db: AsyncSession,
    payload: RegisterInstituteVerifyRequest,
    background_tasks: BackgroundTasks | None = None,
) -> RegisterInstituteVerifyResponse:
    """Flow B Step 2: Verify OTP, atomically create 14-day Trial institute + admin + audit log (API-034)."""
    normalized_email = payload.email.strip().lower()
    now = now_ist()
    trial_ends_at = now + timedelta(days=TRIAL_DAYS)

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
                    detail="An account with this email already exists.",
                    error_code="EMAIL_ALREADY_EXISTS",
                )

            otp_row = (
                await db.execute(
                    select(RegistrationOtp)
                    .where(
                        RegistrationOtp.email == normalized_email,
                        RegistrationOtp.purpose == OTP_PURPOSE_REGISTER_INSTITUTE,
                    )
                    .order_by(RegistrationOtp.created_at.desc())
                    .limit(1)
                    .with_for_update()
                )
            ).scalar_one_or_none()

            if otp_row is None:
                raise AppException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="No pending verification code found for this email.",
                    error_code="INVALID_OTP",
                )

            if otp_row.verified_at is not None:
                raise AppException(
                    status_code=status.HTTP_410_GONE,
                    detail="This verification code has already been used.",
                    error_code="OTP_ALREADY_USED",
                )

            if otp_row.expires_at <= now:
                raise AppException(
                    status_code=status.HTTP_410_GONE,
                    detail="This verification code has expired. Please request a new code.",
                    error_code="OTP_EXPIRED",
                )

            if otp_row.attempt_count >= OTP_MAX_ATTEMPTS:
                raise AppException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Maximum OTP verification attempts exceeded. Please request a new code.",
                    error_code="OTP_MAX_ATTEMPTS_EXCEEDED",
                )

            if not verify_otp(payload.otp, otp_row.otp_hash):
                otp_row.attempt_count += 1
                otp_row.updated_at = now
                await db.commit()
                if otp_row.attempt_count >= OTP_MAX_ATTEMPTS:
                    raise AppException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail="Maximum OTP verification attempts exceeded. Please request a new code.",
                        error_code="OTP_MAX_ATTEMPTS_EXCEEDED",
                    )
                raise AppException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid verification code.",
                    error_code="INVALID_OTP",
                )

            # Mark OTP verified
            otp_row.verified_at = now
            otp_row.updated_at = now

            # Create institute (14-day Trial)
            institute = Institute(
                institute_name=normalize_whitespace(payload.institute_name),
                address=normalize_whitespace(payload.address),
                phone=payload.phone.strip(),
                upi_id=payload.upi_id.strip(),
                plan_status="Trial",
                trial_ends_at=trial_ends_at,
                is_active=True,
                created_by=None,
                updated_by=None,
                created_at=now,
                updated_at=now,
            )
            db.add(institute)
            await db.flush()

            # Create initial admin user
            admin_user = User(
                institute_id=institute.id,
                full_name=normalize_whitespace(payload.full_name),
                email=normalized_email,
                password_hash=await hash_password_async(payload.password),
                role="admin",
                is_active=True,
                token_version=1,
                created_by=None,
                updated_by=None,
                created_at=now,
                updated_at=now,
            )
            db.add(admin_user)
            await db.flush()

            institute.created_by = admin_user.id
            institute.updated_by = admin_user.id
            admin_user.created_by = admin_user.id
            admin_user.updated_by = admin_user.id
            otp_row.updated_by = admin_user.id

            # Auto-create system 'Tuition Fee' head
            db.add(
                FeeHead(
                    institute_id=institute.id,
                    head_name="Tuition Fee",
                    default_amount=Decimal("1000.00"),
                    is_monthly=True,
                    is_system_default=True,
                    is_active=True,
                    created_by=admin_user.id,
                    updated_by=admin_user.id,
                    created_at=now,
                    updated_at=now,
                )
            )

            add_audit_log(
                db,
                actor=admin_user,
                institute_id=institute.id,
                entity_type="institute",
                entity_id=institute.id,
                action="INSTITUTE_SELF_REGISTERED",
                metadata={
                    "institute_name": institute.institute_name,
                    "plan_status": institute.plan_status,
                    "trial_ends_at": trial_ends_at.isoformat(),
                },
            )
    except IntegrityError as exc:
        raise AppException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
            error_code="EMAIL_ALREADY_EXISTS",
        ) from exc

    if background_tasks is not None:
        background_tasks.add_task(
            _send_super_admin_signup_alert_safe,
            institute_name=institute.institute_name,
            owner_email=admin_user.email,
            phone=institute.phone,
            trial_ends_at=trial_ends_at,
        )
    else:
        await _send_super_admin_signup_alert_safe(
            institute_name=institute.institute_name,
            owner_email=admin_user.email,
            phone=institute.phone,
            trial_ends_at=trial_ends_at,
        )
        
    token, expires_in = create_access_token(
        user_id=admin_user.id,
        email=admin_user.email,
        full_name=admin_user.full_name,
        role=admin_user.role,
        institute_id=institute.id,
        token_version=admin_user.token_version,
    )
    return RegisterInstituteVerifyResponse(
        access_token=token,
        token_type="bearer",
        expires_in=expires_in,
        institute=RegisterInstituteSummary.model_validate(institute),
        user=AuthUserSummary.model_validate(admin_user),
    )


async def _send_password_changed_alert_safe(
    *,
    to_email: str,
    full_name: str,
    changed_at: datetime,
) -> None:
    """Dispatch password-changed confirmation email without failing the reset flow."""
    try:
        await send_password_changed_alert(
            to_email=to_email,
            full_name=full_name,
            changed_at=changed_at,
        )
    except Exception as exc:
        logger.warning(
            "Password changed alert email failed (%s): %s",
            to_email,
            type(exc).__name__,
        )


async def _send_password_reset_otp_email_safe(
    *,
    to_email: str,
    otp_code: str,
    expires_in_seconds: int,
) -> None:
    """Dispatch password-reset OTP email without raising unhandled background exceptions."""
    try:
        await send_password_reset_otp_email(to_email, otp_code, expires_in_seconds)
    except Exception as exc:
        logger.warning(
            "Password reset OTP email failed (%s): %s",
            to_email,
            type(exc).__name__,
        )


async def send_password_reset_otp(
    db: AsyncSession,
    payload: ForgotPasswordSendOtpRequest,
    background_tasks: BackgroundTasks | None = None,
) -> ForgotPasswordSendOtpResponse:
    """Forgot-password Step 1: Enforce 60s cooldown, store OTP for active users, return uniform 200 (API-040)."""
    normalized_email = payload.email.strip().lower()
    now = now_ist()
    otp_code: str | None = None

    async with db.begin():
        latest_otp = (
            await db.execute(
                select(RegistrationOtp)
                .where(
                    RegistrationOtp.email == normalized_email,
                    RegistrationOtp.purpose == OTP_PURPOSE_PASSWORD_RESET,
                )
                .order_by(RegistrationOtp.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

        if latest_otp is not None and latest_otp.created_at is not None:
            elapsed = (now - latest_otp.created_at).total_seconds()
            if elapsed < OTP_COOLDOWN_SECONDS:
                raise AppException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Please wait before requesting another verification code.",
                    error_code="OTP_COOLDOWN_ACTIVE",
                )

        active_user_id = (
            await db.execute(
                select(User.id).where(
                    func.lower(User.email) == normalized_email,
                    User.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()

        if active_user_id is not None:
            otp_code = f"{secrets.randbelow(1_000_000):06d}"
            otp_row = RegistrationOtp(
                email=normalized_email,
                purpose=OTP_PURPOSE_PASSWORD_RESET,
                otp_hash=hash_otp(otp_code),
                attempt_count=0,
                expires_at=now + timedelta(seconds=OTP_EXPIRY_SECONDS),
                verified_at=None,
                created_by=active_user_id,
                updated_by=active_user_id,
                created_at=now,
                updated_at=now,
            )
            db.add(otp_row)

    if otp_code is not None:
        if background_tasks is not None:
            background_tasks.add_task(
                _send_password_reset_otp_email_safe,
                to_email=normalized_email,
                otp_code=otp_code,
                expires_in_seconds=OTP_EXPIRY_SECONDS,
            )
        else:
            await _send_password_reset_otp_email_safe(
                to_email=normalized_email,
                otp_code=otp_code,
                expires_in_seconds=OTP_EXPIRY_SECONDS,
            )

    return ForgotPasswordSendOtpResponse(
        message="If an active account exists for this email, a 6-digit verification code has been sent."
    )


async def reset_password_with_otp(
    db: AsyncSession,
    payload: ForgotPasswordResetRequest,
    background_tasks: BackgroundTasks | None = None,
) -> ForgotPasswordResetResponse:
    """Forgot-password Step 2: Verify OTP, update password_hash, bump token_version, log PASSWORD_RESET (API-041)."""
    normalized_email = payload.email.strip().lower()
    now = now_ist()

    async with db.begin():
        otp_row = (
            await db.execute(
                select(RegistrationOtp)
                .where(
                    RegistrationOtp.email == normalized_email,
                    RegistrationOtp.purpose == OTP_PURPOSE_PASSWORD_RESET,
                )
                .order_by(RegistrationOtp.created_at.desc())
                .limit(1)
                .with_for_update()
            )
        ).scalar_one_or_none()

        if otp_row is None:
            raise AppException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No pending verification code found for this email.",
                error_code="INVALID_OTP",
            )

        if otp_row.verified_at is not None:
            raise AppException(
                status_code=status.HTTP_410_GONE,
                detail="This verification code has already been used.",
                error_code="OTP_ALREADY_USED",
            )

        if otp_row.expires_at <= now:
            raise AppException(
                status_code=status.HTTP_410_GONE,
                detail="This verification code has expired. Please request a new code.",
                error_code="OTP_EXPIRED",
            )

        if otp_row.attempt_count >= OTP_MAX_ATTEMPTS:
            raise AppException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Maximum OTP verification attempts exceeded. Please request a new code.",
                error_code="OTP_MAX_ATTEMPTS_EXCEEDED",
            )

        if not verify_otp(payload.otp, otp_row.otp_hash):
            otp_row.attempt_count += 1
            otp_row.updated_at = now
            await db.commit()
            if otp_row.attempt_count >= OTP_MAX_ATTEMPTS:
                raise AppException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Maximum OTP verification attempts exceeded. Please request a new code.",
                    error_code="OTP_MAX_ATTEMPTS_EXCEEDED",
                )
            raise AppException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid verification code.",
                error_code="INVALID_OTP",
            )

        user = (
            await db.execute(
                select(User)
                .where(
                    func.lower(User.email) == normalized_email,
                    User.is_active.is_(True),
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if user is None:
            raise AppException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No pending verification code found for this email.",
                error_code="INVALID_OTP",
            )

        otp_row.verified_at = now
        otp_row.updated_at = now
        otp_row.updated_by = user.id

        user.password_hash = await hash_password_async(payload.new_password)
        user.token_version = (getattr(user, "token_version", 1) or 1) + 1
        user.updated_by = user.id
        user.updated_at = now

        if user.institute_id is not None:
            add_audit_log(
                db,
                actor=user,
                institute_id=user.institute_id,
                entity_type="user",
                entity_id=user.id,
                action="PASSWORD_RESET",
                metadata={"email": user.email},
            )

    if background_tasks is not None:
        background_tasks.add_task(
            _send_password_changed_alert_safe,
            to_email=user.email,
            full_name=user.full_name,
            changed_at=now,
        )
    else:
        await _send_password_changed_alert_safe(
            to_email=user.email,
            full_name=user.full_name,
            changed_at=now,
        )

    return ForgotPasswordResetResponse(
        message="Password has been reset successfully. Please sign in with your new password."
    )
