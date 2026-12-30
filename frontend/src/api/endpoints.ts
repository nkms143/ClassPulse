import { apiRequest, downloadBlob, downloadBlobPost, fetchBlob } from './client';
import type {
  AbsentAlertResponse,
  AttendanceLogItem,
  AttendanceSheetResponse,
  AttendanceStatus,
  AuditAction,
  AuditEntityType,
  AuditLogItem,
  AuthUser,
  BatchCreateResponse,
  BatchListResponse,
  BatchUpdateResponse,
  BulkAttendanceRequest,
  BulkFeeReceiptCreateRequest,
  BulkFeeReceiptResponse,
  BulkAttendanceResponse,
  BulkExamScoresRequest,
  BulkExamScoresResponse,
  BulkWhatsAppConsentRequest,
  BulkWhatsAppConsentResponse,
  CreateBatchRequest,
  CreateExamRequest,
  CreateExamResponse,
  CreateFeeHeadRequest,
  CreateFeeReceiptRequest,
  CreateFeeReceiptResponse,
  CreateStudentFeeOverrideRequest,
  CreateStudentRequest,
  CreateUserRequest,
  DashboardSummaryResponse,
  ExamItem,
  ExamScoreAlertResponse,
  ExamScoresResponse,
  ExportFormat,
  FeeHead,
  FeeHeadsListResponse,
  FeeLedgerResponse,
  FeeReceiptItem,
  FeeReminderLinkResponse,
  ForgotPasswordResetRequest,
  ForgotPasswordResetResponse,
  ForgotPasswordSendOtpRequest,
  ForgotPasswordSendOtpResponse,
  HandoverSummaryResponse,
  HealthResponse,
  InstituteSettings,
  LedgerStatus,
  LoginRequest,
  LoginResponse,
  MessageLogSentRequest,
  MessageLogSentResponse,
  MessageRecipientsResponse,
  NonBillingMonthsResponse,
  NotificationLogListResponse,
  NotificationStatus,
  NotificationTemplateType,
  PaginatedResponse,
  PaymentMode,
  PlanStatus,
  PriorDuesResponse,
  ReceiptStatus,
  ReplaceTeacherClassesRequest,
  ReplaceTeacherClassesResponse,
  ReplaceTeacherFeeHeadPermissionsRequest,
  ReplaceTeacherFeeHeadPermissionsResponse,
  RolloverExecuteRequest,
  RolloverExecuteResponse,
  RolloverPreviewRequest,
  RolloverPreviewResponse,
  SendInstituteOtpRequest,
  SendInstituteOtpResponse,
  StaffUserItem,
  StudentBirthdaysResponse,
  StudentDetail,
  StudentFeeHistoryResponse,
  StudentFeeOverride,
  StudentFeeOverridesListResponse,
  StudentItem,
  StudentStatus,
  StudentUpdateResponse,
  SuperAdminCreateInstituteRequest,
  SuperAdminCreateInstituteResponse,
  SuperAdminExtendTrialRequest,
  SuperAdminExtendTrialResponse,
  SuperAdminInstituteItem,
  SuperAdminUpdateStatusRequest,
  SuperAdminUpdateStatusResponse,
  TeacherClassesResponse,
  TeacherDashboardResponse,
  TeacherFeeHeadPermissionsResponse,
  TeacherStudentResponse,
  UpdateBatchRequest,
  UpdateFeeHeadRequest,
  UpdateInstituteSettingsRequest,
  UpdateInstituteTypeRequest,
  UpdateInstituteTypeResponse,
  UpdateNonBillingMonthsRequest,
  UpdateNonBillingMonthsResponse,
  UpdateStudentFeeOverrideRequest,
  UpdateStudentRequest,
  UpdateUserRequest,
  UserMutationResponse,
  UserRole,
  UserUpdateResponse,
  VerifyInstituteRegistrationRequest,
  VerifyInstituteRegistrationResponse,
  VoidReceiptRequest,
  VoidReceiptResponse,
  WhatsAppAbsentBatchSendRequest,
  WhatsAppAbsentBatchSendResponse,
  WhatsAppAbsentSendRequest,
  WhatsAppAbsentSendResponse,
  WhatsAppExamSummaryResponse,
  WhatsAppFeeReceiptSendRequest,
  WhatsAppFeeReceiptSendResponse,
  WhatsAppMarksBatchSendRequest,
  WhatsAppMarksBatchSendResponse,
  WhatsAppMarksSendRequest,
  WhatsAppMarksSendResponse,
} from '../types/api';

