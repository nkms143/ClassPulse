"""Phase 3 standalone MSG91 webhook capture server (port 8001).

Usage:
  .\.venv\Scripts\python.exe scripts/phase3/webhook_capture.py

Appends EVERY incoming request (method, path, query, headers with secrets masked, raw body)
to backend/phase3_capture/webhook_raw.jsonl and returns HTTP 200.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

BACKEND_DIR = Path(__file__).resolve().parents[2]
CAPTURE_DIR = BACKEND_DIR / "phase3_capture"
CAPTURE_FILE = CAPTURE_DIR / "webhook_raw.jsonl"

_SENSITIVE_HEADERS = {"authorization", "authkey", "x-msg91-webhook-secret", "cookie"}

app = FastAPI(title="Phase 3 MSG91 Webhook Capture")


@app.api_route("/{full_path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
async def capture_all(request: Request, full_path: str) -> JSONResponse:
    CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
    raw_bytes = await request.body()
    raw_text = raw_bytes.decode("utf-8", errors="replace")
    try:
        parsed_body = json.loads(raw_text) if raw_text else None
    except ValueError:
        parsed_body = None

    masked_headers = {
        k: ("[REDACTED]" if k.lower() in _SENSITIVE_HEADERS else v)
        for k, v in request.headers.items()
    }

    entry = {
        "received_at": datetime.now(timezone.utc).isoformat(),
        "method": request.method,
        "path": f"/{full_path}",
        "query": dict(request.query_params),
        "headers": masked_headers,
        "raw_body": raw_text,
        "parsed_body": parsed_body,
    }
    with CAPTURE_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")

    return JSONResponse(status_code=200, content={"status": "captured"})


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8001)
