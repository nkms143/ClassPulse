# Changelog

All notable changes to **ClassPulse** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [2.3.0] - 2026-12-19
### Performance & Backend Latency Polish (Track 1)
- **Async DB Connection Pooling (`database.py`, `config.py`):** Configured `create_async_engine` with `pool_size=5`, `max_overflow=5`, `pool_recycle=240`, `pool_pre_ping=True`, `pool_timeout=30`, and `command_timeout=15`. Normalized `sslmode=require` to `ssl=require` for `asyncpg`.
- **Single-Query Auth (`dependencies.py`):** Combined `User` and `Institute` lookups in `get_current_user` into a single `outerjoin` query while preserving `is_active`, `token_version`, `validate_institute_access`, and `require_roles` RBAC checks.
- **Non-Blocking `bcrypt` (`security.py`):** Offloaded `bcrypt` hashing and verification to `asyncio.to_thread` (`hash_password_async` / `verify_password_async`) across `auth_service.py`, `user_service.py`, `super_admin_service.py`, and `seed_service.py`.
- **Non-Blocking Email Alerts (`auth.py`, `auth_service.py`):** Moved outbound SMTP alert dispatch into FastAPI `BackgroundTasks`.

### Operations, Observability & Backups (Track 2)
- **Per-Tenant Request Logging:** Added lightweight FastAPI request logging middleware emitting HTTP method, path, status, duration (`ms`), and safe `institute_id` / `user_id` / `role` tags (zero PII, tokens, or OTPs logged).
- **Structured SMTP Error Handling (`email_service.py`):** Caught SMTP/socket failures and returned HTTP `502` (`EMAIL_DELIVERY_FAILED`) instead of unhandled `500` tracebacks.
- **Aiven Backup Script (`backend/scripts/backup_aiven.ps1`):** Added a Windows PowerShell `pg_dump` script reading `backend/.env.production` (with fallback to `backend/.env`), saving timestamped custom `.dump` files to `backups/` (ignored in `.gitignore`), and pruning snapshots older than 30 days.

### Frontend Onboarding Guidance (Track 3)
- **Dashboard First-Time Setup Checklist (`DashboardPage.tsx`):** Added a dismissible 4-step setup checklist for `admin` accounts (*UPI & Holidays → First Batch → First Student → First Attendance/Fee*) that auto-hides on completion and scopes dismissal in `localStorage` via `classpulse_onboarding_dismissed_${institute_id}`.

### Verification
- **QA Audit (`03_qa_audit_report.json`):** `PASS` — 107/107 backend tests passed; `frontend` Vite/TypeScript build clean (`0` errors).
- **Red-Team Security Audit (`04_pentest_report.json`):** `PASS` — 43/43 security tests passed (including 5 new `test_v23_security.py` checks).

---

## [2.2.0] - 2026-12-18

### Added
- **Dedicated `/archived` View (`ArchivedPage.tsx`):** Separated historical data into two sub-tabs (**Closed Batches** and **Inactive Students**) with read-only access for `viewer` accounts and quick actions to inspect fee history or settle lingering prior-month dues.
- **Dedicated `/help` Quick Guide (`HelpPage.tsx`):** Added a responsive, collapsible workflow guide covering Getting Started, Daily Attendance, Fee Ledger & Receipts, Year-End Rollover Wizard, and Archived Data, along with contextual tip banners on the Rollover Wizard and `/archived` pages.
- **Rollover Fee History Backfill (`0006_v2_2_0_rollover_fee_history`):** Added database migration and open fee history row backfill support.

### Changed
- **Academic Year Calendar Alignment:** Ordered **Holiday / Non-Billing Months** chronologically from **Jun → May** in Institute Settings with full **4-digit year** labels (e.g., `2026`, `2027`).
- **Active-Only Defaults & Context-Aware Dropdowns:**
  - Defaulted **Batches**, **Students**, **Attendance**, and **Fee Ledger** views to **Active** records only.
  - Tightened batch selector dropdowns on **Students**, **Fee Ledger → Monthly Ledger**, and **Reports & Exports** (month-aware active batches).
  - Kept **Fee Ledger → Receipts History** inclusive of archived students and closed batches for auditing and receipt recovery.

