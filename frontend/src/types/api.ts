// Strictly mirrors 02_system_contract.yaml (v3.2.0)

export type UserRole = 'super_admin' | 'admin' | 'operator' | 'viewer' | 'teacher';
export type InstituteType = 'tuition' | 'school';
export type PlanStatus = 'Trial' | 'Active' | 'Suspended';
export type StudentStatus = 'Active' | 'Inactive';
export type AttendanceStatus = 'Present' | 'Absent' | 'Late';
export type PaymentMode = 'UPI' | 'Cash' | 'Bank Transfer';
export type ReceiptStatus = 'Paid' | 'Partial' | 'Voided';
export type LedgerStatus = 'Paid' | 'Partial' | 'Pending';
export type AuditEntityType =
  | 'user'
  | 'institute'
  | 'institute_settings'
  | 'batch'
  | 'student'
  | 'attendance'
  | 'fee_receipt'
  | 'exam'
  | 'exam_score'
  | 'non_billing_month'
  | 'rollover_run'
  | 'fee_head'
  | 'student_fee_override'
  | 'teacher_class_assignment'
  | 'teacher_fee_head_permission'
  | 'notification';
export type AuditAction =
  | 'CREATE'
  | 'UPDATE'
  | 'DEACTIVATE'
  | 'REACTIVATE'
  | 'BULK_UPSERT'
  | 'ALERT_SENT'
  | 'VOID'
  | 'INSTITUTE_PROVISIONED'
  | 'INSTITUTE_SELF_REGISTERED'
  | 'INSTITUTE_ACTIVATED'
  | 'INSTITUTE_SUSPENDED'
  | 'TRIAL_EXTENDED'
  | 'PASSWORD_RESET'
  | 'TEACHER_FLAGS_UPDATED'
  | 'CLASS_ASSIGNED'
  | 'CLASS_UNASSIGNED'
  | 'FEE_HEAD_PERMISSION_UPDATED'
  | 'OVERRIDE_UPSERTED'
  | 'INSTITUTE_TYPE_UPDATED'
  | 'ROLLOVER_EXECUTED'
  | 'NOTIFICATION_SEND'
  | 'NOTIFICATION_OPTOUT'
  | 'WHATSAPP_CONSENT_UPDATE';
export type ExportFormat = 'xlsx' | 'csv' | 'pdf';

export interface StandardErrorResponse {
  detail: string | Array<{ loc?: (string | number)[]; msg: string; type?: string }>;
  error_code?: string;
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

// API-001 & API-002: Auth
export interface LoginRequest {
  email: string;
  password: string;
}

export interface AuthUser {
  id: string;
  full_name: string;
  email: string;
  role: UserRole;
  institute_id: string | null;
  institute_name?: string | null;
  institute_type?: InstituteType | null;
  allow_multiple_classes?: boolean;
  can_collect_fees?: boolean;
  plan_status?: PlanStatus | null;
  trial_ends_at?: string | null;
  is_active: boolean;
  whatsapp_automation_enabled?: boolean;
  whatsapp_operator_receipt_window_days?: number | null;
  created_at?: string;
  updated_at?: string;
}

export interface LoginResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: AuthUser;
}

