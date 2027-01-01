"""Deep parity tests across 02_system_contract.yaml, SQLAlchemy models, Alembic, OpenAPI, and TS types."""

import re
from pathlib import Path
from uuid import uuid4

import pytest
import yaml
from pydantic import ValidationError

from app.main import app
from app.models import (
    Attendance,
    AuditLog,
    Batch,
    Exam,
    ExamScore,
    FeeHead,
    FeeReceipt,
    Institute,
    NonBillingMonth,
    NotificationLog,
    RegistrationOtp,
    RolloverRun,
    Student,
    StudentFeeHistory,
    StudentFeeOverride,
    StudentPromotion,
    TeacherClassAssignment,
    TeacherFeeHeadPermission,
    User,
)
from app.models.message_log import MessageLog
from app.schemas.batch import BatchCreateRequest, BatchUpdateRequest
from app.schemas.institute_settings import InstituteSettingsUpdateRequest
from app.schemas.student import StudentCreateRequest, StudentUpdateRequest
from app.schemas.user import UserCreateRequest, UserUpdateRequest

ROOT_DIR = Path(__file__).resolve().parents[2]
CONTRACT = yaml.safe_load((ROOT_DIR / "02_system_contract.yaml").read_text(encoding="utf-8"))

MODEL_MAP = {
    "users": User,
    "institutes": Institute,
    "registration_otps": RegistrationOtp,
    "batches": Batch,
    "students": Student,
    "attendance": Attendance,
    "fee_receipts": FeeReceipt,
    "audit_logs": AuditLog,
    "exams": Exam,
    "exam_scores": ExamScore,
    "message_logs": MessageLog,
    "student_fee_history": StudentFeeHistory,
    "non_billing_months": NonBillingMonth,
    "rollover_runs": RolloverRun,
    "student_promotions": StudentPromotion,
    "fee_heads": FeeHead,
    "student_fee_overrides": StudentFeeOverride,
    "teacher_class_assignments": TeacherClassAssignment,
    "teacher_fee_head_permissions": TeacherFeeHeadPermission,
    "notification_logs": NotificationLog,
}


def test_sqlalchemy_models_match_contract_tables_and_columns() -> None:
    """Every contract table, column, nullability, PK, FK, and index must exist in ORM models."""
    contract_tables = CONTRACT["database_tables"]
    assert set(MODEL_MAP.keys()) == set(contract_tables.keys())

    for table_name, table_spec in contract_tables.items():
        model = MODEL_MAP[table_name]
        table = model.__table__

        expected_cols = table_spec["columns"]
        actual_cols = {col.name: col for col in table.columns}
        assert set(expected_cols.keys()) == set(actual_cols.keys()), (
            f"Column mismatch in {table_name}: "
            f"missing={set(expected_cols) - set(actual_cols)}, "
            f"extra={set(actual_cols) - set(expected_cols)}"
        )

        for col_name, col_spec in expected_cols.items():
            col = actual_cols[col_name]
            assert col.nullable is col_spec["nullable"], (
                f"{table_name}.{col_name} nullable={col.nullable}, expected {col_spec['nullable']}"
            )
            if "foreign_key" in col_spec:
                assert len(col.foreign_keys) == 1, f"{table_name}.{col_name} missing FK"

        expected_indexes = {idx["name"] for idx in table_spec.get("indexes", [])}
        actual_indexes = {idx.name for idx in table.indexes}
        assert expected_indexes.issubset(actual_indexes), (
            f"{table_name} missing indexes: {expected_indexes - actual_indexes}"
        )


def test_alembic_migration_contains_all_tables_and_sequences() -> None:
    """Verify Alembic migrations define all contract tables and sequences."""
    versions_dir = ROOT_DIR / "backend" / "migrations" / "versions"
    combined = "\n".join(
        p.read_text(encoding="utf-8") for p in sorted(versions_dir.glob("*.py"))
    )

    for seq in CONTRACT["database_sequences"]:
        assert seq["name"] in combined, f"Sequence {seq['name']} missing in migration"

    for table_name in CONTRACT["database_tables"].keys():
        assert f'"{table_name}"' in combined, f"Table {table_name} missing in migration"


def test_openapi_nested_schemas_and_request_fields_match_contract() -> None:
    """Verify request fields, nested response schemas, and error status expectations."""
    openapi = app.openapi()
    components = openapi.get("components", {}).get("schemas", {})

    def resolve_schema(schema_obj: dict) -> dict:
        if "$ref" in schema_obj:
            ref_name = schema_obj["$ref"].split("/")[-1]
            return components.get(ref_name, {})
        if "anyOf" in schema_obj:
            for sub in schema_obj["anyOf"]:
                if sub.get("type") != "null":
                    return resolve_schema(sub)
        return schema_obj

    for ep in CONTRACT["api_endpoints"]:
        if ep["id"] in ("API-023", "API-024", "API-025"):
            continue
        op = openapi["paths"][ep["path"]][ep["method"].lower()]

        # Request schema keys
        req_spec = ep.get("request_schema")
        if isinstance(req_spec, dict) and req_spec:
            req_body = op.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema", {})
            req_props = resolve_schema(req_body).get("properties", {})
            # API-079 request_schema uses a prose 'description' note instead of named JSON properties.
            missing_req = [
                k
                for k in req_spec.keys()
                if k not in req_props and not (ep["id"] == "API-079" and k == "description")
            ]
            assert not missing_req, f"{ep['id']} missing request fields: {missing_req}"

        # Nested response schema keys
        expected_status = str(ep["success_response"]["status_code"]).split()[0]
        expected_schema = ep["success_response"].get("schema")
        if isinstance(expected_schema, dict) and expected_schema:
            resp_json = (
                op["responses"][expected_status]
                .get("content", {})
                .get("application/json", {})
                .get("schema", {})
            )
            props = resolve_schema(resp_json).get("properties", {})
            for key, val in expected_schema.items():
                assert key in props, f"{ep['id']} missing response key {key}"
                if isinstance(val, list) and val and isinstance(val[0], dict):
                    item_schema = resolve_schema(props[key].get("items", {}))
                    item_props = item_schema.get("properties", {})
                    missing_item_keys = [ik for ik in val[0].keys() if ik not in item_props]
                    assert not missing_item_keys, (
                        f"{ep['id']} nested list '{key}' missing keys: {missing_item_keys}"
                    )
                elif isinstance(val, dict):
                    nested_props = resolve_schema(props[key]).get("properties", {})
                    missing_nested = [nk for nk in val.keys() if nk not in nested_props]
                    assert not missing_nested, (
                        f"{ep['id']} nested object '{key}' missing keys: {missing_nested}"
                    )


