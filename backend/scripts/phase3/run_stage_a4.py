"""Phase 3 Stage A4: calls real API-071, API-073, and API-075 against local classpulse_phase3_scratch.

Usage (PowerShell, in the terminal with PHASE3_TEST_PHONE set):
  .\.venv\Scripts\python.exe scripts/phase3/run_stage_a4.py
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

import httpx
from dotenv import load_dotenv
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

BACKEND_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_DIR))

from app.models.audit_log import AuditLog
from app.models.notification_log import NotificationLog

CAPTURE_DIR = BACKEND_DIR / "phase3_capture"
SEED_INFO_PATH = CAPTURE_DIR / "seed_info.json"
TOKEN_PATH = CAPTURE_DIR / "admin_token.txt"


def _mask_obj(obj):
    if isinstance(obj, dict):
        return {k: ("[REDACTED]" if "auth" in k.lower() or "token" in k.lower() else _mask_obj(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_mask_obj(x) for x in obj]
    if isinstance(obj, str):
        return re.sub(r"\b\d{10,15}\b", lambda m: f"******{m.group(0)[-4:]}", obj)
    return obj


async def main() -> None:
    load_dotenv(BACKEND_DIR / ".env")
    parsed = urlparse(os.getenv("DATABASE_URL", ""))
    if parsed.hostname not in ("localhost", "127.0.0.1"):
        raise SystemExit(f"REFUSING non-localhost DB: {parsed.hostname}")

    seed = json.loads(SEED_INFO_PATH.read_text(encoding="utf-8"))
    token = TOKEN_PATH.read_text(encoding="utf-8").strip()
    inst_id = seed["institute_id"]

    scratch_sync_url = urlunparse(parsed._replace(path="/classpulse_phase3_scratch"))
    scratch_async_url = urlunparse(parsed._replace(scheme="postgresql+asyncpg", path="/classpulse_phase3_scratch"))
    print(f"DB_HOST={parsed.hostname} DB_PORT={parsed.port} DB_NAME=classpulse_phase3_scratch")
    print("WHATSAPP_AUTOMATION_ENABLED=true (process env only)")
    print(f"WHATSAPP_PILOT_INSTITUTE_IDS={inst_id} (process env only)")

    env = dict(os.environ)
    env["DATABASE_URL"] = scratch_sync_url
    env["WHATSAPP_AUTOMATION_ENABLED"] = "true"
    env["WHATSAPP_PILOT_INSTITUTE_IDS"] = inst_id
    env.setdefault("MSG91_TEMPLATE_ABSENT_INFORM", "absent_inform")
    env.setdefault("MSG91_TEMPLATE_MARKS_SECURED", "marks_secured")
    env.setdefault("MSG91_TEMPLATE_FEE_RECEIPT", "fee_receipt")
    env.setdefault("MSG91_TEMPLATE_LANG", "en")

    port = 8019
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(BACKEND_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        base_url = f"http://127.0.0.1:{port}"
        async with httpx.AsyncClient(timeout=20.0) as client:
            for _ in range(30):
                try:
                    hr = await client.get(f"{base_url}/api/v1/health")
                    if hr.status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.5)

            headers = {"Authorization": f"Bearer {token}"}
            calls = [
                (
                    "API-071 absent",
                    f"{base_url}/api/v1/notifications/whatsapp/absent",
                    {"attendance_id": seed["attendance_id"], "idempotency_key": f"p3-abs-{uuid4().hex[:8]}"},
                ),
                (
                    "API-073 marks",
                    f"{base_url}/api/v1/notifications/whatsapp/marks",
                    {"exam_id": seed["exam_id"], "student_id": seed["student_id"], "idempotency_key": f"p3-mk-{uuid4().hex[:8]}"},
                ),
                (
                    "API-075 fee_receipt",
                    f"{base_url}/api/v1/notifications/whatsapp/fee-receipt",
                    {"receipt_id": seed["receipt_id"], "idempotency_key": f"p3-fr-{uuid4().hex[:8]}"},
                ),
            ]
            for label, url, payload in calls:
                r = await client.post(url, json=payload, headers=headers)
                print(f"\n[{label}] HTTP={r.status_code} body={json.dumps(_mask_obj(r.json()))}")

        engine = create_async_engine(scratch_async_url, pool_size=2, max_overflow=0)
        sf = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        async with sf() as s:
            notifs = (await s.execute(select(NotificationLog).order_by(NotificationLog.created_at.asc()))).scalars().all()
            print(f"\n--- notification_logs ({len(notifs)} row(s)) ---")
            for n in notifs:
                print(
                    json.dumps(
                        _mask_obj(
                            {
                                "id": str(n.id),
                                "template_type": n.template_type,
                                "context_key": n.context_key,
                                "status": n.status,
                                "provider_message_id": n.provider_message_id,
                                "recipient_last4": n.recipient_last4,
                                "error_code": n.error_code,
                                "error_message": n.error_message,
                            }
                        )
                    )
                )
            audits = (await s.execute(select(AuditLog).order_by(AuditLog.created_at.asc()))).scalars().all()
            print(f"\n--- audit_logs ({len(audits)} row(s)) ---")
            for a in audits:
                print(
                    json.dumps(
                        _mask_obj(
                            {
                                "id": str(a.id),
                                "actor_role": a.actor_role,
                                "entity_type": a.entity_type,
                                "action": a.action,
                                "reason": a.reason,
                                "metadata_json": a.metadata_json,
                            }
                        )
                    )
                )
        await engine.dispose()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    asyncio.run(main())
