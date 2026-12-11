"""Adversarial injection, path traversal, decimal precision, and input-abuse verification tests."""

from collections.abc import AsyncGenerator
from datetime import date, datetime, timezone
from decimal import Decimal
import io
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from openpyxl import load_workbook
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.core.utils import neutralize_formula, today_ist
from app.main import app
from app.models.user import User
from app.services.export_service import _to_csv_bytes, _to_xlsx_bytes
from app.services.pdf_service import generate_fee_receipt_pdf, safe_receipt_pdf_path


class _FakeResult:
    def __init__(self, value=None, rows=None):
        self._value = value
        self._rows = rows if rows is not None else []

    def scalar_one(self):
        return self._value

    def scalar_one_or_none(self):
        return self._value

    def one_or_none(self):
        return self._value

    def scalars(self):
        rows = self._rows

        class _Scalars:
            def all(self_inner):
                return rows

        return _Scalars()

    def all(self):
        return self._rows


class _FakeTx:
    def __init__(self, _session=None) -> None:
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False


class FakeSession:
    def __init__(self, execute_fn=None) -> None:
        self._execute_fn = execute_fn
        self.added: list[object] = []
        self.executed_stmts: list[object] = []

    def begin(self) -> _FakeTx:
        return _FakeTx(self)

    def add(self, obj: object) -> None:
        if getattr(obj, "id", None) is None:
            setattr(obj, "id", uuid4())
        now = datetime.now(timezone.utc)
        if hasattr(obj, "created_at") and getattr(obj, "created_at", None) is None:
            setattr(obj, "created_at", now)
        if hasattr(obj, "updated_at") and getattr(obj, "updated_at", None) is None:
            setattr(obj, "updated_at", now)
        self.added.append(obj)

    async def flush(self) -> None:
        pass

    async def rollback(self) -> None:
        pass

    def expunge(self, _obj: object) -> None:
        pass

    async def execute(self, stmt, *_args, **_kwargs):
        self.executed_stmts.append(stmt)
        if self._execute_fn is None:
            return _FakeResult()
        res = self._execute_fn(stmt)
        if "FROM institutes" in str(stmt) and isinstance(res, _FakeResult) and not hasattr(res._value, "plan_status"):
            return _FakeResult(
                value=SimpleNamespace(
                    id=uuid4(),
                    institute_name="ClassPulse",
                    address="Bengaluru",
                    phone="+91-9876543210",
                    upi_id="cp@upi",
                    plan_status="Active",
                    trial_ends_at=None,
                    is_active=True,
                )
            )
        return res