### Fixed
- **Batch Rollover Execution:** Resolved SQLAlchemy `InvalidRequestError` during `execute_rollover` and prevented creating empty target batches for unselected mappings.

### Verified & Deployed
- Backend test suite passed (**106 passed**).
- Migrated Aiven PostgreSQL production database (`0005_v2_1_polish` → `0006_v2_2_0_rollover_fee_history`).
- Deployed FastAPI backend to **Google Cloud Run (`asia-south1`)** and React PWA to **Firebase Hosting**.

---

## [2.1.0]

### Changed
- Intermediate operational polish and schema updates (`0005_v2_1_polish`) preparing for Year-End Rollover and Fee History enhancements.

---

## [2.0.0] - Multi-Tenant Commercial SaaS & Cloud Launch

### Added
- **Multi-Tenant Database Schema (`0002_multitenant_v2.py`):**
  - Evolved `institute_settings` → `institutes` with `plan_status`, `trial_ends_at`, and `is_active`.
  - Added `institute_id` foreign keys and composite per-institute unique indexes across all tenant tables.
  - Added `registration_otps` table and `super_admin` role (`institute_id = NULL`).
- **Self-Service Onboarding & Super Admin Portal:**
  - Flow A: Super Admin provisioning for new institutes.
  - Flow B: 2-step self-registration with 6-digit Email OTP verification, 14-day Trial activation, and SMTP delivery.
  - Dedicated `/super-admin` portal displaying privacy-safe institute counts.
  - HTTP `403` lockout banners for `TRIAL_EXPIRED` and `INSTITUTE_SUSPENDED` states.
- **Cloud & PWA Infrastructure:**
  - Configured `vite-plugin-pwa` for installable mobile/desktop usage.
  - Deployed PostgreSQL to **Aiven**, FastAPI backend to **Google Cloud Run (`asia-south1`)**, and React frontend to **Firebase Hosting**.

### Fixed
- Resolved production Content Security Policy (`connect-src`) restrictions and duplicate `/api/v1` base URL path issues in frontend production builds.

---

## [1.0.2] - [1.0.3] - Deep-Testing Polish, Overdue Alerts & Attendance Lock

### Added
- **Prior Overdue Tracking:** Added `Prior Overdue: ₹X` badges, **Pay Older Dues** shortcut, and multi-month arrears summaries inside WhatsApp fee reminders (preserving monthly accounting boundaries).
- **Attendance Auto-Lock (`isRegisterLocked`):** Locked saved attendance registers by default with an explicit **Unlock to Edit** confirmation flow while keeping WhatsApp absent alerts accessible when locked.

### Fixed
- Enforced pre-enrollment date guards on attendance marking.
- Improved date/month formatting consistency and ReportLab PDF table header contrast.

---

## [1.0.0] - [1.0.1] - Initial Single-Tenant Foundation & Audits

### Added
- Core **FastAPI + PostgreSQL + React/TypeScript** architecture (`0001_initial_schema.py`) with 7 normalized tables (`users`, `institute_settings`, `batches`, `students`, `attendance`, `fee_receipts`, `audit_logs`) and 3 global sequences.

### Fixed
- **QA Audit (`QA-001` – `QA-003`):** Added XML escaping in ReportLab PDF exports, pre-validation whitespace stripping on `min_length >= 2` Pydantic schemas, and aligned TypeScript mutation response types.
- **Security Audit:** Enforced `SELECT ... FOR UPDATE` row-level locks on `students` for payment creation and receipt voiding (`VULN-001`), capped monetary decimals at 2 places (`VULN-002`), and verified RBAC, JWT, and IDOR protections.