// API-003, API-004, API-005: Users
export interface StaffUserItem {
  id: string;
  full_name: string;
  email: string;
  role: UserRole;
  allow_multiple_classes?: boolean;
  can_collect_fees?: boolean;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface CreateUserRequest {
  full_name: string;
  email: string;
  password: string;
  role: UserRole;
  allow_multiple_classes?: boolean;
  can_collect_fees?: boolean;
}

export interface UpdateUserRequest {
  full_name?: string;
  role?: UserRole;
  is_active?: boolean;
  allow_multiple_classes?: boolean;
  can_collect_fees?: boolean;
  password?: string;
}

export interface UserMutationResponse extends StaffUserItem {
  created_by?: string;
  updated_by: string;
}

export interface UserUpdateResponse {
  id: string;
  full_name: string;
  email: string;
  role: UserRole;
  allow_multiple_classes: boolean;
  can_collect_fees: boolean;
  is_active: boolean;
  updated_by: string;
  updated_at: string;
}

// API-006, API-007: Institute Settings
export interface InstituteSettings {
  id: string;
  institute_name: string;
  address: string;
  phone: string;
  upi_id: string;
  updated_by?: string;
  updated_at: string;
}

export interface UpdateInstituteSettingsRequest {
  institute_name: string;
  address: string;
  phone: string;
  upi_id: string;
}

// API-008, API-009, API-010: Batches
export interface BatchItem {
  id: string;
  batch_name: string;
  schedule_description: string | null;
  default_monthly_fee?: number;
  academic_year?: string | null;
  batch_academic_year?: string | null;
  start_date?: string | null;
  is_active: boolean;
  active_student_count: number;
  created_at: string;
  updated_at: string;
}

export interface BatchListResponse {
  items: BatchItem[];
  total: number;
}

export interface CreateBatchRequest {
  batch_name: string;
  schedule_description?: string;
  default_monthly_fee?: number;
  academic_year?: string | null;
}

export interface UpdateBatchRequest {
  batch_name?: string;
  schedule_description?: string;
  default_monthly_fee?: number;
  academic_year?: string | null;
  is_active?: boolean;
}

export interface BatchCreateResponse {
  id: string;
  batch_name: string;
  schedule_description: string | null;
  default_monthly_fee?: number;
  academic_year?: string | null;
  is_active: boolean;
  created_by: string;
  updated_by: string;
  created_at: string;
  updated_at: string;
}

export interface BatchUpdateResponse {
  id: string;
  batch_name: string;
  schedule_description: string | null;
  default_monthly_fee?: number;
  academic_year?: string | null;
  is_active: boolean;
  updated_by: string;
  updated_at: string;
}

// API-011, API-012, API-013, API-014: Students
export type WhatsAppOptInSource =
  | 'admission_form'
  | 'paper_form'
  | 'whatsapp_reply'
  | 'verbal_office';
export type WhatsAppOptOutReason = 'MANUAL_OPTOUT' | 'PROVIDER_OPTOUT' | 'NUMBER_CHANGED';

export interface StudentItem {
  id: string;
  student_code: string;
  full_name: string;
  parent_name: string;
  parent_whatsapp: string;
  batch_id: string;
  batch_name: string;
  batch_academic_year?: string | null;
  monthly_fee_amount: number;
  billing_cycle_day: number;
  date_of_birth?: string | null;
  enrollment_date: string;
  status: StudentStatus;
  whatsapp_opt_in: boolean;
  whatsapp_opt_in_at?: string | null;
  whatsapp_opt_in_by?: string | null;
  whatsapp_opt_in_source?: WhatsAppOptInSource | null;
  whatsapp_opt_in_note?: string | null;
  whatsapp_opt_out_at?: string | null;
  whatsapp_opt_out_reason?: WhatsAppOptOutReason | null;
  created_at: string;
  updated_at: string;
}

export interface StudentDetail extends StudentItem {
  created_by: string;
  updated_by: string;
}

export interface CreateStudentRequest {
  full_name: string;
  parent_name: string;
  parent_whatsapp: string;
  batch_id: string;
  monthly_fee_amount?: number;
  billing_cycle_day: number;
  date_of_birth?: string;
  enrollment_date: string;
  status?: StudentStatus;
  whatsapp_opt_in?: boolean;
  whatsapp_opt_in_source?: WhatsAppOptInSource | null;
  whatsapp_opt_in_note?: string | null;
}

export interface UpdateStudentRequest {
  full_name?: string;
  parent_name?: string;
  parent_whatsapp?: string;
  batch_id?: string;
  monthly_fee_amount?: number;
  billing_cycle_day?: number;
  date_of_birth?: string | null;
  enrollment_date?: string;
  status?: StudentStatus;
  whatsapp_opt_in?: boolean;
  whatsapp_opt_in_source?: WhatsAppOptInSource | null;
  whatsapp_opt_in_note?: string | null;
  confirm_override_provider_optout?: boolean;
}

export interface StudentUpdateResponse {
  id: string;
  student_code: string;
  full_name: string;
  parent_name: string;
  parent_whatsapp: string;
  batch_id: string;
  batch_name: string;
  batch_academic_year?: string | null;
  monthly_fee_amount: number;
  billing_cycle_day: number;
  date_of_birth?: string | null;
  enrollment_date: string;
  status: StudentStatus;
  whatsapp_opt_in: boolean;
  whatsapp_opt_in_at?: string | null;
  whatsapp_opt_in_by?: string | null;
  whatsapp_opt_in_source?: WhatsAppOptInSource | null;
  whatsapp_opt_in_note?: string | null;
  whatsapp_opt_out_at?: string | null;
  whatsapp_opt_out_reason?: WhatsAppOptOutReason | null;
  updated_by: string;
  updated_at: string;
}

// API-015, API-016, API-017, API-018: Attendance
export interface AttendanceSheetStudent {
  student_id: string;
  student_code: string;
  full_name: string;
  parent_name: string;
  parent_whatsapp: string;
  attendance_id: string | null;
  attendance_code: string | null;
  status: AttendanceStatus;
  is_saved: boolean;
  alert_sent: boolean;
}

export interface AttendanceSheetResponse {
  batch_id: string;
  batch_name: string;
  batch_academic_year?: string | null;
  attendance_date: string;
  is_editable: boolean;
  students: AttendanceSheetStudent[];
}

export interface BulkAttendanceRecordInput {
  student_id: string;
  status: AttendanceStatus;
}

export interface BulkAttendanceRequest {
  batch_id: string;
  attendance_date: string;
  records: BulkAttendanceRecordInput[];
}

export interface BulkAttendanceRecordOutput {
  id: string;
  attendance_code: string;
  student_id: string;
  student_code: string;
  full_name: string;
  status: AttendanceStatus;
  alert_sent: boolean;
  marked_by: string;
  updated_at: string;
}

export interface BulkAttendanceResponse {
  batch_id: string;
  attendance_date: string;
  total_processed: number;
  records: BulkAttendanceRecordOutput[];
}

export interface AttendanceLogItem {
  id: string;
  attendance_code: string;
  attendance_date: string;
  batch_id: string;
  batch_name: string;
  batch_academic_year?: string | null;
  student_id: string;
  student_code: string;
  student_name: string;
  parent_whatsapp: string;
  status: AttendanceStatus;
  marked_by: string;
  marked_by_name: string;
  alert_sent: boolean;
  alert_sent_at: string | null;
  updated_at: string;
}

export interface AbsentAlertResponse {
  attendance_id: string;
  alert_sent: boolean;
  alert_sent_at: string;
  whatsapp_url: string;
}

// API-019, API-020, API-021, API-022, API-027: Fees & Receipts
export interface LedgerReceiptSummary {
  id: string;
  receipt_no: string;
  amount_paid: number;
  discount_amount?: number;
  discount_reason?: string | null;
  payment_mode: PaymentMode;
  transaction_ref_no: string | null;
  payment_date: string;
  status: ReceiptStatus;
  void_reason: string | null;
  payment_group_key?: string | null;
  created_at: string;
}

export interface FeeLedgerItem {
  student_id: string;
  student_code: string;
  full_name: string;
  parent_name: string;
  parent_whatsapp: string;
  batch_id: string;
  batch_name: string;
  batch_academic_year?: string | null;
  fee_head_id?: string;
  head_name?: string;
  fee_head_name?: string;
  is_monthly?: boolean;
  fee_month: string;
  academic_year: string | null;
  due_date: string | null;
  is_overdue: boolean;
  amount_due: number;
  total_paid: number;
  total_discount?: number;
  balance_remaining: number;
  ledger_status: LedgerStatus;
  receipts: LedgerReceiptSummary[];
}

export interface FeeLedgerResponse {
  fee_month: string;
  items: FeeLedgerItem[];
  total: number;
  page: number;
  page_size: number;
}

export interface FeeReceiptItem {
  id: string;
  receipt_no: string;
  student_id: string;
  student_code: string;
  student_name: string;
  batch_id: string;
  batch_name: string;
  batch_academic_year?: string | null;
  fee_head_id?: string;
  head_name?: string;
  is_monthly?: boolean;
  fee_month: string;
  payment_group_key?: string | null;
  amount_due: number;
  amount_paid: number;
  discount_amount?: number;
  discount_reason?: string | null;
  payment_mode: PaymentMode;
  transaction_ref_no: string | null;
  payment_date: string;
  status: ReceiptStatus;
  remarks: string | null;
  void_reason: string | null;
  voided_by: string | null;
  voided_at: string | null;
  created_by: string;
  created_at: string;
}

export interface CreateFeeReceiptRequest {
  student_id: string;
  fee_head_id?: string;
  idempotency_key?: string;
  fee_month: string;
  amount_paid: number;
  discount_amount?: number;
  discount_reason?: string;
  payment_mode: PaymentMode;
  transaction_ref_no?: string | null;
  payment_date: string;
  remarks?: string;
}

export interface CreateFeeReceiptResponse {
  id: string;
  receipt_no: string;
  student_id: string;
  student_code: string;
  student_name: string;
  batch_id: string;
  batch_name: string;
  batch_academic_year?: string | null;
  fee_head_id?: string;
  head_name?: string;
  is_monthly?: boolean;
  fee_month: string;
  payment_group_key?: string | null;
  amount_due: number;
  amount_paid: number;
  discount_amount?: number;
  discount_reason?: string | null;
  balance_remaining: number;
  payment_mode: PaymentMode;
  transaction_ref_no: string | null;
  payment_date: string;
  status: 'Paid' | 'Partial';
  remarks: string | null;
  created_by: string;
  updated_by: string;
  created_at: string;
  updated_at: string;
}

export interface BulkFeeReceiptItemRequest {
  fee_head_id: string;
  fee_month: string;
  amount_paid: number;
  discount_amount?: number;
  discount_reason?: string;
}

export interface BulkFeeReceiptCreateRequest {
  student_id: string;
  payment_mode: PaymentMode;
  transaction_ref_no?: string | null;
  payment_date: string;
  remarks?: string;
  idempotency_key: string;
  items: BulkFeeReceiptItemRequest[];
}

export interface BulkFeeReceiptResponse {
  student_id: string;
  payment_group_key?: string | null;
  total_paid: number;
  receipt_count: number;
  receipts: CreateFeeReceiptResponse[];
}

export interface VoidReceiptRequest {
  void_reason: string;
}

export interface VoidReceiptResponse {
  id: string;
  receipt_no: string;
  status: 'Voided';
  void_reason: string;
  voided_by: string;
  voided_at: string;
  updated_by: string;
  updated_at: string;
}

export interface FeeReminderLinkResponse {
  student_id: string;
  student_name: string;
  fee_head_name: string;
  fee_month: string;
  pending_amount: number;
  upi_id: string;
  whatsapp_url: string;
}

// API-028: Dashboard Summary
export interface DashboardPresentStudent {
  student_id: string;
  student_code: string;
  full_name: string;
  batch_name: string;
  batch_academic_year?: string | null;
  status: 'Present' | 'Late';
}

export interface DashboardAbsentStudent {
  attendance_id: string;
  student_id: string;
  student_code: string;
  full_name: string;
  parent_whatsapp: string;
  batch_name: string;
  batch_academic_year?: string | null;
  alert_sent: boolean;
}

export interface DashboardUnmarkedBatch {
  batch_id: string;
  batch_name: string;
  batch_academic_year?: string | null;
  active_student_count: number;
}

export interface DashboardCollectedByHeadItem {
  fee_head_id: string;
  head_name: string;
  is_monthly: boolean;
  total_collected: number;
}

export interface DashboardOverdueStudent {
  student_id: string;
  student_code: string;
  full_name: string;
  parent_name: string;
  parent_whatsapp: string;
  batch_id: string;
  batch_name: string;
  batch_academic_year?: string | null;
  fee_head_id?: string | null;
  head_name?: string;
  fee_head_name?: string;
  is_monthly?: boolean;
  fee_month: string;
  academic_year: string | null;
  due_date: string | null;
  days_overdue: number;
  amount_due: number;
  amount_paid: number;
  discount_amount?: number;
  balance_remaining: number;
  whatsapp_reminder_url: string | null;
}

export interface DashboardSummaryResponse {
  total_active_students: number;
  today_date: string;
  today_attendance: {
    present_count: number;
    late_count: number;
    absent_count: number;
    total_marked: number;
    attendance_percentage: number;
    present_or_late_students: DashboardPresentStudent[];
    absent_students: DashboardAbsentStudent[];
    unmarked_batches: DashboardUnmarkedBatch[];
  };
  current_month_fees: {
    fee_month: string;
    total_collected: number;
    total_discount?: number;
    total_pending: number;
    collection_percentage: number;
    collected_by_head?: DashboardCollectedByHeadItem[];
  };
  overdue_students: DashboardOverdueStudent[];
  institute_upi_id?: string | null;
  overdue_amount?: number;
  all_time_pending_amount?: number;
}

// API-031: Audit Logs
export interface AuditLogItem {
  id: string;
  actor_user_id: string;
  actor_name: string;
  actor_role: UserRole;
  entity_type: AuditEntityType;
  entity_id: string;
  entity_label?: string | null;
  action: AuditAction;
  reason: string | null;
  metadata_json: Record<string, unknown>;
  created_at: string;
}

// API-032: Health
export interface HealthResponse {
  status: string;
  database: string;
}

// API-033 & API-034: Flow B Self-Service Institute Registration
export interface SendInstituteOtpRequest {
  email: string;
}

export interface SendInstituteOtpResponse {
  message: string;
  email: string;
  expires_in_seconds: number;
  cooldown_seconds: number;
}

export interface VerifyInstituteRegistrationRequest {
  email: string;
  otp: string;
  institute_name: string;
  address: string;
  phone: string;
  upi_id: string;
  full_name: string;
  password: string;
}

export interface VerifyInstituteRegistrationResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  institute: {
    id: string;
    institute_name: string;
    plan_status: 'Trial';
    trial_ends_at: string;
    is_active: boolean;
  };
  user: AuthUser;
}