// API-001, API-002, API-033, API-034: Auth & Flow B Registration
export const authApi = {
  login: (payload: LoginRequest) =>
    apiRequest<LoginResponse>('/api/v1/auth/login', {
      method: 'POST',
      body: payload,
      skipAuthRedirect: true,
    }),
  me: () => apiRequest<AuthUser>('/api/v1/auth/me'),
  registerInstituteSendOtp: (payload: SendInstituteOtpRequest) =>
    apiRequest<SendInstituteOtpResponse>('/api/v1/auth/register-institute/send-otp', {
      method: 'POST',
      body: payload,
      skipAuthRedirect: true,
    }),
  registerInstituteVerify: (payload: VerifyInstituteRegistrationRequest) =>
    apiRequest<VerifyInstituteRegistrationResponse>('/api/v1/auth/register-institute/verify', {
      method: 'POST',
      body: payload,
      skipAuthRedirect: true,
    }),
  forgotPasswordSendOtp: (payload: ForgotPasswordSendOtpRequest) =>
    apiRequest<ForgotPasswordSendOtpResponse>('/api/v1/auth/forgot-password/send-otp', {
      method: 'POST',
      body: payload,
      skipAuthRedirect: true,
    }),
  forgotPasswordReset: (payload: ForgotPasswordResetRequest) =>
    apiRequest<ForgotPasswordResetResponse>('/api/v1/auth/forgot-password/reset', {
      method: 'POST',
      body: payload,
      skipAuthRedirect: true,
    }),
};

// API-003, API-004, API-005: Users
export const usersApi = {
  list: (params?: {
    role?: UserRole;
    is_active?: boolean;
    search?: string;
    page?: number;
    page_size?: number;
  }) => apiRequest<PaginatedResponse<StaffUserItem>>('/api/v1/users', { query: params }),
  create: (payload: CreateUserRequest) =>
    apiRequest<UserMutationResponse>('/api/v1/users', {
      method: 'POST',
      body: payload,
    }),
  update: (userId: string, payload: UpdateUserRequest) =>
    apiRequest<UserUpdateResponse>(`/api/v1/users/${userId}`, {
      method: 'PATCH',
      body: payload,
    }),
};

// API-006, API-007, API-051, API-052: Institute Settings & Non-Billing Months
export const settingsApi = {
  getInstitute: () => apiRequest<InstituteSettings>('/api/v1/settings/institute'),
  updateInstitute: (payload: UpdateInstituteSettingsRequest) =>
    apiRequest<InstituteSettings>('/api/v1/settings/institute', {
      method: 'PUT',
      body: payload,
    }),
  getNonBillingMonths: (params?: { academic_year?: string; batch_id?: string }) =>
    apiRequest<NonBillingMonthsResponse>('/api/v1/settings/non-billing-months', {
      query: params,
    }),
  updateNonBillingMonths: (payload: UpdateNonBillingMonthsRequest) =>
    apiRequest<UpdateNonBillingMonthsResponse>('/api/v1/settings/non-billing-months', {
      method: 'PUT',
      body: payload,
    }),
};

