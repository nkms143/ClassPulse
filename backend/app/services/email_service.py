"""Email dispatch service with non-production structured event logging fallback (OQ-011)."""

import asyncio
import logging
import smtplib
from datetime import datetime
from email.message import EmailMessage

from app.core.config import get_settings

logger = logging.getLogger("classpulse")


def _send_smtp_sync(to_email: str, subject: str, body: str) -> None:
    """Send an email synchronously via configured SMTP server."""
    settings = get_settings()
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.SMTP_FROM_EMAIL or settings.SMTP_USER or "noreply@classpulse.local"
    msg["To"] = to_email
    msg.set_content(body)

    with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=10) as server:
        if settings.SMTP_USE_TLS:
            server.starttls()
        if settings.SMTP_USER and settings.SMTP_PASSWORD:
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
        server.send_message(msg)


async def _dispatch_email(to_email: str, subject: str, body: str, event_name: str) -> None:
    """Dispatch email via SMTP if configured; otherwise emit structured log without secrets."""
    settings = get_settings()
    if settings.SMTP_HOST:
        try:
            await asyncio.to_thread(_send_smtp_sync, to_email, subject, body)
            logger.info("Email dispatched: event=%s recipient=%s", event_name, to_email)
        except Exception as exc:
            logger.warning(
                "SMTP dispatch failed: event=%s error=%s", event_name, type(exc).__name__
            )
            if settings.ENVIRONMENT.lower() == "production":
                raise
    else:
        # Never log plaintext OTP codes, passwords, or secrets (OQ-011, auth_spec)
        logger.info(
            "Structured email event (SMTP_HOST unconfigured): event=%s recipient=%s",
            event_name,
            to_email,
        )


async def send_registration_otp_email(
    to_email: str, otp_code: str, expires_in_seconds: int = 600
) -> None:
    """Send 6-digit Flow B registration OTP email."""
    minutes = max(1, expires_in_seconds // 60)
    subject = "ClassPulse — Verify Your Email to Start Your 14-Day Free Trial"
    body = (
        f"Your ClassPulse verification code is: {otp_code}\n\n"
        f"This code expires in {minutes} minutes. If you did not request this, please ignore this email."
    )
    await _dispatch_email(to_email, subject, body, event_name="FLOW_B_REGISTRATION_OTP")


async def send_super_admin_signup_alert(
    institute_name: str,
    owner_email: str,
    phone: str,
    trial_ends_at: datetime,
) -> None:
    """Notify SUPER_ADMIN_EMAIL when a new institute self-registers via Flow B (REQ-020)."""
    settings = get_settings()
    if not settings.SUPER_ADMIN_EMAIL:
        logger.info(
            "Structured event: event=NEW_TRIAL_SIGNUP_ALERT institute=%s (SUPER_ADMIN_EMAIL unset)",
            institute_name,
        )
        return

    subject = f"ClassPulse New Trial Signup: {institute_name}"
    body = (
        f"A new tuition institute has registered via self-service (14-day Free Trial):\n\n"
        f"Institute Name: {institute_name}\n"
        f"Owner Email: {owner_email}\n"
        f"Phone: {phone}\n"
        f"Trial Ends At: {trial_ends_at.isoformat()}\n"
    )
    await _dispatch_email(
        settings.SUPER_ADMIN_EMAIL.strip().lower(),
        subject,
        body,
        event_name="NEW_TRIAL_SIGNUP_ALERT",
    )