// API-035, API-036, API-037, API-038: Super Admin Portal
export interface SuperAdminInstituteItem {
  id: string;
  institute_name: string;
  institute_type: InstituteType;
  phone: string;
  whatsapp_contact_url: string;
  plan_status: PlanStatus;
  trial_ends_at: string | null;
  is_active: boolean;
  active_student_count: number;
  staff_user_count: number;
  total_receipt_count: number;
  created_at: string;
  updated_at: string;
}

export interface SuperAdminCreateInstituteRequest {
  institute_name: string;
  address: string;
  phone: string;
  upi_id: string;
  plan_status: 'Active' | 'Trial';
  trial_days?: number;
  admin_full_name: string;
  admin_email: string;
  admin_password: string;
}

export interface SuperAdminCreateInstituteResponse {
  institute: {
    id: string;
    institute_name: string;
    address: string;
    phone: string;
    upi_id: string;
    plan_status: 'Active' | 'Trial';
    trial_ends_at: string | null;
    is_active: boolean;
    created_at: string;
  };
  admin_user: AuthUser;
}

export interface SuperAdminUpdateStatusRequest {
  plan_status: PlanStatus;
  is_active: boolean;
  reason?: string;
}

export interface SuperAdminUpdateStatusResponse {
  id: string;
  institute_name: string;
  plan_status: PlanStatus;
  trial_ends_at: string | null;
  is_active: boolean;
  updated_by: string;
  updated_at: string;
}

