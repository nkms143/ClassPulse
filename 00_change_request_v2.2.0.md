# ClassPulse — Change Request v2.2.0
**Status:** APPROVED & LOCKED (Owner: E.Amarnath)
**Baseline:** v2.1.0 (Live, at least one real institute enrolled)
**Target Production Date:** Mid-February 2027 (buffer before March 2027 year-end)

## 1. Hard Constraints (Non-Negotiable)
- **Additive only:** No destructive migrations, no renaming or dropping live columns.
- **Never** run `ALTER SEQUENCE student_code_seq RESTART WITH 1`.
- **Never delete** archived batches, inactive students, receipts, or audit logs.
- **Tenant isolation:** Ignore client-supplied `institute_id`; always filter by `current_user.institute_id`.
- **Lock order:** Take `SELECT ... FROM students ... FOR UPDATE` before modifying `fee_receipts` or `student_fee_history`.
- **Money & Timezone:** `NUMERIC(10,2)`, INR, `Asia/Kolkata`.
- Existing `'tuition'` institutes must keep identical fee totals, receipts, PDFs, and permissions.

## 2. Locked Release Order
- **v2.2.0 (This Release):** `institutes.institute_type` + `institutes.features` (schema only, no UI toggle yet), `batches.academic_year/start_date/end_date`, `student_fee_history` (month-granular + backfill), `non_billing_months`, chunked/idempotent Rollover Wizard & API, and `QA-005` contract sync.
- **v2.3.0 (Next):** `teacher` role, `teacher_batch_assignments`, `BatchScope`, Teacher Dashboard, and per-institute serial counters (`serial_mode` + `institute_counters`).
- **v2.4.0 (Gated on Pilot School):** School Fee Engine (`fee_heads`, `fee_schedules`, `student_fee_dues`, `fee_receipt_allocations`).

## 3. Locked v2.2.0 Work Items & Decisions
1. **WI-1 — `batches` Academic Year & Dates**
   - Add `academic_year VARCHAR(7)` (`^[0-9]{4}-[0-9]{2}$`), `start_date DATE`, `end_date DATE` (`end_date >= start_date`).
   - Backfill existing batches with `academic_year = '2026-27'`.
   - Replace batch uniqueness with `(institute_id, normalized_batch_name, academic_year)` (create new index before dropping old).
2. **WI-2 — `student_fee_history` (Month-Granular Resolution)**
   - Fee month `M` resolves at the rate in effect on the **1st day of `M`**.
   - API accepts `effective_from` on the 1st of a month and `effective_to` on the last day of a month (or `NULL`).
   - Mid-month reopenings (e.g., late June) are handled via a one-time pro-rata override on that month's due, never a mid-month history date.
   - Enforce `EXCLUDE USING gist (student_id WITH =, daterange(effective_from, effective_to, '[]') WITH &&)` (via `btree_gist`) and partial unique index on `(student_id) WHERE effective_to IS NULL`.
   - Backfill one row per existing student from the 1st of `enrollment_date` month.
   - Keep `students.monthly_fee_amount` synced with the open row inside the same student-locked transaction.
3. **WI-3 — `non_billing_months` (Holiday Calendar)**
   - Add `non_billing_months` (`institute_id`, `batch_id NULL`, `academic_year`, `fee_month`, `UNIQUE NULLS NOT DISTINCT (institute_id, batch_id, fee_month)`).
   - Overdue checks, dashboard counts, WhatsApp reminders, and Rollover Wizard must skip non-billing months.
   - Conservative June default: Rollover Wizard asks admin for `first_billable_month` (plus optional pro-rata amount); skip until chosen month.
4. **WI-4 — Rollover Wizard & API (`rollover_runs`, `student_promotions`)**
   - Supports dry-run preview, chunked per-batch transactions, deterministic sorted `student_id` `FOR UPDATE` locks, and `idempotency_key`.
   - Unpaid prior-year balances stay attached to the old year and old rate.
   - Archive old batches ending with 0 active students.
   - Simple service-layer guard making closed academic years read-only (admin override audited).
5. **WI-7 (Schema Only) — `institutes.institute_type` & `institutes.features`**
   - Add `institute_type VARCHAR(20) NOT NULL DEFAULT 'tuition' CHECK (institute_type IN ('tuition', 'school'))` and `features JSONB NOT NULL DEFAULT '{}'`.
6. **QA-005 Doc Sync**
   - Sync `message_logs`, `POST /api/v1/messages/log-sent`, `last_sent_at`, and `attendance_status` into `02_system_contract.yaml`.