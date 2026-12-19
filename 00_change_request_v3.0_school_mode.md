# Change Request: v3.0.0 — School Mode & Class Teacher / Supervisor RBAC
**Base Version:** v2.3.0 (ClassPulse)
**Author:** E.Amarnath

## 1. Institution Mode (`tuition` | `school`)
- Reuse existing `institute_type` (`VARCHAR(20) NOT NULL DEFAULT 'tuition'`, check `IN ('tuition', 'school')`) on `institutes`.
- **Tuition Mode (`tuition`):** Preserves existing single-fee-head (`Tuition Fee`) workflow and Batch terminology.
- **School Mode (`school`):** Unlocks Classes & Sections terminology and multiple configurable Fee Heads (e.g., Tuition, Exam, Bus/Transport, Lab, Admission/Donation).
  - Monthly non-Tuition heads (`is_monthly = TRUE`, `is_system_default = FALSE`, e.g., Bus/Transport) are opt-in per student via `student_fee_overrides` (`id`, `institute_id`, `student_id`, `fee_head_id`, `is_enrolled BOOLEAN NOT NULL DEFAULT TRUE`, `amount NOT NULL CHECK (amount > 0)`, `effective_from`, `created_by`, `updated_by`, `created_at`, `updated_at`), prefilled from `fee_heads.default_amount` on assignment (updating `fee_heads.default_amount` only pre-fills new assignments).
  - Non-monthly heads (`is_monthly = FALSE`, e.g., Exam, Lab, Admission/Donation) are pay-on-demand only (`POST /api/v1/fees/receipts` requires a client-generated `idempotency_key` for `is_monthly = FALSE`).

## 2. Class Teacher / Class Supervisor Role (`teacher`)
- Extend canonical roles to include `'teacher'` (UI label: **Class Teacher** in School Mode, **Class Supervisor** in Tuition Mode).
- Add `allow_multiple_classes` (`BOOLEAN NOT NULL DEFAULT FALSE`) and `can_collect_fees` (`BOOLEAN NOT NULL DEFAULT FALSE`) to `users`.
- Add many-to-many join table `teacher_class_assignments` (`id`, `institute_id`, `user_id`, `batch_id`, `is_primary`, `created_by`, `updated_by`, `created_at`, `updated_at`).
  - `allow_multiple_classes` acts as a maximum cap: when `FALSE`, Admin assigns **0 or 1** class/section (`>= 2` rejected); when `TRUE`, Admin may assign **any count (`0`, `1`, or `2+`)** of classes/sections.
- **Server-Side Isolation:** All FastAPI endpoints for `teacher` strictly filter students, attendance, and permitted fee actions by `teacher_class_assignments.batch_id` and `institute_id`.

## 3. Teacher Dashboard & Fee Head Restrictions
- **Default (`can_collect_fees = FALSE`):** Teacher sees only their assigned class(es), student headcount, today's attendance snapshot, and WhatsApp absent alerts. Zero fee amounts, pending dues, or revenue totals are returned by the API.
- **When `can_collect_fees = TRUE`:**
  - Add `teacher_fee_head_permissions` (`id`, `institute_id`, `user_id`, `fee_head_id`, `created_at`) so Admin selects **specific fee heads** the teacher can collect.
  - In **Tuition Mode**, only the single `Tuition Fee` head exists.
  - Every receipt recorded by a `teacher` reuses existing `fee_receipts.created_by = current_user.id` (no separate `collected_by` column).
  - **Immutable Receipts:** Teachers can never edit, delete, or void receipts (`admin` only).
- **End-of-Day Handover Summary:** Visible to the teacher **only if `can_collect_fees = TRUE`** (*"Collected by Me Today"* total split across `Cash / UPI / Bank Transfer`), with a corresponding *"Collected by Teacher"* filter for `admin`.

## 4. Non-Regression Rules
- All existing `v2.3.0` Tuition Mode institutes default to `institute_type = 'tuition'` with zero data loss and all existing `admin`, `operator`, `viewer`, and `super_admin` behaviors preserved.
- Billing / tiered plan limits remain deferred until post-`v3.0.0`.