export interface SuperAdminExtendTrialRequest {
  extend_days: number;
  reason?: string;
}

export interface SuperAdminExtendTrialResponse {
  id: string;
  institute_name: string;
  plan_status: 'Trial';
  trial_ends_at: string;
  is_active: boolean;
  updated_by: string;
  updated_at: string;
}

// API-040 & API-041: Forgot Password
export interface ForgotPasswordSendOtpRequest {
  email: string;
}

export interface ForgotPasswordSendOtpResponse {
  message: string;
}

export interface ForgotPasswordResetRequest {
  email: string;
  otp: string;
  new_password: string;
}

export interface ForgotPasswordResetResponse {
  message: string;
}

// API-039: Prior Dues
export interface PriorDueStudentItem {
  student_id: string;
  student_code: string;
  full_name: string;
  batch_id: string;
  batch_name: string;
  batch_academic_year?: string | null;
  prior_due_amount: number;
  overdue_months: string[];
}

export interface PriorDuesResponse {
  before_month: string;
  total_prior_due_amount: number;
  total_students_with_prior_dues: number;
  items: PriorDueStudentItem[];
}

// API-042: Student Birthdays
export interface StudentBirthdayItem {
  student_id: string;
  student_code: string;
  full_name: string;
  parent_name: string;
  parent_whatsapp: string;
  batch_id: string;
  batch_name: string;
  batch_academic_year?: string | null;
  date_of_birth: string;
  birthday_date: string;
  turns_age: number;
  last_sent_at?: string | null;
}

