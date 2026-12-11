# Change Request: v2.0.0 — Commercial Multi-Tenant SaaS Architecture
**Base Version:** v1.0.4 (ClassPulse)
**Baseline References:** `00_project_charter.md`, `01_requirements.json`, `02_system_contract.yaml`, and existing `backend/app/models/`
**Author:** E.Amarnath

## 1. Schema Preservation Guarantee (Zero Accidental Column Drift)
* **Preserve All Existing Tables & Columns:** Every existing column, data type, and constraint in `users`, `batches`, `students`, `attendance`, `fee_receipts`, and `audit_logs` (as defined in `02_system_contract.yaml` and `backend/app/models/`) MUST remain intact. Do NOT drop, rename, or alter existing columns except where explicitly listed below.
* **Evolve `institute_settings` -> `institutes`:**
  * Preserve all existing columns (`id`, `institute_name`, `address`, `phone`, `upi_id`, `created_by`, `updated_by`, `created_at`, `updated_at`, plus any existing default billing/settings columns in `backend/app/models/institute_settings.py`).
  * Remove the single-row `singleton_key = 'default'` column/constraint.
  * Add ONLY three SaaS lifecycle columns: `plan_status` (`VARCHAR(20) NOT NULL DEFAULT 'Trial'`, check `IN ('Trial', 'Active', 'Suspended')`), `trial_ends_at` (`TIMESTAMPTZ NULL`), and `is_active` (`BOOLEAN NOT NULL DEFAULT TRUE`).
* **Add Tenant Foreign Key (`institute_id`):**
  * Add `institute_id` (`UUID NOT NULL REFERENCES institutes(id) ON DELETE RESTRICT`) to `batches`, `students`, `attendance`, `fee_receipts`, and `audit_logs`.
  * Add `institute_id` (`UUID NULL REFERENCES institutes(id) ON DELETE RESTRICT`) to `users` (`NULL` permitted ONLY when `role = 'super_admin'`, enforced via `CHECK ((role = 'super_admin' AND institute_id IS NULL) OR (role IN ('admin', 'operator', 'viewer') AND institute_id IS NOT NULL))`).
* **Add `registration_otps` Table (for Flow B Email Verification):**
  * Single purpose table (`id`, `email`, `otp_hash`, `attempt_count`, `expires_at`, `verified_at`, `created_at`) so unverified signup attempts never pollute `users` or `institutes`.

## 2. Commercial SaaS Functional Scope
* **Platform Super Admin (`super_admin`):**
  * Seeded from `SUPER_ADMIN_EMAIL` / `SUPER_ADMIN_PASSWORD` in `.env` (`role = 'super_admin'`, `institute_id IS NULL`).
  * `/super-admin` dashboard lists enrolled institutes with **privacy-safe aggregated counts only** (active student count, staff user count, total receipt count, `plan_status`, `trial_ends_at`, `is_active`), controls to activate/suspend or extend trials, and a one-click `https://wa.me/91<phone>` owner contact link.
* **Dual Institute Onboarding (Flow A & Flow B):**
  * **Flow A (Super-Admin Assisted):** `super_admin` creates an `institutes` row (`plan_status = 'Active'` or `'Trial'`) + initial `admin` user in one atomic transaction.
  * **Flow B (Self-Service Registration with 6-Digit Email OTP):** Public `/register-institute` flow sends a 6-digit Email OTP (10-minute expiry, max 5 verification attempts), verifies email ownership, atomically creates the `institutes` row on an **Instant 14-Day Free Trial** (`plan_status = 'Trial'`, `trial_ends_at = NOW() + INTERVAL '14 days'`) + initial `admin` user, and sends an instant alert email to `SUPER_ADMIN_EMAIL`.
* **Subscription & Trial Expiry Lockout:**
  * Block login and protected API requests for institute users (`admin`, `operator`, `viewer`) with HTTP `403` when `institutes.is_active == FALSE`, `plan_status == 'Suspended'`, or (`plan_status == 'Trial'` and `trial_ends_at < NOW()`).
* **Per-Institute Uniqueness & Global Sequences:**
  * Replace global unique indexes on `batches` and `students` with composite per-institute unique indexes: `(institute_id, normalized_batch_name)` and `(institute_id, normalized_full_name, parent_whatsapp)`.
  * Keep `student_code_seq`, `attendance_code_seq`, and `receipt_no_seq` globally unique across the platform.

## 3. Non-Regression Rules
* Derive `institute_id` strictly from the authenticated user's PostgreSQL row—never accept `institute_id` from client headers, query params, or request bodies.
* Super Admin endpoints must never return individual student PII, parent WhatsApp numbers, or receipt line items.
* Preserve all v1.0.4 features: enrollment-date attendance guards, saved attendance auto-lock/unlock, partial fee receipts, admin-only receipt voiding with `VOID` watermark, prior-overdue badges, and WhatsApp `wa.me` deep links.