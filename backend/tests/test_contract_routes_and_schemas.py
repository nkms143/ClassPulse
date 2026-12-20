"""Verify FastAPI routes and Pydantic schemas conform strictly to 02_system_contract.yaml."""

from pathlib import Path
from uuid import uuid4

import pytest
import yaml
from pydantic import ValidationError

from app.main import app
from app.schemas.attendance import AttendanceBulkRequest
from app.schemas.fee import FeeReceiptCreateRequest, FeeReceiptVoidRequest
from app.schemas.student import StudentCreateRequest


def test_all_contract_endpoints_registered() -> None:
    """Every endpoint in 02_system_contract.yaml must exist with exact method and path."""
    contract_path = Path(__file__).resolve().parents[2] / "02_system_contract.yaml"
    contract = yaml.safe_load(contract_path.read_text(encoding="utf-8"))

    registered: set[tuple[str, str]] = set()
    for route in app.routes:
        methods = getattr(route, "methods", None)
        path = getattr(route, "path", None)
        if methods and path:
            for method in methods:
                registered.add((method.upper(), path))

    missing: list[str] = []
    for ep in contract["api_endpoints"]:
        key = (ep["method"].upper(), ep["path"])
        if key not in registered:
            missing.append(f"{ep['id']} {key[0]} {key[1]}")

    assert not missing, f"Missing contract endpoints: {missing}"


def test_openapi_response_keys_and_status_codes_match_contract() -> None:
    """Verify every endpoint's success status code and top-level response keys match 02_system_contract.yaml."""
    contract_path = Path(__file__).resolve().parents[2] / "02_system_contract.yaml"
    contract = yaml.safe_load(contract_path.read_text(encoding="utf-8"))
    openapi = app.openapi()
    components = openapi.get("components", {}).get("schemas", {})

    def resolve_props(schema_obj: dict) -> dict:
        if "$ref" in schema_obj:
            ref_name = schema_obj["$ref"].split("/")[-1]
            return components.get(ref_name, {}).get("properties", {})
        return schema_obj.get("properties", {})

    for ep in contract["api_endpoints"]:
        if ep["id"] in ("API-023", "API-024", "API-025"):
            continue  # Immutability guard endpoints always return 403
        path_item = openapi["paths"][ep["path"]]
        op = path_item[ep["method"].lower()]
        expected_status = str(ep["success_response"]["status_code"]).split()[0]
        assert expected_status in op["responses"], (
            f"{ep['id']} missing status {expected_status} in OpenAPI"
        )
        expected_schema = ep["success_response"].get("schema")
        if isinstance(expected_schema, dict) and expected_schema:
            resp_content = op["responses"][expected_status].get("content", {})
            json_schema = resp_content.get("application/json", {}).get("schema", {})
            props = resolve_props(json_schema)
            missing_keys = [k for k in expected_schema.keys() if k not in props]
            assert not missing_keys, f"{ep['id']} missing response keys: {missing_keys}"


def test_student_schema_phone_normalization_and_validation() -> None:
    """REQ-004 / EDGE-015: Indian mobile normalization and invalid-length rejection."""
    valid = StudentCreateRequest(
        full_name="Aarav Sharma",
        parent_name="Rajesh Sharma",
        parent_whatsapp="+91 98765-43210",
        batch_id=uuid4(),
        billing_cycle_day=5,
        enrollment_date="2026-12-01",
    )
    assert valid.parent_whatsapp == "9876543210"

    for bad_phone in ["987654321", "9876543210123", "abcdefghij"]:
        with pytest.raises(ValidationError):
            StudentCreateRequest(
                full_name="Aarav Sharma",
                parent_name="Rajesh Sharma",
                parent_whatsapp=bad_phone,
                batch_id=uuid4(),
                billing_cycle_day=5,
                enrollment_date="2026-12-01",
            )


def test_fee_receipt_and_void_boundary_validation() -> None:
    """EDGE-011, EDGE-013, EDGE-014: Reject invalid fee_month, <=0 amount_paid, and empty void_reason."""
    with pytest.raises(ValidationError):
        FeeReceiptCreateRequest(
            student_id=uuid4(),
            fee_month="2026-13",
            amount_paid=500,
            payment_mode="UPI",
            payment_date="2026-12-01",
        )

    with pytest.raises(ValidationError):
        FeeReceiptCreateRequest(
            student_id=uuid4(),
            fee_month="2026-12",
            amount_paid=0,
            payment_mode="Cash",
            payment_date="2026-12-01",
        )

    with pytest.raises(ValidationError):
        FeeReceiptCreateRequest(
            student_id=uuid4(),
            fee_month="2026-12",
            amount_paid=-100,
            payment_mode="Cash",
            payment_date="2026-12-01",
        )

    with pytest.raises(ValidationError):
        FeeReceiptVoidRequest(void_reason="   ")


def test_attendance_bulk_rejects_empty_and_duplicate_students() -> None:
    """API-016: Reject empty records list or duplicate student_id in payload."""
    with pytest.raises(ValidationError):
        AttendanceBulkRequest(
            batch_id=uuid4(),
            attendance_date="2026-12-09",
            records=[],
        )

    sid = uuid4()
    with pytest.raises(ValidationError):
        AttendanceBulkRequest(
            batch_id=uuid4(),
            attendance_date="2026-12-09",
            records=[
                {"student_id": sid, "status": "Present"},
                {"student_id": sid, "status": "Absent"},
            ],
        )
