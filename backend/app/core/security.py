"""Password hashing and JWT authentication helpers."""

import asyncio
import base64
import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import bcrypt
import jwt

from app.core.config import get_settings


def _prepare_password_bytes(password: str) -> bytes:
    """Pre-hash password with SHA-256 + base64 (44 bytes) so bcrypt handles up to 128 chars safely."""
    digest = hashlib.sha256(password.encode("utf-8")).digest()
    return base64.b64encode(digest)


def hash_password(password: str) -> str:
    """Hash a plaintext password using bcrypt with configured >= 12 rounds."""
    settings = get_settings()
    rounds = max(12, settings.BCRYPT_ROUNDS)
    salt = bcrypt.gensalt(rounds=rounds)
    hashed = bcrypt.hashpw(_prepare_password_bytes(password), salt)
    return hashed.decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    if not password or not password_hash:
        return False
    try:
        return bcrypt.checkpw(_prepare_password_bytes(password), password_hash.encode("utf-8"))
    except ValueError:
        return False


async def hash_password_async(password: str) -> str:
    """Offload CPU-bound bcrypt password hashing to a worker thread."""
    return await asyncio.to_thread(hash_password, password)


async def verify_password_async(password: str, password_hash: str) -> bool:
    """Offload CPU-bound bcrypt password verification to a worker thread."""
    return await asyncio.to_thread(verify_password, password, password_hash)


def create_access_token(
    *,
    user_id: UUID,
    email: str,
    full_name: str,
    role: str,
    institute_id: UUID | None = None,
    token_version: int = 1,
) -> tuple[str, int]:
    """Create a signed HS256 JWT containing canonical claims per auth_spec."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    expires_delta = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    exp_dt = now + expires_delta
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "user_id": str(user_id),
        "email": email,
        "full_name": full_name,
        "role": role,
        "institute_id": str(institute_id) if institute_id is not None else None,
        "token_version": token_version,
        "iat": int(now.timestamp()),
        "exp": int(exp_dt.timestamp()),
    }
    token = jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    return token, int(expires_delta.total_seconds())


def decode_access_token(token: str) -> dict[str, Any]:
    """Verify and decode a JWT access token."""
    settings = get_settings()
    decoded = jwt.decode(
        token,
        settings.JWT_SECRET_KEY,
        algorithms=[settings.JWT_ALGORITHM],
        options={"require": ["sub", "user_id", "email", "full_name", "role", "iat", "exp"]},
    )
    if "institute_id" not in decoded:
        raise jwt.MissingRequiredClaimError("institute_id")
    return decoded


def hash_otp(otp: str) -> str:
    """Hash a 6-digit OTP using HMAC-SHA256 keyed with JWT_SECRET_KEY."""
    settings = get_settings()
    return hmac.new(
        settings.JWT_SECRET_KEY.encode("utf-8"),
        otp.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_otp(otp: str, otp_hash: str) -> bool:
    """Verify a 6-digit OTP against its stored HMAC-SHA256 digest in constant time."""
    if not otp or not otp_hash:
        return False
    expected = hash_otp(otp)
    return hmac.compare_digest(expected, otp_hash)
