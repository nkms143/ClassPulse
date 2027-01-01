"""Unit tests for v3.2.0 LOW security hardening (LOW-V32-003, LOW-V32-004, LOW-V32-005)."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import get_settings
from app.core.database import get_db
from app.main import app
from app.routers.notifications import MSG91_WEBHOOK_MAX_BODY_BYTES
from app.services.whatsapp_service import sanitize_template_var


class _FakeResult:
    def scalar_one_or_none(self):
        return None


class _FakeDb:
    async def execute(self, *args, **kwargs):
        return _FakeResult()

    async def commit(self):
        return None

    async def rollback(self):
        return None


@pytest.mark.asyncio
async def test_low_v32_003_webhook_auth_before_parse_and_db(monkeypatch, caplog):
    db_calls = 0

    async def _spy_get_db():
        nonlocal db_calls
        db_calls += 1
        yield _FakeDb()

    app.dependency_overrides[get_db] = _spy_get_db
    caplog.set_level(logging.INFO)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # 1. Unset secret -> 503 even on malformed JSON, zero DB sessions opened
            monkeypatch.setenv("MSG91_WEBHOOK_SECRET", "")
            get_settings.cache_clear()
            r_unset = await ac.post(
                "/api/v1/webhooks/msg91/whatsapp",
                content="{not-valid-json",
                headers={"Content-Type": "application/json"},
            )
            assert r_unset.status_code == 503
            assert db_calls == 0

            # 2. Missing / wrong secret -> 401 before JSON parse or size check, zero DB sessions
            secret = "test-only-wh-secret-never-logged"
            monkeypatch.setenv("MSG91_WEBHOOK_SECRET", secret)
            get_settings.cache_clear()

            r_missing = await ac.post(
                "/api/v1/webhooks/msg91/whatsapp",
                content="{not-valid-json",
                headers={"Content-Type": "application/json"},
            )
            assert r_missing.status_code == 401
            assert db_calls == 0
            assert secret not in r_missing.text

            r_wrong = await ac.post(
                "/api/v1/webhooks/msg91/whatsapp",
                content=b"x" * (MSG91_WEBHOOK_MAX_BODY_BYTES + 1024),
                headers={
                    "Content-Type": "application/json",
                    "X-MSG91-Webhook-Secret": "wrong-secret",
                },
            )
            assert r_wrong.status_code == 401
            assert db_calls == 0
            assert secret not in r_wrong.text
            assert secret not in caplog.text

            # 3. Valid secret + malformed JSON / non-object JSON -> 422
            valid_headers = {
                "Content-Type": "application/json",
                "X-MSG91-Webhook-Secret": secret,
            }
            r_bad_json = await ac.post(
                "/api/v1/webhooks/msg91/whatsapp",
                content="{not-valid-json",
                headers=valid_headers,
            )
            assert r_bad_json.status_code == 422

            r_array = await ac.post(
                "/api/v1/webhooks/msg91/whatsapp",
                content="[1, 2, 3]",
                headers=valid_headers,
            )
            assert r_array.status_code == 422

            # 4. Valid secret + Content-Length > 64 KB -> 413
            oversized = json.dumps({"pad": "a" * (MSG91_WEBHOOK_MAX_BODY_BYTES + 10)}).encode()
            r_cl_big = await ac.post(
                "/api/v1/webhooks/msg91/whatsapp",
                content=oversized,
                headers=valid_headers,
            )
            assert r_cl_big.status_code == 413

            # 5. Valid secret + invalid/non-integer Content-Length + small valid JSON -> 200 (no 500)
            r_bad_cl = await ac.post(
                "/api/v1/webhooks/msg91/whatsapp",
                content=json.dumps({"direction": 0}),
                headers={**valid_headers, "Content-Length": "not-a-number"},
            )
            assert r_bad_cl.status_code == 200
            assert r_bad_cl.json() == {"status": "ignored"}

            # 6. Valid secret + chunked body > 64 KB (no Content-Length) -> 413, aborts stream early
            chunks_yielded = 0

            async def _oversized_stream():
                nonlocal chunks_yielded
                chunk = b"a" * (16 * 1024)
                for _ in range(10):  # 160 KB total if not aborted
                    chunks_yielded += 1
                    yield chunk

            r_stream_big = await ac.post(
                "/api/v1/webhooks/msg91/whatsapp",
                content=_oversized_stream(),
                headers=valid_headers,
            )
            assert r_stream_big.status_code == 413
            assert chunks_yielded <= 5
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_low_v32_004_sanitize_template_var_order_control_bidi_and_indic():
    # Step (a): CR/LF/TAB become spaces so word boundaries remain intact
    assert sanitize_template_var("Aarav\nSharma\tJr\rSingh") == "Aarav Sharma Jr Singh"
    assert sanitize_template_var("Line1\r\n\tLine2") == "Line1 Line2"

    # Step (b): C0/C1 control characters and Unicode bidi marks stripped
    crafted = "Aarav\x00\x07\x1b[31m\x7f\x80\x9f\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069Sharma"
    assert sanitize_template_var(crafted) == "Aarav[31mSharma"

    # ZWNJ (\u200c) and ZWJ (\u200d) MUST be preserved for Indic names
    malayalam_zwj = "വിജയ\u200dലക്ഷ്മി"
    hindi_zwnj = "प्र\u200cकाश"
    tamil_text = "அருண் குமார்"
    telugu_text = "లక్ష్మి\u200cనారాయణ"
    for name in (malayalam_zwj, hindi_zwnj, tamil_text, telugu_text):
        assert sanitize_template_var(name) == name

    # Normal Unicode text & length cap unchanged
    assert sanitize_template_var("  José   María  ") == "José María"
    assert len(sanitize_template_var("a" * 1200)) == 1024


def test_low_v32_005_dockerignore_excludes_phase3_only():
    dockerignore_path = Path(__file__).resolve().parents[1] / ".dockerignore"
    lines = [
        ln.strip()
        for ln in dockerignore_path.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    assert "scripts/phase3/" in lines
    assert "scripts" not in lines
    assert "scripts/" not in lines
    assert "app" not in lines
    assert "migrations" not in lines
