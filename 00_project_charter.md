# Project Charter: ClassPulse — Tuition Fee & Attendance Manager
**Version:** 1.0  
**Date:** 2026-12-07  
**Project Owner / Lead:** E.Amarnath  

---

## 1. Problem Statement & Core Goal
* **What problem does this solve?** Small coaching institutes and local tutors rely on paper registers and manual phone calls to track daily student attendance and follow up on overdue monthly fees, causing missed follow-ups and awkward payment collection.
* **Success criteria:** Cut daily attendance marking to under 60 seconds, generate 1-click WhatsApp absent/fee-reminder links with UPI details, eliminate duplicate monthly fee entries, and export monthly collection & attendance reports to Excel/PDF.

## 2. Target Tech Stack & UI Requirements (Non-Negotiable Constraints)
* **Backend:** Python 3.11+ / FastAPI / SQLAlchemy
* **Database:** PostgreSQL
* **Frontend:** React / TypeScript / Tailwind CSS
* **UI / Responsiveness:** Fully responsive, mobile-first UI optimized for both **desktop browsers** (multi-column tables, sidebar navigation, keyboard shortcuts) and **mobile screens** (touch-friendly targets, bottom/collapsible navigation, card-based lists, and 1-tap WhatsApp action buttons).
* **Authentication:** JWT Email/Password (with role-based claims for Admin, Staff/Tutor, and Viewer)
* **Hosting / Storage:** Render or Google Cloud Run + Cloud Storage / local disk for generated PDF fee receipts

## 3. User Roles & Permissions (RBAC)
1. **`admin` (Institute Owner / Principal):** Full access—manage batches, fee structures, staff accounts, approve/void fee receipts, view audit logs, and export financial reports.
2. **`operator` / `staff` (Tutor / Front-Desk Coordinator):** Add/edit student profiles, mark daily attendance, generate WhatsApp alert links, and record fee payments (cannot delete or void confirmed fee receipts).
3. **`viewer` / `auditor` (Accountant / Partner):** Read-only access to dashboards, attendance logs, fee ledgers, and exportable reports.

## 4. Core Modules & Data Entities (Scope In)

* **Module 1: Student & Batch Master**
  * **Key fields:** `Student ID` (Auto-generated), `Full Name`, `Parent Name`, `Parent WhatsApp Number`, `Batch/Class Name` (e.g., Grade 10 Maths - Morning), `Monthly Fee Amount (INR)`, `Billing Cycle Day` (e.g., 5th of every month), `Enrollment Date`, `Status` (`Active` / `Inactive`).
  * **Key actions:** Create student, assign to batch, search/filter by batch or status, edit details, deactivate student.

* **Module 2: Daily Attendance & WhatsApp Alert Generator**
  * **Key fields:** `Attendance ID`, `Date`, `Batch Name`, `Student ID`, `Status` (`Present` / `Absent` / `Late`), `Marked By`, `Alert Sent Flag`.
  * **Key actions:** Bulk-mark attendance per batch (default all to `Present`, toggle `Absent`), prevent duplicate attendance entries for the same student on the same date, generate pre-filled `wa.me` WhatsApp click-to-chat absent alert links for parents.

* **Module 3: Monthly Fee Ledger & Receipt Tracker**
  * **Key fields:** `Receipt No` (Unique), `Student ID`, `Fee Month & Year` (e.g., `2026-12`), `Amount Due`, `Amount Paid`, `Payment Mode` (`UPI` / `Cash` / `Bank Transfer`), `Transaction Ref No`, `Payment Date`, `Status` (`Paid` / `Partial` / `Pending`), `Remarks`.
  * **Key actions:** Record fee payment, prevent duplicate full payment for the same student + fee month, generate downloadable PDF fee receipt, generate pre-filled `wa.me` WhatsApp fee reminder links (including institute UPI ID and pending amount).

* **Module 4: Dashboard & Reports**
  * **Key metrics:** Total Active Students, Today's Attendance % (Present vs. Absent list), Current Month Fee Collected vs. Pending Dues (INR), Overdue Students List (>7 days past billing cycle day), Export Monthly Ledger to Excel/CSV.

## 5. Out of Scope (Strictly Excluded from v1.0)
* **No paid WhatsApp Business API / Meta Cloud webhook automation in v1.0** (use zero-cost `https://wa.me/<number>?text=<encoded_message>` deep links so tutors can trigger messages in 1 click without Meta business verification delays).
* **No online payment gateway integration** (Razorpay/Stripe excluded; tutors record UPI/Cash payments manually).
* **No student or parent login portal** in v1.0 (internal institute staff/admin tool only).
* **No native Android/iOS mobile app** (build as a responsive web app suitable for both desktop and mobile screens).

## 6. Critical Business & Integrity Rules
1. **No Duplicate Student + Parent Phone Combination:** Reject duplicate registrations with the exact same `Full Name` + `Parent WhatsApp Number` to prevent split ledgers.
2. **One Attendance Record per Student per Day:** Enforce a unique database constraint on `(student_id, attendance_date)` so daily counts are never skewed.
3. **Strict Financial Validation & Anti-Duplicate Billing:** `Amount Paid` must be strictly greater than `0` and cannot exceed the remaining balance for that `Fee Month & Year`.
4. **Immutable Confirmed Receipts:** Once a fee receipt is saved as `Paid`, `operator`/`staff` users cannot edit or delete it—only `admin` can void it with a mandatory reason.
5. **Mandatory Audit Trail:** Every create, update, or void action across students, attendance, and fee records must automatically log `created_by`, `updated_by`, and `updated_at` timestamps.