// API-008, API-009, API-010: Batches
export const batchesApi = {
  list: (params?: { is_active?: boolean }) =>
    apiRequest<BatchListResponse>('/api/v1/batches', { query: params }),
  create: (payload: CreateBatchRequest) =>
    apiRequest<BatchCreateResponse>('/api/v1/batches', {
      method: 'POST',
      body: payload,
    }),
  update: (batchId: string, payload: UpdateBatchRequest) =>
    apiRequest<BatchUpdateResponse>(`/api/v1/batches/${batchId}`, {
      method: 'PATCH',
      body: payload,
    }),
};

// API-011..014: Students
export const studentsApi = {
  list: (params?: {
    batch_id?: string;
    status?: StudentStatus;
    search?: string;
    page?: number;
    page_size?: number;
  }) => apiRequest<PaginatedResponse<StudentItem>>('/api/v1/students', { query: params }),
  get: (studentId: string) => apiRequest<StudentDetail>(`/api/v1/students/${studentId}`),
  create: (payload: CreateStudentRequest) =>
    apiRequest<StudentDetail>('/api/v1/students', {
      method: 'POST',
      body: payload,
    }),
  update: (studentId: string, payload: UpdateStudentRequest) =>
    apiRequest<StudentUpdateResponse>(`/api/v1/students/${studentId}`, {
      method: 'PATCH',
      body: payload,
    }),
  getBirthdays: (params?: { days_ahead?: number }) =>
    apiRequest<StudentBirthdaysResponse>('/api/v1/students/birthdays', { query: params }),
  getFeeHistory: (studentId: string) =>
    apiRequest<StudentFeeHistoryResponse>(`/api/v1/students/${studentId}/fee-history`),
  bulkUpdateWhatsAppConsent: (payload: BulkWhatsAppConsentRequest) =>
    apiRequest<BulkWhatsAppConsentResponse>('/api/v1/students/whatsapp-consent/bulk', {
      method: 'POST',
      body: payload,
    }),
};

// API-015..018: Attendance
export const attendanceApi = {
  getSheet: (params: { batch_id: string; attendance_date: string }) =>
    apiRequest<AttendanceSheetResponse>('/api/v1/attendance/sheet', { query: params }),
  bulkSave: (payload: BulkAttendanceRequest) =>
    apiRequest<BulkAttendanceResponse>('/api/v1/attendance/bulk', {
      method: 'PUT',
      body: payload,
    }),
  listLogs: (params?: {
    date_from?: string;
    date_to?: string;
    batch_id?: string;
    student_id?: string;
    status?: AttendanceStatus;
    alert_sent?: boolean;
    page?: number;
    page_size?: number;
  }) => apiRequest<PaginatedResponse<AttendanceLogItem>>('/api/v1/attendance', { query: params }),
  sendAbsentAlert: (attendanceId: string) =>
    apiRequest<AbsentAlertResponse>(`/api/v1/attendance/${attendanceId}/absent-alert`, {
      method: 'POST',
      body: {},
    }),
};

