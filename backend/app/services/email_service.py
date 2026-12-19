"""Email dispatch service with responsive multipart/alternative HTML + text emails (OQ-011, REQ-020)."""

import asyncio
import html
import logging
import smtplib
from datetime import datetime
from email.message import EmailMessage

from fastapi import status

from app.core.config import get_settings
from app.core.exceptions import AppException

logger = logging.getLogger("classpulse")


def _build_whatsapp_url(phone: str) -> str | None:
    """Normalize a phone string into a clickable wa.me link."""
    digits = "".join(ch for ch in phone if ch.isdigit())
    if not digits:
        return None
    if len(digits) == 10:
        digits = f"91{digits}"
    return f"https://wa.me/{digits}"


def _render_html_email(
    *,
    title: str,
    subtitle: str,
    body_html: str,
    footer_note: str = "This is an automated security notification from ClassPulse.",
) -> str:
    """Render a clean, mobile-responsive transactional HTML email."""
    safe_title = html.escape(title)
    safe_subtitle = html.escape(subtitle)
    safe_footer = html.escape(footer_note)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title}</title>
</head>
<body style="margin:0;padding:0;background-color:#f4f6f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#1e293b;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#f4f6f9;padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:560px;background-color:#ffffff;border-radius:12px;border:1px solid #e2e8f0;overflow:hidden;">
          <tr>
            <td style="background-color:#0f172a;padding:20px 24px;">
              <div style="font-size:18px;font-weight:700;color:#ffffff;letter-spacing:-0.01em;">ClassPulse</div>
              <div style="font-size:13px;color:#94a3b8;margin-top:4px;">{safe_subtitle}</div>
            </td>
          </tr>
          <tr>
            <td style="padding:24px;">
              <h1 style="margin:0 0 12px 0;font-size:20px;line-height:1.3;color:#0f172a;">{safe_title}</h1>
              {body_html}
            </td>
          </tr>
          <tr>
            <td style="padding:16px 24px;background-color:#f8fafc;border-top:1px solid #e2e8f0;font-size:12px;line-height:1.5;color:#64748b;">
              {safe_footer}
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def _send_smtp_sync(
    to_email: str,
    subject: str,
    text_body: str,
    html_body: str | None = None,
) -> None:
    """Send a multipart/alternative email synchronously via SMTP_SSL (465) or STARTTLS (587)."""
    settings = get_settings()
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.SMTP_FROM_EMAIL or settings.SMTP_USER or "noreply@classpulse.local"
    msg["To"] = to_email
    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")

    smtp_host = settings.SMTP_HOST
    if not smtp_host:
        raise ValueError("SMTP_HOST is not configured")

    if settings.SMTP_PORT == 465:
        with smtplib.SMTP_SSL(smtp_host, settings.SMTP_PORT, timeout=10) as server:
            if settings.SMTP_USER and settings.SMTP_PASSWORD:
                server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.send_message(msg)
    else:
        with smtplib.SMTP(smtp_host, settings.SMTP_PORT, timeout=10) as server:
            if settings.SMTP_USE_TLS:
                server.starttls()
            if settings.SMTP_USER and settings.SMTP_PASSWORD:
                server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.send_message(msg)


