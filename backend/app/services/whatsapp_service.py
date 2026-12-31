"""MSG91 WhatsApp template sanitiser, Option B fee_receipt renderer, and injectable client."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol
from uuid import UUID

import httpx

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

MSG91_BULK_ENDPOINT = "https://control.msg91.com/api/v5/whatsapp/whatsapp-outbound-message/bulk/"
MAX_TEMPLATE_VAR_LEN = 1024
MAX_RENDERED_BODY_LEN = 1024
MAX_COVERED_ITEMS = 5
MAX_RECEIPT_NOS = 3

ABSENT_INFORM_TEMPLATE_TEXT = (
    "Dear {{1}}, your child {{2}} ({{3}}) was marked absent on {{4}}. "
    "If you have already informed the office, please ignore this message.\n"
    "{{5}}\n"
    "- Via ClassPulse"
)

MARKS_SECURED_TEMPLATE_TEXT = (
    "Dear {{1}}, the result of {{2}} held on {{3}} is now available. "
    "Result for {{4}}: {{5}}.\n"
    "{{6}}\n"
    "- Via ClassPulse"
)

FEE_RECEIPT_TEMPLATE_TEXT = (
    "Dear {{1}}, we have received a fee payment of Rs. {{2}} for {{3}} on {{4}}. "
    "Covered: {{5}}. Receipt No: {{6}}. Thank you for your payment.\n"
    "{{7}}\n"
    "- Via ClassPulse"
)

_CONTROL_WS_RE = re.compile(r"[\r\n\t]+")
_STRIP_CTRL_BIDI_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u200e-\u200f\u202a-\u202e\u2066-\u2069]+")
_MULTI_SPACE_RE = re.compile(r"\s{2,}")
_PHONE_SCRUB_RE = re.compile(r"(?:\+?91[\s\-]?)?[6-9]\d{9}|\b\d{10,15}\b")


def sanitize_template_var(value: str | None, max_len: int = MAX_TEMPLATE_VAR_LEN) -> str:
    """Replace CR/LF/TAB with space, strip C0/C1 & bidi marks (keeping ZWNJ/ZWJ), collapse spaces, and cap (EDGE-060)."""
    if value is None:
        return ""
    cleaned = _CONTROL_WS_RE.sub(" ", value)
    cleaned = _STRIP_CTRL_BIDI_RE.sub("", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip()
    return cleaned


def scrub_phone_numbers(text: str | None) -> str | None:
    """Strip phone-like digit sequences before storing or returning provider error messages."""
    if text is None:
        return None
    scrubbed = _PHONE_SCRUB_RE.sub("[redacted]", text)
    return scrubbed[:500]


def format_date_dd_mm_yyyy(d: date) -> str:
    """Format a date strictly as DD-MM-YYYY for WhatsApp templates (EDGE-060)."""
    return d.strftime("%d-%m-%Y")


def format_plain_amount(amount: Decimal) -> str:
    """Format Decimal amount with commas and 2 decimals — NO 'INR' or 'Rs.' prefix."""
    quant = amount.quantize(Decimal("0.01"))
    return f"{quant:,.2f}"


def is_whatsapp_automation_allowed(institute_id: UUID, settings: Settings | None = None) -> bool:
    """Return True only when global flag is enabled AND institute_id is in pilot allowlist."""
    cfg = settings or get_settings()
    if not cfg.WHATSAPP_AUTOMATION_ENABLED:
        return False
    allowlist = cfg.whatsapp_pilot_institute_ids_set
    if not allowlist:
        return False
    return str(institute_id).lower() in allowlist


def normalize_recipient_e164_digits(parent_whatsapp: str) -> str:
    """Normalize a 10-digit Indian phone number to '91XXXXXXXXXX' for MSG91 payload (never log)."""
    digits = re.sub(r"\D", "", parent_whatsapp)
    if len(digits) == 10:
        return f"91{digits}"
    return digits


def format_covered_items(items: list[str], max_items: int = MAX_COVERED_ITEMS) -> str:
    """Format up to 5 covered fee items, appending '+N more' if truncated (EDGE-060)."""
    sanitized = [sanitize_template_var(x, 120) for x in items if sanitize_template_var(x, 120)]
    if not sanitized:
        return "-"
    if len(sanitized) <= max_items:
        return sanitize_template_var(", ".join(sanitized))
    extra = len(sanitized) - max_items
    head = ", ".join(sanitized[:max_items])
    return sanitize_template_var(f"{head} (+{extra} more)")


def format_receipt_nos(receipt_nos: list[str], max_items: int = MAX_RECEIPT_NOS) -> str:
    """Format up to 3 receipt numbers, appending '+N more' if truncated (Option B)."""
    sanitized = [sanitize_template_var(x, 40) for x in receipt_nos if sanitize_template_var(x, 40)]
    if not sanitized:
        return "-"
    if len(sanitized) <= max_items:
        return sanitize_template_var(", ".join(sanitized))
    extra = len(sanitized) - max_items
    head = ", ".join(sanitized[:max_items])
    return sanitize_template_var(f"{head} (+{extra} more)")


def substitute_absent_inform_template(variables: dict[str, str]) -> str:
    """Substitute body_1..body_5 into the exact approved absent_inform template text."""
    rendered = ABSENT_INFORM_TEMPLATE_TEXT
    for idx in range(1, 6):
        rendered = rendered.replace(f"{{{{{idx}}}}}", variables[f"body_{idx}"])
    return rendered


def render_absent_inform_variables(
    *,
    parent_name: str,
    student_name: str,
    batch_name: str,
    attendance_date: date,
    institute_name: str,
) -> dict[str, str]:
    """Render approved 5-variable text-only absent_inform template (EDGE-060).

    Template:
      Dear {{1}}, your child {{2}} ({{3}}) was marked absent on {{4}}.
      If you have already informed the office, please ignore this message.
      {{5}}
      - Via ClassPulse
    """
    variables = {
        "body_1": sanitize_template_var(parent_name),
        "body_2": sanitize_template_var(student_name),
        "body_3": sanitize_template_var(batch_name),
        "body_4": sanitize_template_var(format_date_dd_mm_yyyy(attendance_date)),
        "body_5": sanitize_template_var(institute_name),
    }

    rendered = substitute_absent_inform_template(variables)
    if len(rendered) > MAX_RENDERED_BODY_LEN:
        for key in ("body_3", "body_2", "body_1", "body_5"):
            rendered = substitute_absent_inform_template(variables)
            if len(rendered) <= MAX_RENDERED_BODY_LEN:
                break
            overflow = len(rendered) - MAX_RENDERED_BODY_LEN
            target_len = max(1, len(variables[key]) - overflow)
            if target_len <= 3:
                variables[key] = variables[key][:target_len]
            else:
                variables[key] = variables[key][: target_len - 3].rstrip(" ,") + "..."
        rendered = substitute_absent_inform_template(variables)
        if len(rendered) > MAX_RENDERED_BODY_LEN:
            extra = len(rendered) - MAX_RENDERED_BODY_LEN
            variables["body_3"] = variables["body_3"][: max(0, len(variables["body_3"]) - extra)]

    return variables


def format_mark_value(value: Decimal | int | float) -> str:
    """Format a mark without trailing zeros (e.g. 45.00 -> '45', 45.50 -> '45.5')."""
    d = value if isinstance(value, Decimal) else Decimal(str(value))
    normalized = d.normalize()
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def format_source_result_text(
    *,
    is_absent: bool,
    marks_obtained: Decimal | None,
    max_marks: Decimal,
) -> str:
    """Return canonical source_result_text: '<marks>/<max_marks>' or 'Absent' (max 40 chars)."""
    if is_absent or marks_obtained is None:
        return "Absent"
    return f"{format_mark_value(marks_obtained)}/{format_mark_value(max_marks)}"[:40]


def format_marks_body_result(source_result_text: str) -> str:
    """Build body_5 text from canonical source_result_text."""
    if source_result_text == "Absent":
        return "was absent"
    return f"secured {source_result_text} marks"


def substitute_marks_secured_template(variables: dict[str, str]) -> str:
    """Substitute body_1..body_6 into the exact approved marks_secured template text."""
    rendered = MARKS_SECURED_TEMPLATE_TEXT
    for idx in range(1, 7):
        rendered = rendered.replace(f"{{{{{idx}}}}}", variables[f"body_{idx}"])
    return rendered


def render_marks_secured_variables(
    *,
    parent_name: str,
    exam_name: str,
    exam_date: date,
    student_name: str,
    source_result_text: str,
    institute_name: str,
) -> dict[str, str]:
    """Render approved 6-variable text-only marks_secured template (EDGE-060).

    Template:
      Dear {{1}}, the result of {{2}} held on {{3}} is now available.
      Result for {{4}}: {{5}}.
      {{6}}
      - Via ClassPulse
    """
    variables = {
        "body_1": sanitize_template_var(parent_name),
        "body_2": sanitize_template_var(exam_name),
        "body_3": sanitize_template_var(format_date_dd_mm_yyyy(exam_date)),
        "body_4": sanitize_template_var(student_name),
        "body_5": sanitize_template_var(format_marks_body_result(source_result_text)),
        "body_6": sanitize_template_var(institute_name),
    }

    rendered = substitute_marks_secured_template(variables)
    if len(rendered) > MAX_RENDERED_BODY_LEN:
        for key in ("body_2", "body_4", "body_1", "body_6"):
            rendered = substitute_marks_secured_template(variables)
            if len(rendered) <= MAX_RENDERED_BODY_LEN:
                break
            overflow = len(rendered) - MAX_RENDERED_BODY_LEN
            target_len = max(1, len(variables[key]) - overflow)
            if target_len <= 3:
                variables[key] = variables[key][:target_len]
            else:
                variables[key] = variables[key][: target_len - 3].rstrip(" ,") + "..."
        rendered = substitute_marks_secured_template(variables)
        if len(rendered) > MAX_RENDERED_BODY_LEN:
            extra = len(rendered) - MAX_RENDERED_BODY_LEN
            variables["body_2"] = variables["body_2"][: max(0, len(variables["body_2"]) - extra)]

    return variables


def substitute_fee_receipt_template(variables: dict[str, str]) -> str:
    """Substitute body_1..body_7 into the exact approved fee_receipt template text."""
    rendered = FEE_RECEIPT_TEMPLATE_TEXT
    for idx in range(1, 8):
        rendered = rendered.replace(f"{{{{{idx}}}}}", variables[f"body_{idx}"])
    return rendered


def render_fee_receipt_variables(
    *,
    parent_name: str,
    total_paid: Decimal,
    student_name: str,
    payment_date: date,
    covered_items: list[str],
    receipt_nos: list[str],
    institute_name: str,
) -> dict[str, str]:
    """Render approved 7-variable text-only fee_receipt template (NO discount, NO PDF/link, NO payment_mode).

    Template:
      Dear {{1}}, we have received a fee payment of Rs. {{2}} for {{3}} on {{4}}.
      Covered: {{5}}. Receipt No: {{6}}. Thank you for your payment.
      {{7}}
      - Via ClassPulse
    """
    variables = {
        "body_1": sanitize_template_var(parent_name),
        "body_2": sanitize_template_var(format_plain_amount(total_paid)),
        "body_3": sanitize_template_var(student_name),
        "body_4": sanitize_template_var(format_date_dd_mm_yyyy(payment_date)),
        "body_5": format_covered_items(covered_items),
        "body_6": format_receipt_nos(receipt_nos),
        "body_7": sanitize_template_var(institute_name),
    }

    # Cap the whole rendered body at 1,024 chars by shortening Covered (body_5)
    rendered = substitute_fee_receipt_template(variables)
    if len(rendered) > MAX_RENDERED_BODY_LEN:
        overflow = len(rendered) - MAX_RENDERED_BODY_LEN
        target_len = max(1, len(variables["body_5"]) - overflow)
        if target_len <= 3:
            variables["body_5"] = variables["body_5"][:target_len]
        else:
            variables["body_5"] = variables["body_5"][: target_len - 3].rstrip(" ,") + "..."
        rendered = substitute_fee_receipt_template(variables)
        if len(rendered) > MAX_RENDERED_BODY_LEN:
            # Final hard trim on body_5 if punctuation shifted length
            extra = len(rendered) - MAX_RENDERED_BODY_LEN
            variables["body_5"] = variables["body_5"][: max(0, len(variables["body_5"]) - extra)]

    return variables


@dataclass(frozen=True)
class Msg91SendResult:
    """Normalized result from an outbound MSG91 template send call."""

    accepted: bool
    provider_message_id: str | None = None
    error_code: str | None = None
    error_message: str | None = None


class Msg91ClientProtocol(Protocol):
    """Injectable protocol for MSG91 WhatsApp template sending."""

    async def send_template(
        self,
        *,
        to_number_digits: str,
        template_name: str,
        language_code: str,
        variables: dict[str, str],
    ) -> Msg91SendResult: ...


class HttpxMsg91Client:
    """Real MSG91 /bulk/ HTTP client (1 recipient per call; wired for Phase 3)."""

    def __init__(
        self,
        *,
        auth_key: str,
        integrated_number: str,
        timeout_seconds: float = 8.0,
    ) -> None:
        self._auth_key = auth_key
        self._integrated_number = integrated_number
        self._timeout = timeout_seconds

    async def send_template(
        self,
        *,
        to_number_digits: str,
        template_name: str,
        language_code: str,
        variables: dict[str, str],
    ) -> Msg91SendResult:
        components = {
            key: {"type": "text", "value": sanitize_template_var(val)}
            for key, val in variables.items()
        }
        payload = {
            "integrated_number": self._integrated_number,
            "content_type": "template",
            "payload": {
                "type": "template",
                "messaging_product": "whatsapp",
                "template": {
                    "name": template_name,
                    "language": {
                        "code": language_code,
                        "policy": "deterministic",
                    },
                    "to_and_components": [
                        {
                            "to": [to_number_digits],
                            "components": components,
                        }
                    ],
                },
            },
        }
        headers = {
            "authkey": self._auth_key,
            "content-type": "application/json",
            "accept": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(MSG91_BULK_ENDPOINT, json=payload, headers=headers)
        except httpx.TimeoutException:
            logger.warning("MSG91 outbound request timed out for template=%s", template_name)
            return Msg91SendResult(
                accepted=False,
                error_code="PROVIDER_TIMEOUT",
                error_message="Provider request timed out.",
            )
        except httpx.HTTPError:
            logger.warning("MSG91 outbound HTTP error for template=%s", template_name)
            return Msg91SendResult(
                accepted=False,
                error_code="PROVIDER_UNAVAILABLE",
                error_message="Provider request failed.",
            )

        if not response.content or not response.content.strip():
            logger.warning("MSG91 outbound returned empty body template=%s status=%s", template_name, response.status_code)
            return Msg91SendResult(
                accepted=False,
                error_code="PROVIDER_EMPTY_RESPONSE",
                error_message="Provider returned an empty response.",
            )

        try:
            body = response.json()
        except ValueError:
            logger.warning("MSG91 outbound returned non-JSON body template=%s status=%s", template_name, response.status_code)
            return Msg91SendResult(
                accepted=False,
                error_code="PROVIDER_INVALID_RESPONSE",
                error_message="Provider returned a non-JSON response.",
            )

        if not isinstance(body, dict):
            return Msg91SendResult(
                accepted=False,
                error_code="PROVIDER_INVALID_RESPONSE",
                error_message="Provider returned an unexpected JSON shape.",
            )

        # Strict acceptance: HTTP 2xx AND hasError is False AND status == "success"
        if (
            200 <= response.status_code < 300
            and body.get("hasError") is False
            and body.get("status") == "success"
        ):
            req_id = body.get("request_id") or body.get("requestId")
            msg_id = str(req_id).strip() if req_id else None
            return Msg91SendResult(
                accepted=True,
                provider_message_id=msg_id,
            )

        raw_err = body.get("errors") or body.get("message") or f"HTTP_{response.status_code}"
        err_code = f"PROVIDER_HTTP_{response.status_code}" if response.status_code >= 400 else "PROVIDER_REJECTED"
        err_msg = scrub_phone_numbers(str(raw_err))
        logger.warning(
            "MSG91 outbound rejected template=%s status=%s code=%s",
            template_name,
            response.status_code,
            err_code,
        )
        return Msg91SendResult(
            accepted=False,
            error_code=err_code,
            error_message=err_msg,
        )


_msg91_client_override: Msg91ClientProtocol | None = None


def set_msg91_client_override(client: Msg91ClientProtocol | None) -> None:
    """Override the MSG91 client (used by automated tests)."""
    global _msg91_client_override
    _msg91_client_override = client


def get_msg91_client() -> Msg91ClientProtocol | None:
    """Return injected override client if present, else construct real client if configured."""
    if _msg91_client_override is not None:
        return _msg91_client_override
    cfg = get_settings()
    if not cfg.MSG91_AUTH_KEY or not cfg.MSG91_INTEGRATED_NUMBER:
        return None
    return HttpxMsg91Client(
        auth_key=cfg.MSG91_AUTH_KEY,
        integrated_number=cfg.MSG91_INTEGRATED_NUMBER,
    )