// API-019..027: Fees & Receipts
export const feesApi = {
  getLedger: (params: {
    fee_month: string;
    fee_head_id?: string;
    batch_id?: string;
    status?: LedgerStatus;
    search?: string;
    page?: number;
    page_size?: number;
  }) => apiRequest<FeeLedgerResponse>('/api/v1/fees/ledger', { query: params }),
  listReceipts: (params?: {
    fee_month?: string;
    fee_head_id?: string;
    created_by?: string;
    batch_id?: string;
    student_id?: string;
    status?: ReceiptStatus;
    payment_mode?: PaymentMode;
    search?: string;
    page?: number;
    page_size?: number;
  }) => apiRequest<PaginatedResponse<FeeReceiptItem>>('/api/v1/fees/receipts', { query: params }),
  getHandoverSummary: (params?: { date?: string; teacher_id?: string }) =>
    apiRequest<HandoverSummaryResponse>('/api/v1/fees/handover-summary', { query: params }),
  createReceipt: (payload: CreateFeeReceiptRequest) =>
    apiRequest<CreateFeeReceiptResponse>('/api/v1/fees/receipts', {
      method: 'POST',
      body: payload,
    }),
  createBulkReceipts: (payload: BulkFeeReceiptCreateRequest) =>
    apiRequest<BulkFeeReceiptResponse>('/api/v1/fees/receipts/bulk', {
      method: 'POST',
      body: payload,
    }),
  voidReceipt: (receiptId: string, payload: VoidReceiptRequest) =>
    apiRequest<VoidReceiptResponse>(`/api/v1/fees/receipts/${receiptId}/void`, {
      method: 'POST',
      body: payload,
    }),
  downloadReceiptPdf: (receiptId: string, receiptNo: string) =>
    downloadBlob(`/api/v1/fees/receipts/${receiptId}/pdf`, `${receiptNo}.pdf`),
  downloadBulkReceiptPdf: (receiptIds: string[], studentCode: string) =>
    downloadBlobPost(
      '/api/v1/fees/receipts/bulk-pdf',
      { receipt_ids: receiptIds },
      `consolidated_receipt_${studentCode}.pdf`,
    ),
  fetchReceiptPdfBlob: (receiptId: string, receiptNo: string) =>
    fetchBlob(`/api/v1/fees/receipts/${receiptId}/pdf`, `${receiptNo}.pdf`),
  getReminderLink: (params: { student_id: string; fee_month: string; fee_head_id?: string }) =>
    apiRequest<FeeReminderLinkResponse>('/api/v1/fees/reminder-link', { query: params }),
  getPriorDues: (params: { before_month: string; batch_id?: string; fee_head_id?: string }) =>
    apiRequest<PriorDuesResponse>('/api/v1/fees/prior-dues', { query: params }),
};

// API-028: Dashboard
export const dashboardApi = {
  getSummary: (params?: { fee_month?: string }) =>
    apiRequest<DashboardSummaryResponse>('/api/v1/dashboard/summary', { query: params }),
};

// API-029 & API-030: Reports
export const reportsApi = {
  exportFees: (params: { fee_month: string; batch_id?: string; format: ExportFormat }) =>
    downloadBlob(
      '/api/v1/reports/fees/export',
      `fee_ledger_${params.fee_month}.${params.format}`,
      params,
    ),
  exportAttendance: (params: { fee_month: string; batch_id?: string; format: ExportFormat }) =>
    downloadBlob(
      '/api/v1/reports/attendance/export',
      `attendance_report_${params.fee_month}.${params.format}`,
      params,
    ),
};

// API-031: Audit Logs
export const auditLogsApi = {
  list: (params?: {
    entity_type?: AuditEntityType;
    actor_user_id?: string;
    action?: AuditAction;
    date_from?: string;
    date_to?: string;
    page?: number;
    page_size?: number;
  }) => apiRequest<PaginatedResponse<AuditLogItem>>('/api/v1/audit-logs', { query: params }),
};

// API-032: Health
export const healthApi = {
  check: () => apiRequest<HealthResponse>('/api/v1/health', { skipAuthRedirect: true }),
};

// API-035, API-036, API-037, API-038: Super Admin Portal
export const superAdminApi = {
  listInstitutes: (params?: {
    plan_status?: PlanStatus;
    is_active?: boolean;
    search?: string;
    page?: number;
    page_size?: number;
  }) =>
    apiRequest<PaginatedResponse<SuperAdminInstituteItem>>('/api/v1/super-admin/institutes', {
      query: params,
    }),
  createInstitute: (payload: SuperAdminCreateInstituteRequest) =>
    apiRequest<SuperAdminCreateInstituteResponse>('/api/v1/super-admin/institutes', {
      method: 'POST',
      body: payload,
    }),
  updateInstituteStatus: (instituteId: string, payload: SuperAdminUpdateStatusRequest) =>
    apiRequest<SuperAdminUpdateStatusResponse>(
      `/api/v1/super-admin/institutes/${instituteId}/status`,
      {
        method: 'PATCH',
        body: payload,
      },
    ),
  extendInstituteTrial: (instituteId: string, payload: SuperAdminExtendTrialRequest) =>
    apiRequest<SuperAdminExtendTrialResponse>(
      `/api/v1/super-admin/institutes/${instituteId}/extend-trial`,
      {
        method: 'PATCH',
        body: payload,
      },
    ),
  updateInstituteType: (instituteId: string, payload: UpdateInstituteTypeRequest) =>
    apiRequest<UpdateInstituteTypeResponse>(
      `/api/v1/super-admin/institutes/${instituteId}/type`,
      {
        method: 'PATCH',
        body: payload,
      },
    ),
};