export interface StudentBirthdaysResponse {
  today_date: string;
  days_ahead: number;
  items: StudentBirthdayItem[];
}

// API-043: WhatsApp Message Recipients
export interface MessageRecipientItem {
  student_id: string;
  student_code: string;
  full_name: string;
  parent_name: string;
  parent_whatsapp: string;
  batch_id: string;
  batch_name: string;
  batch_academic_year?: string | null;
  status: StudentStatus;
  last_sent_at?: string | null;
}

export interface MessageRecipientsResponse {
  items: MessageRecipientItem[];
  total: number;
}

export interface MessageLogSentRequest {
  student_id: string;
  message_type: string;
  context_key: string;
}

export interface MessageLogSentResponse {
  id: string;
  student_id: string;
  message_type: string;
  context_key: string;
  sent_by: string;
  sent_at: string;
}

// API-044..048: Exams & Test Marks
export interface ExamItem {
  id: string;
  batch_id: string;
  batch_name: string;
  batch_academic_year?: string | null;
  exam_name: string;
  exam_date: string;
  max_marks: number;
  scored_count: number;
  created_at: string;
  updated_at: string;
}

export interface CreateExamRequest {
  batch_id: string;
  exam_name: string;
  exam_date: string;
  max_marks: number;
}

export interface CreateExamResponse {
  id: string;
  batch_id: string;
  batch_name: string;
  batch_academic_year?: string | null;
  exam_name: string;
  exam_date: string;
  max_marks: number;
  created_by: string;
  updated_by: string;
  created_at: string;
  updated_at: string;
}

