"""Authentication & Flow B self-service registration routes (API-001, API-002, API-033, API-034)."""

from fastapi import APIRouter, BackgroundTasks, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_roles
from app.core.exceptions import AppException
from app.core.rate_limit import login_rate_limiter
from app.models.user import User
from app.schemas.auth import (
    AuthMeResponse,
    ForgotPasswordResetRequest,
    ForgotPasswordResetResponse,
    ForgotPasswordSendOtpRequest,
    ForgotPasswordSendOtpResponse,
    LoginRequest,
    LoginResponse,
    RegisterInstituteSendOtpRequest,
    RegisterInstituteSendOtpResponse,
    RegisterInstituteVerifyRequest,
    RegisterInstituteVerifyResponse,
)
from app.services.auth_service import (
    authenticate_user,
    get_auth_me,
    reset_password_with_otp,
    send_password_reset_otp,
    send_registration_otp,
    verify_and_register_institute,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/login", response_model=LoginResponse, status_code=status.HTTP_200_OK)
async def login(
    request: Request,
    payload: LoginRequest,
    db: AsyncSession = Depends(get_db),
) -> LoginResponse:
    """Authenticate user via email/password and return signed JWT access token (REQ-001, REQ-021, API-001)."""
    client_ip = request.client.host if request.client else "unknown"
    limited, retry_after = login_rate_limiter.is_rate_limited(client_ip, payload.email)
    if limited:
        raise AppException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please try again later.",
            error_code="RATE_LIMIT_EXCEEDED",
            headers={"Retry-After": str(retry_after)},
        )

    try:
        response = await authenticate_user(db, payload)
    except AppException as exc:
        if exc.status_code == status.HTTP_401_UNAUTHORIZED:
            login_rate_limiter.record_failure(client_ip, payload.email)
        raise

    login_rate_limiter.reset_email(payload.email)
    return response


@router.get("/me", response_model=AuthMeResponse, status_code=status.HTTP_200_OK)
async def get_me(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("super_admin", "admin", "operator", "viewer", "teacher")),
) -> AuthMeResponse:
    """Return currently authenticated user profile and institute lifecycle status (REQ-001, REQ-017, REQ-021, API-002)."""
    return await get_auth_me(db, current_user)


@router.post(
    "/register-institute/send-otp",
    response_model=RegisterInstituteSendOtpResponse,
    status_code=status.HTTP_200_OK,
)
async def post_register_institute_send_otp(
    payload: RegisterInstituteSendOtpRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> RegisterInstituteSendOtpResponse:
    """Flow B Step 1: Send 6-digit verification OTP to prospective institute owner (REQ-020, API-033)."""
    return await send_registration_otp(db, payload, background_tasks=background_tasks)


@router.post(
    "/register-institute/verify",
    response_model=RegisterInstituteVerifyResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_register_institute_verify(
    payload: RegisterInstituteVerifyRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> RegisterInstituteVerifyResponse:
    """Flow B Step 2: Verify OTP and atomically create 14-day Trial institute + admin (REQ-020, API-034)."""
    return await verify_and_register_institute(db, payload, background_tasks=background_tasks)


@router.post(
    "/forgot-password/send-otp",
    response_model=ForgotPasswordSendOtpResponse,
    status_code=status.HTTP_200_OK,
)
async def post_forgot_password_send_otp(
    payload: ForgotPasswordSendOtpRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> ForgotPasswordSendOtpResponse:
    """Forgot-password Step 1: Send 6-digit OTP to active user email with uniform 200 anti-enumeration (REQ-001, REQ-020, API-040)."""
    return await send_password_reset_otp(db, payload, background_tasks=background_tasks)


@router.post(
    "/forgot-password/reset",
    response_model=ForgotPasswordResetResponse,
    status_code=status.HTTP_200_OK,
)
async def post_forgot_password_reset(
    payload: ForgotPasswordResetRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> ForgotPasswordResetResponse:
    """Forgot-password Step 2: Verify OTP, reset password, revoke active JWTs, and log PASSWORD_RESET (REQ-001, REQ-015, REQ-020, API-041)."""
    return await reset_password_with_otp(db, payload, background_tasks=background_tasks)