def _make_user(role: str = "admin") -> User:
    now = datetime.now(timezone.utc)
    uid = uuid4()
    return User(
        id=uid,
        institute_id=None if role == "super_admin" else uuid4(),
        full_name=f"Inj {role.title()}",
        email=f"inj.{role}.{uid.hex[:6]}@classpulse.local",
        password_hash=hash_password("StrongPass@123"),
        role=role,
        is_active=True,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


def _override_session(session: FakeSession) -> None:
    async def _gen() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _gen


@pytest.mark.asyncio
async def test_sql_injection_payloads_parameterized_in_search_filters() -> None:
    """Verify SQL injection strings in search queries are bound as SQL parameters, not interpolated."""
    admin = _make_user("admin")
    sqli_payload = "'; DROP TABLE users; --"

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql and "users.id =" in sql:
            return _FakeResult(value=admin)
        if "count(" in sql:
            return _FakeResult(value=0)
        return _FakeResult(rows=[])

    session = FakeSession(execute_fn=exec_fn)
    _override_session(session)
    token, _ = create_access_token(
        user_id=admin.id,
        email=admin.email,
        full_name=admin.full_name,
        role="admin",
        institute_id=admin.institute_id,
    )
    headers = {"Authorization": f"Bearer {token}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for path in (
            f"/api/v1/users?search={sqli_payload}",
            f"/api/v1/students?search={sqli_payload}",
            f"/api/v1/fees/receipts?search={sqli_payload}",
            f"/api/v1/fees/ledger?fee_month=2026-12&search={sqli_payload}",
        ):
            resp = await client.get(path, headers=headers)
            assert resp.status_code == 200

    # Ensure raw SQLi payload never appeared unparameterized in compiled SQL text
    for stmt in session.executed_stmts:
        assert "DROP TABLE" not in str(stmt)

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_path_traversal_blocked_on_pdf_and_export_endpoints(temp_pdf_dir: Path) -> None:
    """Verify path traversal payloads are rejected on PDF download and report export endpoints."""
    admin = _make_user("admin")
    _override_session(FakeSession(execute_fn=lambda _s: _FakeResult(value=admin)))
    token, _ = create_access_token(
        user_id=admin.id,
        email=admin.email,
        full_name=admin.full_name,
        role="admin",
        institute_id=admin.institute_id,
    )
    headers = {"Authorization": f"Bearer {token}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for traversal in ("../../etc/passwd", "..%2F..%2Fwindows%2Fwin.ini", "not-a-uuid"):
            r_pdf = await client.get(f"/api/v1/fees/receipts/{traversal}/pdf", headers=headers)
            assert r_pdf.status_code in (404, 422)

        r_export = await client.get(
            "/api/v1/reports/fees/export?fee_month=2026-12&format=../../etc/passwd",
            headers=headers,
        )
        assert r_export.status_code == 422

    rid = uuid4()
    resolved = safe_receipt_pdf_path(rid)
    assert resolved.parent == temp_pdf_dir.resolve()
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_xss_and_xml_payloads_escaped_in_pdf_exports(temp_pdf_dir: Path) -> None:
    """Verify XSS / XML tag payloads in student/batch/remarks render safely without PDF parser failure."""
    admin = _make_user("admin")
    batch = SimpleNamespace(id=uuid4(), batch_name="<script>alert(1)</script> & Batch")
    rcpt = SimpleNamespace(
        id=uuid4(),
        receipt_no="RCPT-202612-00001",
        student_id=uuid4(),
        batch_id=batch.id,
        fee_month="2026-12",
        amount_due=Decimal("2000.00"),
        amount_paid=Decimal("1000.00"),
        payment_mode="UPI",
        transaction_ref_no="<img src=x onerror=alert(1)>",
        payment_date=date(2026, 12, 9),
        status="Partial",
        void_reason=None,
    )

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=[(rcpt, "CP-2026-0001", "<script>alert(1)</script>", batch.batch_name)])
        return _FakeResult(rows=[])

    _override_session(FakeSession(execute_fn=exec_fn))
    token, _ = create_access_token(
        user_id=admin.id,
        email=admin.email,
        full_name=admin.full_name,
        role="admin",
        institute_id=admin.institute_id,
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/reports/fees/export?fee_month=2026-12&format=pdf",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "application/pdf"

    pdf_bytes, _ = generate_fee_receipt_pdf(
        receipt_id=uuid4(),
        receipt_no="RCPT-202612-00002",
        institute_name="<b>Test</b>",
        institute_address="Addr",
        institute_phone="+91-9876543210",
        institute_upi_id="cp@upi",
        student_name="<script>alert(1)</script>",
        student_code="CP-2026-0002",
        batch_name="Batch <1>",
        fee_month="2026-12",
        amount_due=Decimal("2000.00"),
        amount_paid=Decimal("2000.00"),
        balance_remaining=Decimal("0.00"),
        payment_mode="Cash",
        transaction_ref_no=None,
        payment_date="2026-12-09",
        status_value="Paid",
        remarks="<svg onload=alert(1)>",
        persist_to_disk=False,
    )
    assert pdf_bytes.startswith(b"%PDF-")
    app.dependency_overrides.clear()


def test_vuln_010_csv_xlsx_formula_injection_newline_and_space_padded() -> None:
    """VULN-010: neutralize_formula must neutralize newline-prefixed and leading-space formula payloads."""
    for payload in ["=CMD()", "+SUM(1,2)", "-1+1", "@SUM(1)", "\t=1", "\r=1"]:
        assert str(neutralize_formula(payload)).startswith("'")

    # Currently bypassable if unstripped string starts with \n or space before =/+/-/@
    for bypass_payload in ["\n=CMD()", " =HYPERLINK(\"http://evil\")"]:
        result = neutralize_formula(bypass_payload)
        assert isinstance(result, str) and result.startswith("'"), (
            f"VULN-010: Formula payload {bypass_payload!r} was NOT neutralized (got {result!r})"
        )


@pytest.mark.asyncio
async def test_vuln_002_sub_cent_decimal_precision_corrupts_receipt_status() -> None:
    """VULN-002: Sub-cent decimals (>2 decimal places) must be rejected with 422 to prevent Partial-on-full-payment corruption."""
    op = _make_user("operator")
    batch = SimpleNamespace(id=uuid4(), batch_name="Maths", default_monthly_fee=Decimal("2000.00"), is_active=True)
    stu = SimpleNamespace(
        id=uuid4(),
        student_code="CP-2026-0001",
        full_name="Aarav",
        parent_name="Rajesh",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("2000.00"),
    )
    inst = SimpleNamespace(
        id=op.institute_id,
        institute_name="ClassPulse",
        address="Bengaluru",
        phone="+91-9876543210",
        upi_id="cp@upi",
        plan_status="Active",
        trial_ends_at=None,
        is_active=True,
        created_by=None,
        updated_by=None,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=op)
        if "FROM students" in sql:
            return _FakeResult(value=stu)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "nextval('receipt_no_seq')" in sql:
            return _FakeResult(value=1)
        return _FakeResult(rows=[])

    _override_session(FakeSession(execute_fn=exec_fn))
    token, _ = create_access_token(
        user_id=op.id,
        email=op.email,
        full_name=op.full_name,
        role="operator",
        institute_id=op.institute_id,
    )
    headers = {"Authorization": f"Bearer {token}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1999.996 rounds to 2000.00 in PostgreSQL NUMERIC(10,2), yet balance_remaining=0.004 -> status='Partial'!
        resp = await client.post(
            "/api/v1/fees/receipts",
            json={
                "student_id": str(stu.id),
                "fee_month": "2026-12",
                "amount_paid": 1999.996,
                "payment_mode": "UPI",
                "payment_date": today_ist().isoformat(),
            },
            headers=headers,
        )
        assert resp.status_code == 422, (
            f"VULN-002: Sub-cent payment 1999.996 was accepted (status={resp.status_code}, body={resp.json()})"
        )

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_vuln_003_fee_month_0000_500_crash_and_ancient_enrollment_dos() -> None:
    """VULN-003: fee_month=0000-01 must return 422 (not 500 ValueError) and ancient enrollment_date must be bounded."""
    op = _make_user("operator")
    viewer = _make_user("viewer")
    batch = SimpleNamespace(id=uuid4(), batch_name="Maths", is_active=True)

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            params = stmt.compile().params
            uid = next(iter(params.values()), None)
            return _FakeResult(value=op if uid == op.id else viewer)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        return _FakeResult(rows=[])

    _override_session(FakeSession(execute_fn=exec_fn))
    op_token, _ = create_access_token(
        user_id=op.id,
        email=op.email,
        full_name=op.full_name,
        role="operator",
        institute_id=op.institute_id,
    )
    viewer_token, _ = create_access_token(
        user_id=viewer.id,
        email=viewer.email,
        full_name=viewer.full_name,
        role="viewer",
        institute_id=viewer.institute_id,
    )

    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test"
    ) as client:
        r_ledger = await client.get(
            "/api/v1/fees/ledger?fee_month=0000-01",
            headers={"Authorization": f"Bearer {viewer_token}"},
        )
        assert r_ledger.status_code == 422, (
            f"VULN-003: fee_month=0000-01 caused HTTP {r_ledger.status_code} ({r_ledger.text})"
        )

        r_stu = await client.post(
            "/api/v1/students",
            json={
                "full_name": "Ancient Student",
                "parent_name": "Parent Name",
                "parent_whatsapp": "9876543219",
                "batch_id": str(batch.id),
                "monthly_fee_amount": 2000,
                "billing_cycle_day": 5,
                "enrollment_date": "0001-01-01",
            },
            headers={"Authorization": f"Bearer {op_token}"},
        )
        assert r_stu.status_code == 422, (
            f"VULN-003: enrollment_date=0001-01-01 was accepted (HTTP {r_stu.status_code}), enabling dashboard DoS"
        )

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_vuln_014_ilike_wildcards_escaped_in_search() -> None:
    """VULN-014: Literal '%' and '_' in search queries must be escaped before ILIKE matching."""
    admin = _make_user("admin")
    captured_params: list[object] = []

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql and "users.id =" in sql:
            return _FakeResult(value=admin)
        compiled = stmt.compile()
        for val in compiled.params.values():
            if isinstance(val, str):
                captured_params.append(val)
        if "count(" in sql:
            return _FakeResult(value=0)
        return _FakeResult(rows=[])

    _override_session(FakeSession(execute_fn=exec_fn))
    token, _ = create_access_token(
        user_id=admin.id,
        email=admin.email,
        full_name=admin.full_name,
        role="admin",
        institute_id=admin.institute_id,
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/students?search=100%25_off",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200

    app.dependency_overrides.clear()
    assert any(r"100\%\_off" in p for p in captured_params), (
        f"VULN-014: Search wildcards '%'/'_' were not escaped in ILIKE params: {captured_params}"
    )