// API-043: Messages Recipients & Unified Sent Log
export const messagesApi = {
  listRecipients: (params?: {
    batch_id?: string;
    message_type?: string;
    context_key?: string;
  }) => apiRequest<MessageRecipientsResponse>('/api/v1/messages/recipients', { query: params }),
  logSent: (payload: MessageLogSentRequest) =>
    apiRequest<MessageLogSentResponse>('/api/v1/messages/log-sent', {
      method: 'POST',
      body: payload,
    }),
};

// API-044..048: Exams & Test Marks
export const examsApi = {
  list: (params?: {
    batch_id?: string;
    date_from?: string;
    date_to?: string;
    page?: number;
    page_size?: number;
  }) => apiRequest<PaginatedResponse<ExamItem>>('/api/v1/exams', { query: params }),
  create: (payload: CreateExamRequest) =>
    apiRequest<CreateExamResponse>('/api/v1/exams', {
      method: 'POST',
      body: payload,
    }),
  getScores: (examId: string) =>
    apiRequest<ExamScoresResponse>(`/api/v1/exams/${examId}/scores`),
  bulkSaveScores: (examId: string, payload: BulkExamScoresRequest) =>
    apiRequest<BulkExamScoresResponse>(`/api/v1/exams/${examId}/scores/bulk`, {
      method: 'PUT',
      body: payload,
    }),
  sendScoreAlert: (examId: string, studentId: string) =>
    apiRequest<ExamScoreAlertResponse>(
      `/api/v1/exams/${examId}/scores/${studentId}/alert-sent`,
      {
        method: 'PATCH',
        body: {},
      },
    ),
};

// API-053 & API-054: Academic Year Rollover / Promote Wizard
export const rolloverApi = {
  preview: (payload: RolloverPreviewRequest) =>
    apiRequest<RolloverPreviewResponse>('/api/v1/rollover/preview', {
      method: 'POST',
      body: payload,
    }),
  execute: (payload: RolloverExecuteRequest) =>
    apiRequest<RolloverExecuteResponse>('/api/v1/rollover/execute', {
      method: 'POST',
      body: payload,
    }),
};

// API-056..058: Configurable Fee Heads
export const feeHeadsApi = {
  list: (params?: { is_active?: boolean }) =>
    apiRequest<FeeHeadsListResponse>('/api/v1/fee-heads', { query: params }),
  create: (payload: CreateFeeHeadRequest) =>
    apiRequest<FeeHead>('/api/v1/fee-heads', {
      method: 'POST',
      body: payload,
    }),
  update: (feeHeadId: string, payload: UpdateFeeHeadRequest) =>
    apiRequest<FeeHead>(`/api/v1/fee-heads/${feeHeadId}`, {
      method: 'PATCH',
      body: payload,
    }),
};