export interface ExamScoreItem {
  id: string | null;
  student_id: string;
  student_code: string;
  student_name: string;
  parent_whatsapp: string;
  marks_obtained: number | null;
  is_absent: boolean;
  remarks: string | null;
  alert_sent: boolean;
  alert_sent_at: string | null;
  attendance_status?: AttendanceStatus | null;
  updated_at: string | null;
}

export interface ExamScoresResponse {
  exam: {
    id: string;
    batch_id: string;
    batch_name: string;
    batch_academic_year?: string | null;
    exam_name: string;
    exam_date: string;
    max_marks: number;
  };
  items: ExamScoreItem[];
}

export interface BulkExamScoreInput {
  student_id: string;
  marks_obtained: number;
  is_absent?: boolean;
  remarks?: string;
}

export interface BulkExamScoresRequest {
  scores: BulkExamScoreInput[];
}

export interface BulkExamScoreOutput {
  id: string;
  student_id: string;
  marks_obtained: number;
  is_absent: boolean;
  remarks: string | null;
  alert_sent: boolean;
  alert_sent_at: string | null;
  updated_at: string;
}

export interface BulkExamScoresResponse {
  exam_id: string;
  updated_count: number;
  items: BulkExamScoreOutput[];
}

export interface ExamScoreAlertResponse {
  exam_id: string;
  student_id: string;
  alert_sent: boolean;
  alert_sent_at: string;
  whatsapp_url: string;
}

// API-050: Student Fee History Timeline
export interface StudentFeeHistoryItem {
  id: string;
  student_id: string;
  batch_id: string;
  batch_name: string;
  batch_academic_year?: string | null;
  monthly_fee_amount: number;
  effective_from: string;
  effective_to: string | null;
  reason: string | null;
  created_by: string;
  created_at: string;
}

export interface StudentFeeHistoryResponse {
  student_id: string;
  items: StudentFeeHistoryItem[];
}

// API-051 & API-052: Non-Billing Months
export interface NonBillingMonthItem {
  id: string;
  batch_id: string | null;
  batch_name: string | null;
  academic_year: string;
  fee_month: string;
  created_by: string;
  created_at: string;
}

export interface NonBillingMonthsResponse {
  items: NonBillingMonthItem[];
}

export interface UpdateNonBillingMonthsRequest {
  academic_year: string;
  batch_id?: string | null;
  fee_months: string[];
}

export interface UpdateNonBillingMonthsResponse {
  academic_year: string;
  batch_id: string | null;
  fee_months: string[];
  updated_count: number;
}

// API-053 & API-054: Academic Year Rollover / Promote Wizard
export type RolloverStudentActionType = 'promote' | 'retain' | 'graduate' | 'dropout';

export interface RolloverBatchMappingInput {
  from_batch_id: string;
  to_batch_id?: string | null;
  new_batch_name?: string;
  new_default_monthly_fee?: number;
  archive_source_batch?: boolean;
}

export interface RolloverStudentActionInput {
  student_id: string;
  action: RolloverStudentActionType;
  to_batch_id?: string | null;
  new_monthly_fee_amount?: number;
  reason?: string;
}

export interface RolloverPreviewRequest {
  from_academic_year: string;
  to_academic_year: string;
  first_billable_month: string;
  pro_rata_amount?: number;
  batch_mappings: RolloverBatchMappingInput[];
  student_actions: RolloverStudentActionInput[];
}

export interface RolloverPreviewResponse {
  from_academic_year: string;
  to_academic_year: string;
  first_billable_month: string;
  summary: {
    promote_count: number;
    retain_count: number;
    graduate_count: number;
    dropout_count: number;
    total_students: number;
  };
  fee_changes: Array<{
    student_id: string;
    student_code: string;
    full_name: string;
    from_fee: number;
    to_fee: number | null;
    action: RolloverStudentActionType;
  }>;
  carried_unpaid_balances: Array<{
    student_id: string;
    student_code: string;
    full_name: string;
    unpaid_amount: number;
    overdue_months: string[];
  }>;
  batches_to_archive: Array<{
    batch_id: string;
    batch_name: string;
  }>;
}

export interface RolloverExecuteRequest extends RolloverPreviewRequest {
  idempotency_key: string;
  copy_teachers?: boolean;
}

export interface RolloverExecuteResponse {
  run: {
    id: string;
    institute_id: string;
    from_academic_year: string;
    to_academic_year: string;
    idempotency_key: string;
    status: 'completed' | 'running' | 'failed';
    created_by: string;
    created_at: string;
    completed_at: string | null;
  };
  promotion_summary: {
    promote_count: number;
    retain_count: number;
    graduate_count: number;
    dropout_count: number;
    total_processed: number;
  };
}