async def _dispatch_email(
    to_email: str,
    subject: str,
    text_body: str,
    event_name: str,
    html_body: str | None = None,
) -> None:
    """Dispatch email via SMTP if configured; otherwise emit structured log without secrets."""
    settings = get_settings()
    if settings.SMTP_HOST:
        try:
            await asyncio.to_thread(_send_smtp_sync, to_email, subject, text_body, html_body)
            logger.info("Email dispatched: event=%s recipient=%s", event_name, to_email)
        except (smtplib.SMTPException, OSError) as exc:
            logger.warning(
                "SMTP dispatch failed: event=%s error=%s", event_name, type(exc).__name__
            )
            if settings.ENVIRONMENT.lower() == "production":
                raise AppException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Unable to send verification email. Please try again.",
                    error_code="EMAIL_DELIVERY_FAILED",
                ) from exc
        except Exception as exc:
            logger.warning(
                "SMTP dispatch failed: event=%s error=%s", event_name, type(exc).__name__
            )
            if settings.ENVIRONMENT.lower() == "production":
                raise AppException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Unable to send verification email. Please try again.",
                    error_code="EMAIL_DELIVERY_FAILED",
                ) from exc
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
    """Send 6-digit Flow B registration OTP email (multipart/alternative)."""
    minutes = max(1, expires_in_seconds // 60)
    subject = "ClassPulse — Verify Your Email to Start Your 14-Day Free Trial"
    text_body = (
        f"Your ClassPulse verification code is: {otp_code}\n\n"
        f"This code expires in {minutes} minutes. If you did not request this, please ignore this email."
    )
    safe_otp = html.escape(otp_code)
    body_html = (
        f'<p style="margin:0 0 16px 0;font-size:14px;line-height:1.6;color:#334155;">'
        f"Use the 6-digit verification code below to verify your email and activate your 14-day free trial:</p>"
        f'<div style="margin:0 0 16px 0;padding:16px;background-color:#f1f5f9;border-radius:8px;text-align:center;'
        f'font-size:28px;font-weight:700;letter-spacing:6px;color:#0f172a;">{safe_otp}</div>'
        f'<p style="margin:0;font-size:13px;line-height:1.6;color:#475569;">'
        f"This code expires in <strong>{minutes} minutes</strong>. If you did not request this, please ignore this email.</p>"
    )
    html_body = _render_html_email(
        title="Verify Your Email Address",
        subtitle="14-Day Free Trial Registration",
        body_html=body_html,
    )
    await _dispatch_email(
        to_email,
        subject,
        text_body,
        event_name="FLOW_B_REGISTRATION_OTP",
        html_body=html_body,
    )


async def send_password_reset_otp_email(
    to_email: str, otp_code: str, expires_in_seconds: int = 600
) -> None:
    """Send 6-digit password reset OTP email (multipart/alternative)."""
    minutes = max(1, expires_in_seconds // 60)
    subject = "ClassPulse — Password Reset Verification Code"
    text_body = (
        f"Your ClassPulse password reset code is: {otp_code}\n\n"
        f"This code expires in {minutes} minutes. If you did not request a password reset, "
        f"you can safely ignore this email."
    )
    safe_otp = html.escape(otp_code)
    body_html = (
        f'<p style="margin:0 0 16px 0;font-size:14px;line-height:1.6;color:#334155;">'
        f"We received a request to reset your ClassPulse password. Enter this 6-digit verification code to proceed:</p>"
        f'<div style="margin:0 0 16px 0;padding:16px;background-color:#f1f5f9;border-radius:8px;text-align:center;'
        f'font-size:28px;font-weight:700;letter-spacing:6px;color:#0f172a;">{safe_otp}</div>'
        f'<p style="margin:0;font-size:13px;line-height:1.6;color:#475569;">'
        f"This code expires in <strong>{minutes} minutes</strong>. If you did not request a password reset, "
        f"no changes have been made to your account.</p>"
    )
    html_body = _render_html_email(
        title="Reset Your Password",
        subtitle="Account Security Verification",
        body_html=body_html,
    )
    await _dispatch_email(
        to_email,
        subject,
        text_body,
        event_name="PASSWORD_RESET_OTP",
        html_body=html_body,
    )


async def send_password_changed_alert(
    to_email: str, full_name: str, changed_at: datetime
) -> None:
    """Send security confirmation email after a successful password reset."""
    subject = "ClassPulse — Your Password Was Changed"
    timestamp_str = changed_at.strftime("%d %b %Y, %I:%M %p IST")
    text_body = (
        f"Hello {full_name},\n\n"
        f"Your ClassPulse account password was successfully changed on {timestamp_str}.\n"
        f"All active sessions have been signed out for your security.\n\n"
        f"If you did not perform this change, please contact your institute administrator immediately."
    )
    safe_name = html.escape(full_name)
    safe_ts = html.escape(timestamp_str)
    body_html = (
        f'<p style="margin:0 0 12px 0;font-size:14px;line-height:1.6;color:#334155;">Hello {safe_name},</p>'
        f'<p style="margin:0 0 12px 0;font-size:14px;line-height:1.6;color:#334155;">'
        f"Your ClassPulse account password was successfully changed on <strong>{safe_ts}</strong>.</p>"
        f'<p style="margin:0 0 12px 0;font-size:14px;line-height:1.6;color:#334155;">'
        f"For your security, all previously active sessions have been signed out.</p>"
        f'<p style="margin:0;font-size:13px;line-height:1.6;color:#b91c1c;">'
        f"If you did not authorize this change, please contact your institute administrator immediately.</p>"
    )
    html_body = _render_html_email(
        title="Password Changed Successfully",
        subtitle="Account Security Alert",
        body_html=body_html,
    )
    await _dispatch_email(
        to_email,
        subject,
        text_body,
        event_name="PASSWORD_CHANGED_ALERT",
        html_body=html_body,
    )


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

    wa_url = _build_whatsapp_url(phone)
    trial_str = trial_ends_at.isoformat()
    subject = f"ClassPulse New Trial Signup: {institute_name}"
    text_lines = [
        "A new tuition institute has registered via self-service (14-day Free Trial):",
        "",
        f"Institute Name: {institute_name}",
        f"Owner Email: {owner_email}",
        f"Phone: {phone}",
        f"Trial Ends At: {trial_str}",
    ]
    if wa_url:
        text_lines.append(f"WhatsApp: {wa_url}")
    text_body = "\n".join(text_lines) + "\n"

    safe_inst = html.escape(institute_name)
    safe_email = html.escape(owner_email)
    safe_phone = html.escape(phone)
    safe_trial = html.escape(trial_str)
    wa_button_html = ""
    if wa_url:
        safe_wa_url = html.escape(wa_url, quote=True)
        wa_button_html = (
            f'<div style="margin-top:16px;">'
            f'<a href="{safe_wa_url}" target="_blank" rel="noopener noreferrer" '
            f'style="display:inline-block;padding:10px 18px;background-color:#16a34a;color:#ffffff;'
            f'text-decoration:none;border-radius:8px;font-size:14px;font-weight:600;">'
            f"Chat on WhatsApp</a></div>"
        )

    body_html = (
        f'<p style="margin:0 0 14px 0;font-size:14px;line-height:1.6;color:#334155;">'
        f"A new tuition institute has registered via self-service (<strong>14-day Free Trial</strong>):</p>"
        f'<table role="presentation" width="100%" cellspacing="0" cellpadding="6" '
        f'style="border-collapse:collapse;background-color:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;font-size:13px;">'
        f'<tr><td style="color:#64748b;width:130px;">Institute Name</td><td style="font-weight:600;color:#0f172a;">{safe_inst}</td></tr>'
        f'<tr><td style="color:#64748b;">Owner Email</td><td style="color:#0f172a;">{safe_email}</td></tr>'
        f'<tr><td style="color:#64748b;">Phone</td><td style="color:#0f172a;">{safe_phone}</td></tr>'
        f'<tr><td style="color:#64748b;">Trial Ends At</td><td style="color:#0f172a;">{safe_trial}</td></tr>'
        f"</table>"
        f"{wa_button_html}"
    )
    html_body = _render_html_email(
        title="New Trial Institute Signup",
        subtitle="Platform Super Admin Alert",
        body_html=body_html,
    )

    await _dispatch_email(
        settings.SUPER_ADMIN_EMAIL.strip().lower(),
        subject,
        text_body,
        event_name="NEW_TRIAL_SIGNUP_ALERT",
        html_body=html_body,
    )