// API-059..061: Opt-In Student Fee Overrides (admin-only)
export const studentFeeOverridesApi = {
  list: (params?: { student_id?: string; fee_head_id?: string; is_enrolled?: boolean }) =>
    apiRequest<StudentFeeOverridesListResponse>('/api/v1/student-fee-overrides', {
      query: params,
    }),
  create: (payload: CreateStudentFeeOverrideRequest) =>
    apiRequest<StudentFeeOverride>('/api/v1/student-fee-overrides', {
      method: 'POST',
      body: payload,
    }),
  update: (overrideId: string, payload: UpdateStudentFeeOverrideRequest) =>
    apiRequest<StudentFeeOverride>(`/api/v1/student-fee-overrides/${overrideId}`, {
      method: 'PATCH',
      body: payload,
    }),
};

// API-062..065, API-067..068: Teachers Portal & Admin Assignment Controls
export const teachersApi = {
  getClasses: (userId: string) =>
    apiRequest<TeacherClassesResponse>(`/api/v1/teachers/${userId}/classes`),
  replaceClasses: (userId: string, payload: ReplaceTeacherClassesRequest) =>
    apiRequest<ReplaceTeacherClassesResponse>(`/api/v1/teachers/${userId}/classes`, {
      method: 'PUT',
      body: payload,
    }),
  getFeeHeadPermissions: (userId: string) =>
    apiRequest<TeacherFeeHeadPermissionsResponse>(
      `/api/v1/teachers/${userId}/fee-head-permissions`,
    ),
  replaceFeeHeadPermissions: (
    userId: string,
    payload: ReplaceTeacherFeeHeadPermissionsRequest,
  ) =>
    apiRequest<ReplaceTeacherFeeHeadPermissionsResponse>(
      `/api/v1/teachers/${userId}/fee-head-permissions`,
      {
        method: 'PUT',
        body: payload,
      },
    ),
  getDashboard: () => apiRequest<TeacherDashboardResponse>('/api/v1/teacher/dashboard'),
  getStudents: (params?: { batch_id?: string; search?: string }) =>
    apiRequest<TeacherStudentResponse>('/api/v1/teacher/students', { query: params }),
};

// API-071..076, API-078: Automated MSG91 WhatsApp Notifications
export const notificationsApi = {
  sendAbsent: (payload: WhatsAppAbsentSendRequest) =>
    apiRequest<WhatsAppAbsentSendResponse>('/api/v1/notifications/whatsapp/absent', {
      method: 'POST',
      body: payload,
    }),
  sendAbsentBatch: (payload: WhatsAppAbsentBatchSendRequest) =>
    apiRequest<WhatsAppAbsentBatchSendResponse>('/api/v1/notifications/whatsapp/absent/batch', {
      method: 'POST',
      body: payload,
      timeoutMs: 120000,
    }),
  sendMarks: (payload: WhatsAppMarksSendRequest) =>
    apiRequest<WhatsAppMarksSendResponse>('/api/v1/notifications/whatsapp/marks', {
      method: 'POST',
      body: payload,
    }),
  sendMarksBatch: (payload: WhatsAppMarksBatchSendRequest) =>
    apiRequest<WhatsAppMarksBatchSendResponse>('/api/v1/notifications/whatsapp/marks/batch', {
      method: 'POST',
      body: payload,
      timeoutMs: 120000,
    }),
  sendFeeReceipt: (payload: WhatsAppFeeReceiptSendRequest) =>
    apiRequest<WhatsAppFeeReceiptSendResponse>('/api/v1/notifications/whatsapp/fee-receipt', {
      method: 'POST',
      body: payload,
    }),
  listLogs: (params?: {
    student_id?: string;
    template_type?: NotificationTemplateType;
    exam_id?: string;
    attendance_id?: string;
    receipt_id?: string;
    payment_group_key?: string;
    status?: NotificationStatus;
    page?: number;
    page_size?: number;
  }) =>
    apiRequest<NotificationLogListResponse>('/api/v1/notifications/whatsapp', {
      query: params,
    }),
  getExamSummary: (examId: string) =>
    apiRequest<WhatsAppExamSummaryResponse>(
      `/api/v1/notifications/whatsapp/exams/${examId}/summary`,
    ),
};