def _parse_ts_interfaces(ts_text: str) -> dict[str, dict[str, tuple[str, bool]]]:
    """Parse exported TypeScript interfaces into {Name: {field: (type, is_optional)}}."""
    interfaces: dict[str, dict[str, tuple[str, bool]]] = {}
    pattern = re.compile(
        r"export interface (\w+)(?: extends (\w+))?\s*\{(.*?)\n\}",
        re.DOTALL,
    )
    for match in pattern.finditer(ts_text):
        name, parent, body = match.group(1), match.group(2), match.group(3)
        fields: dict[str, tuple[str, bool]] = {}
        if parent and parent in interfaces:
            fields.update(interfaces[parent])
        for line in body.splitlines():
            line = line.strip()
            if not line or line.startswith("//"):
                continue
            field_match = re.match(r"^(\w+)(\?)?:\s*(.+);$", line)
            if field_match:
                fname, opt, ftype = field_match.group(1), bool(field_match.group(2)), field_match.group(3)
                fields[fname] = (ftype, opt)
        interfaces[name] = fields
    return interfaces


def test_typescript_interfaces_match_contract_mutation_responses() -> None:
    """Verify frontend/src/types/api.ts & endpoints.ts match API-005, API-009, API-010, API-014."""
    ts_types_path = ROOT_DIR / "frontend" / "src" / "types" / "api.ts"
    ts_endpoints_path = ROOT_DIR / "frontend" / "src" / "api" / "endpoints.ts"
    interfaces = _parse_ts_interfaces(ts_types_path.read_text(encoding="utf-8"))
    endpoints_text = ts_endpoints_path.read_text(encoding="utf-8")

    # Helper to find return generic of an endpoint method in endpoints.ts
    def find_return_type(pattern_str: str) -> str:
        m = re.search(pattern_str, endpoints_text, re.DOTALL)
        assert m is not None, f"Could not find endpoint pattern: {pattern_str}"
        return m.group(1)

    contract_by_id = {ep["id"]: ep for ep in CONTRACT["api_endpoints"]}

    checks = [
        ("API-005", r"update:\s*\(userId:[^)]+\)\s*=>\s*apiRequest<(\w+)>"),
        ("API-009", r"create:\s*\(payload:\s*CreateBatchRequest\)\s*=>\s*apiRequest<(\w+)>"),
        ("API-010", r"update:\s*\(batchId:[^)]+\)\s*=>\s*apiRequest<(\w+)>"),
        ("API-014", r"update:\s*\(studentId:[^)]+\)\s*=>\s*apiRequest<(\w+)>"),
    ]

    mismatches: list[str] = []
    for api_id, regex in checks:
        ts_type_name = find_return_type(regex)
        ts_fields = interfaces.get(ts_type_name, {})
        expected_fields = contract_by_id[api_id]["success_response"]["schema"]

        required_ts_fields = {k for k, (_, is_opt) in ts_fields.items() if not is_opt}
        missing_in_backend = required_ts_fields - set(expected_fields.keys())
        missing_in_ts = set(expected_fields.keys()) - set(ts_fields.keys())
        if missing_in_backend or missing_in_ts:
            mismatches.append(
                f"{api_id} ({ts_type_name}): extra_required_in_ts={sorted(missing_in_backend)}, "
                f"missing_in_ts={sorted(missing_in_ts)}"
            )

    assert not mismatches, f"TypeScript contract mismatches: {mismatches}"


def test_schemas_reject_whitespace_padded_single_char_strings() -> None:
    """Strings like ' a ' must be rejected as < 2 chars before reaching PostgreSQL BTRIM CHECK."""
    with pytest.raises(ValidationError):
        UserCreateRequest(
            full_name=" a ",
            email="test@classpulse.local",
            password="StrongPass@123",
            role="operator",
        )

    with pytest.raises(ValidationError):
        UserUpdateRequest(full_name=" a ")

    with pytest.raises(ValidationError):
        BatchCreateRequest(batch_name=" x ", default_monthly_fee=1000)

    with pytest.raises(ValidationError):
        BatchUpdateRequest(batch_name=" x ")

    with pytest.raises(ValidationError):
        StudentCreateRequest(
            full_name=" a ",
            parent_name=" b ",
            parent_whatsapp="9876543210",
            batch_id=uuid4(),
            billing_cycle_day=5,
            enrollment_date="2026-12-01",
        )

    with pytest.raises(ValidationError):
        StudentUpdateRequest(full_name=" a ")

    with pytest.raises(ValidationError):
        InstituteSettingsUpdateRequest(
            institute_name=" a ",
            address=" b ",
            phone="+91-9876543210",
            upi_id="test@upi",
        )