// API-055: Super Admin Institute Mode Switch
export interface UpdateInstituteTypeRequest {
  institute_type: InstituteType;
}

export interface UpdateInstituteTypeResponse {
  id: string;
  institute_name: string;
  institute_type: InstituteType;
  updated_by: string;
  updated_at: string;
}

// API-056..058: Configurable Fee Heads
export interface FeeHead {
  id: string;
  head_name: string;
  default_amount: number;
  is_monthly: boolean;
  is_system_default: boolean;
  is_active: boolean;
  created_by?: string;
  updated_by?: string;
  created_at: string;
  updated_at: string;
}

export interface FeeHeadsListResponse {
  items: FeeHead[];
}

export interface CreateFeeHeadRequest {
  head_name: string;
  default_amount: number;
  is_monthly?: boolean;
}

export interface UpdateFeeHeadRequest {
  head_name?: string;
  default_amount?: number;
  is_active?: boolean;
}

// API-059..061: Opt-In Student Fee Overrides
export interface StudentFeeOverride {
  id: string;
  student_id: string;
  fee_head_id: string;
  head_name?: string;
  is_enrolled: boolean;
  amount: number;
  effective_from: string;
  created_by?: string;
  updated_by?: string;
  created_at?: string;
  updated_at?: string;
}

export interface StudentFeeOverridesListResponse {
  items: StudentFeeOverride[];
}

export interface CreateStudentFeeOverrideRequest {
  student_id: string;
  fee_head_id: string;
  is_enrolled?: boolean;
  amount?: number;
  effective_from: string;
}

export interface UpdateStudentFeeOverrideRequest {
  is_enrolled?: boolean;
  amount?: number;
}

// API-062..063: Teacher Class Assignments
export interface TeacherClassAssignment {
  id: string;
  batch_id: string;
  batch_name: string;
  batch_academic_year?: string | null;
  is_primary: boolean;
  is_active?: boolean;
  created_at?: string;
}

export interface TeacherClassesResponse {
  user_id: string;
  allow_multiple_classes: boolean;
  items: TeacherClassAssignment[];
}

export interface TeacherClassAssignmentInput {
  batch_id: string;
  is_primary?: boolean;
}

export interface ReplaceTeacherClassesRequest {
  assignments: TeacherClassAssignmentInput[];
}

export interface ReplaceTeacherClassesResponse {
  user_id: string;
  items: TeacherClassAssignment[];
}

// API-064..065: Teacher Fee Head Permissions
export interface TeacherFeeHeadPermission {
  id: string;
  fee_head_id: string;
  head_name: string;
  is_monthly: boolean;
  is_active: boolean;
}

export interface TeacherFeeHeadPermissionsResponse {
  user_id: string;
  can_collect_fees: boolean;
  items: TeacherFeeHeadPermission[];
}

export interface ReplaceTeacherFeeHeadPermissionsRequest {
  fee_head_ids: string[];
}

export interface ReplaceTeacherFeeHeadPermissionsResponse {
  user_id: string;
  fee_head_ids: string[];
}

// API-066: End-of-Day Handover Summary
export interface HandoverSummaryResponse {
  date: string;
  teacher_id: string | null;
  total_collected: number;
  receipt_count: number;
  by_payment_mode: {
    cash: number;
    upi: number;
    bank_transfer: number;
  };
}

// API-067: Teacher Dashboard
export interface TeacherAssignedClassSummary {
  batch_id: string;
  batch_name: string;
  batch_academic_year?: string | null;
  is_primary: boolean;
  active_student_count: number;
  today_present_count: number;
  today_late_count: number;
  today_absent_count: number;
  today_marked_count: number;
}

export interface TeacherDashboardResponse {
  institute_type: InstituteType;
  can_collect_fees: boolean;
  today_date: string;
  assigned_classes: TeacherAssignedClassSummary[];
  handover_summary?: HandoverSummaryResponse;
}

// API-068: Teacher Students
export interface TeacherPermittedFeeBalance {
  fee_head_id: string;
  head_name: string;
  fee_month: string;
  payment_group_key?: string | null;
  amount_due: number;
  amount_paid: number;
  balance_remaining: number;
}

export interface TeacherStudentItem {
  id: string;
  student_code: string;
  full_name: string;
  parent_name: string;
  parent_whatsapp: string;
  batch_id: string;
  batch_name: string;
  batch_academic_year?: string | null;
  status: StudentStatus;
  permitted_fee_balances?: TeacherPermittedFeeBalance[];
}

