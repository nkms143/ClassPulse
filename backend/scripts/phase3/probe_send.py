"""Phase 3 live MSG91 bulk-endpoint probe script (Stage A2 & A3).

Sends the 3 approved templates ONLY to PHASE3_TEST_PHONE, plus 2 failure-shape probes
(non-existent template name & malformed number = PHASE3_TEST_PHONE + extra digit).
Saves raw HTTP responses locally under backend/phase3_capture/ (gitignored).
NEVER prints MSG91_AUTH_KEY or raw phone numbers.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_DIR))

from app.services.whatsapp_service import (
    MSG91_BULK_ENDPOINT,
    render_absent_inform_variables,
    render_fee_receipt_variables,
    render_marks_secured_variables,
    sanitize_template_var,
)

CAPTURE_DIR = BACKEND_DIR / "phase3_capture"
SEED_INFO_PATH = CAPTURE_DIR / "seed_info.json"


def _mask_digits(val: str) -> str:
    digits = re.sub(r"\D", "", val)
    return f"******{digits[-4:]}" if len(digits) >= 4 else "****"


def _mask_obj(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: ("[REDACTED]" if "auth" in k.lower() or "token" in k.lower() else _mask_obj(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_mask_obj(x) for x in obj]
    if isinstance(obj, str):
        return re.sub(r"\b\d{10,15}\b", lambda m: _mask_digits(m.group(0)), obj)
    return obj


def _build_payload(integrated_number: str, template_name: str, lang: str, to_digits: str, variables: dict[str, str]) -> dict[str, Any]:
    components = {
        key: {"type": "text", "value": sanitize_template_var(val)}
        for key, val in variables.items()
    }
    return {
        "integrated_number": integrated_number,
        "content_type": "template",
        "payload": {
            "type": "template",
            "messaging_product": "whatsapp",
            "template": {
                "name": template_name,
                "language": {"code": lang, "policy": "deterministic"},
                "to_and_components": [{"to": [to_digits], "components": components}],
            },
        },
    }


async def _probe(
    *,
    label: str,
    out_file: Path,
    auth_key: str,
    integrated_number: str,
    template_name: str,
    lang: str,
    to_digits: str,
    variables: dict[str, str],
) -> None:
    payload = _build_payload(integrated_number, template_name, lang, to_digits, variables)
    headers = {
        "authkey": auth_key,
        "content-type": "application/json",
        "accept": "application/json",
    }
    async with httpx.AsyncClient(timeout=8.0) as client:
        resp = await client.post(MSG91_BULK_ENDPOINT, json=payload, headers=headers)

    try:
        body: Any = resp.json()
    except ValueError:
        body = resp.text

    record = {
        "label": label,
        "http_status": resp.status_code,
        "headers": dict(resp.headers),
        "body": body,
    }
    out_file.write_text(json.dumps(record, indent=2), encoding="utf-8")

    strict_ok = (
        isinstance(body, dict)
        and 200 <= resp.status_code < 300
        and body.get("hasError") is False
        and body.get("status") == "success"
    )
    keys = list(body.keys()) if isinstance(body, dict) else type(body).__name__
    print(f"[{label}] HTTP={resp.status_code} strict_accept={strict_ok} body_keys={keys}")
    print(f"  masked_body={json.dumps(_mask_obj(body))}")


async def main() -> None:
    load_dotenv(BACKEND_DIR / ".env")

    auth_key = (os.getenv("MSG91_AUTH_KEY") or "").strip()
    integrated = re.sub(r"\D", "", os.getenv("MSG91_INTEGRATED_NUMBER") or "")
    raw_phone = (os.getenv("PHASE3_TEST_PHONE") or "").strip()
    lang = (os.getenv("MSG91_TEMPLATE_LANG") or "en").strip()

    print("MSG91_AUTH_KEY set:", bool(auth_key))
    print("MSG91_INTEGRATED_NUMBER set:", bool(integrated))
    print("PHASE3_TEST_PHONE set:", bool(raw_phone))

    if not auth_key or not integrated or not raw_phone:
        raise SystemExit("ERROR: MSG91_AUTH_KEY, MSG91_INTEGRATED_NUMBER, and PHASE3_TEST_PHONE are all required.")

    digits = re.sub(r"\D", "", raw_phone)
    if len(digits) == 10:
        to_digits = f"91{digits}"
    elif len(digits) == 12 and digits.startswith("91"):
        to_digits = digits
    else:
        raise SystemExit("ERROR: PHASE3_TEST_PHONE must be 10 digits or 91+10 digits.")

    if to_digits == integrated:
        raise SystemExit("REFUSING to send: PHASE3_TEST_PHONE equals MSG91_INTEGRATED_NUMBER.")

    if not SEED_INFO_PATH.exists():
        raise SystemExit("ERROR: Run seed_phase3.py first so seed_info.json exists.")
    seed = json.loads(SEED_INFO_PATH.read_text(encoding="utf-8"))

    today = date.fromisoformat(seed["attendance_date"])
    t_abs = (os.getenv("MSG91_TEMPLATE_ABSENT_INFORM") or "absent_inform").strip()
    t_mk = (os.getenv("MSG91_TEMPLATE_MARKS_SECURED") or "marks_secured").strip()
    t_fr = (os.getenv("MSG91_TEMPLATE_FEE_RECEIPT") or "fee_receipt").strip()

    v_abs = render_absent_inform_variables(
        parent_name=seed["parent_name"],
        student_name=seed["student_name"],
        batch_name=seed["batch_name"],
        attendance_date=today,
        institute_name=seed["institute_name"],
    )
    v_mk = render_marks_secured_variables(
        parent_name=seed["parent_name"],
        exam_name=seed["exam_name"],
        exam_date=today,
        student_name=seed["student_name"],
        source_result_text="45/50",
        institute_name=seed["institute_name"],
    )
    v_fr = render_fee_receipt_variables(
        parent_name=seed["parent_name"],
        total_paid=Decimal(seed["amount_paid"]),
        student_name=seed["student_name"],
        payment_date=today,
        covered_items=[f"Tuition Fee ({today.strftime('%b %Y')})"],
        receipt_nos=[seed["receipt_no"]],
        institute_name=seed["institute_name"],
    )

    CAPTURE_DIR.mkdir(parents=True, exist_ok=True)

    # Stage A2: 3 real template sends
    await _probe(label="absent_inform", out_file=CAPTURE_DIR / "send_absent_inform.json", auth_key=auth_key, integrated_number=integrated, template_name=t_abs, lang=lang, to_digits=to_digits, variables=v_abs)
    await _probe(label="marks_secured", out_file=CAPTURE_DIR / "send_marks_secured.json", auth_key=auth_key, integrated_number=integrated, template_name=t_mk, lang=lang, to_digits=to_digits, variables=v_mk)
    await _probe(label="fee_receipt", out_file=CAPTURE_DIR / "send_fee_receipt.json", auth_key=auth_key, integrated_number=integrated, template_name=t_fr, lang=lang, to_digits=to_digits, variables=v_fr)

    # Stage A3: 2 failure-shape probes (no message delivered)
    await _probe(label="bad_template", out_file=CAPTURE_DIR / "probe_bad_template.json", auth_key=auth_key, integrated_number=integrated, template_name="does_not_exist_phase3_probe", lang=lang, to_digits=to_digits, variables=v_abs)
    await _probe(label="bad_number", out_file=CAPTURE_DIR / "probe_bad_number.json", auth_key=auth_key, integrated_number=integrated, template_name=t_abs, lang=lang, to_digits=f"{to_digits}9", variables=v_abs)


if __name__ == "__main__":
    asyncio.run(main())