export interface TeacherStudentResponse {
  items: TeacherStudentItem[];
  total: number;
}

// API-071..078: Automated MSG91 WhatsApp Notifications & Bulk Consent
export type NotificationTemplateType = 'absent_inform' | 'marks_secured' | 'fee_receipt';
export type NotificationStatus = 'queued' | 'sent' | 'delivered' | 'read' | 'failed';

export interface WhatsAppAbsentSendRequest {
  attendance_id: string;
  idempotency_key: string;
  confirm_resend_manual?: boolean;
}

export interface WhatsAppAbsentSendResponse {
  notification_id: string;
  attendance_id: string;
  student_id: string;
  status: 'sent' | 'failed';
  provider_message_id: string | null;
  recipient_last4: string;
  error_code: string | null;
}

export interface WhatsAppAbsentBatchSendRequest {
  batch_id: string;
  idempotency_key: string;
  student_ids?: string[] | null;
  confirm_resend_manual?: boolean;
}

export interface WhatsAppAbsentBatchResultItem {
  student_id: string;
  student_code: string;
  status: 'sent' | 'skipped' | 'failed';
  reason: string | null;
  notification_id: string | null;
}

export interface WhatsAppAbsentBatchSendResponse {
  total_eligible: number;
  sent_count: number;
  skipped_count: number;
  failed_count: number;
  remaining_count: number;
  circuit_breaker_tripped: boolean;
  results: WhatsAppAbsentBatchResultItem[];
}

export interface WhatsAppMarksSendRequest {
  exam_id: string;
  student_id: string;
  idempotency_key: string;
  include_attendance_absent?: boolean;
  confirm_resend_manual?: boolean;
}

export interface WhatsAppMarksSendResponse {
  notification_id: string;
  exam_id: string;
  student_id: string;
  version: number;
  status: 'sent' | 'failed';
  provider_message_id: string | null;
  recipient_last4: string;
  error_code: string | null;
}

export interface WhatsAppMarksBatchSendRequest {
  exam_id: string;
  idempotency_key: string;
  student_ids?: string[] | null;
  include_attendance_absent?: boolean;
  confirm_resend_manual?: boolean;
  retry_failed_only?: boolean;
}

export interface WhatsAppMarksBatchResultItem {
  student_id: string;
  student_code: string;
  status: 'sent' | 'skipped' | 'failed';
  reason: string | null;
  notification_id: string | null;
}

export interface WhatsAppMarksBatchSendResponse {
  total_eligible: number;
  sent_count: number;
  skipped_count: number;
  failed_count: number;
  remaining_count: number;
  circuit_breaker_tripped: boolean;
  results: WhatsAppMarksBatchResultItem[];
}

export interface WhatsAppFeeReceiptSendRequest {
  receipt_id?: string | null;
  payment_group_key?: string | null;
  idempotency_key: string;
}

export interface WhatsAppFeeReceiptSendResponse {
  notification_id: string;
  receipt_id: string | null;
  payment_group_key: string | null;
  excluded_voided_count: number;
  status: 'sent' | 'failed';
  provider_message_id: string | null;
  recipient_last4: string;
  error_code: string | null;
}

export interface NotificationLogListItem {
  id: string;
  student_id: string;
  attendance_id: string | null;
  exam_id: string | null;
  receipt_id: string | null;
  payment_group_key: string | null;
  template_type: NotificationTemplateType;
  template_name: string;
  context_key: string;
  version: number;
  recipient_last4: string;
  status: NotificationStatus;
  error_code: string | null;
  error_message: string | null;
  queued_at: string;
  sent_at: string | null;
  delivered_at: string | null;
  read_at: string | null;
  failed_at: string | null;
  created_at: string;
}

export interface NotificationLogListResponse {
  items: NotificationLogListItem[];
  total: number;
  page: number;
  page_size: number;
}

export interface BulkWhatsAppConsentRequest {
  batch_id: string;
  student_ids?: string[] | null;
  consent_source: WhatsAppOptInSource;
  consent_note: string;
  confirmed: boolean;
}

export interface BulkWhatsAppConsentResponse {
  batch_id: string;
  updated_count: number;
  skipped_provider_optout_count: number;
  already_opted_in_count: number;
}

export interface ExamNotificationByStatus {
  queued: number;
  sent: number;
  delivered: number;
  read: number;
  failed: number;
}

export interface WhatsAppExamSummaryResponse {
  exam_id: string;
  is_completed: boolean;
  pending_score_count: number;
  total_students: number;
  sent_count: number;
  failed_count: number;
  skipped_count: number;
  last_sent_at: string | null;
  by_status: ExamNotificationByStatus;
}
