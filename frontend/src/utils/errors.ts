/**
 * Shared error-code and HTTP status message mapping strictly per
 * 02_system_contract.yaml (v3.1.0).
 *
 * Rules:
 * - Always check explicit backend `error_code` FIRST so tenant lockout codes
 *   (`INSTITUTE_SUSPENDED`, `TRIAL_EXPIRED`) are never swallowed by status-code fallbacks.
 * - Map plain `403` (without lockout `error_code`) on `fees/receipts` and
 *   `fees/receipts/bulk-pdf` to clear permission messages.
 * - Map plain `400` on `fees/receipts/bulk-pdf` to a clear same-student message.
 */

export interface ErrorLike {
  status?: number;
  errorCode?: string;
  error_code?: string;
  message?: string;
  detail?: string;
}

const ERROR_CODE_MESSAGES: Record<string, string> = {
  NOT_ENROLLED_IN_FEE_HEAD:
    'This student is not enrolled in this monthly fee head. Enroll them via Student Fee Overrides first.',
  EXEMPT_FROM_FEE_HEAD:
    'This student is marked exempt from this fee head.',
  ACADEMIC_YEAR_LOCKED:
    'Academic year cannot be changed once students, attendance, receipts, exams, or rollover records exist. Archive this class/batch and create a new one for the next year.',
  IDEMPOTENCY_CONFLICT:
    'This payment request conflicts with a previously recorded receipt for the same submission key. Please refresh the fee ledger before retrying.',
  BACKDATED_OVERRIDE_FORBIDDEN:
    'Backdated student fee overrides before the current IST month are forbidden.',
  WHATSAPP_AUTOMATION_DISABLED:
    'Automated WhatsApp messaging is currently disabled for this institute.',
  WHATSAPP_OPT_IN_REQUIRED:
    'WhatsApp consent is required before sending automated messages to this parent.',
  NOTIFICATION_ALREADY_SENT:
    'An automated WhatsApp message has already been sent for this item.',
  NOTIFICATION_IN_PROGRESS:
    'A WhatsApp message is already being sent. Please wait and refresh delivery status.',
  MANUAL_ALERT_ALREADY_SENT:
    'A manual WhatsApp alert was already sent for this student. Confirm to resend automatically.',
  ABSENT_ALERT_DATE_FORBIDDEN:
    'Automated absent WhatsApp alerts can only be sent for today (IST).',
  ATTENDANCE_NOT_ABSENT:
    'Automated absent alerts can only be sent for students marked Absent.',
  EXAM_NOT_COMPLETE:
    'All active students must have marks recorded before sending exam results.',
  OPERATOR_RECEIPT_WINDOW_EXCEEDED:
    'Operators can only send automated receipt messages within the allowed recent window.',
  ALL_RECEIPTS_VOIDED:
    'Cannot send a receipt message because all receipts in this payment group are voided.',
  USE_PAYMENT_GROUP_KEY:
    'This receipt belongs to a bulk payment group. Send the consolidated group message instead.',
  PROVIDER_OPTOUT_OVERRIDE_REQUIRED:
    'This parent opted out via WhatsApp. An admin must explicitly confirm the override to re-enable consent.',
  PROVIDER_NOT_CONFIGURED:
    'WhatsApp provider is not configured. Please contact support.',
  PROVIDER_UNEXPECTED_ERROR:
    'WhatsApp provider could not complete the request. Please refresh status before retrying.',
  STALE_QUEUED:
    'Previous attempt timed out, safe to retry.',
  INVALID_NOTIFICATION_STATE:
    'This notification cannot be retried in its current state. Refresh delivery status to inspect.',
  STUDENT_INACTIVE:
    'Automated WhatsApp messages cannot be sent to inactive students.',
  STUDENT_ATTENDANCE_ABSENT:
    'This student was marked absent for the exam and cannot receive a score message without confirmation.',
};

export function isTenantLockoutErrorCode(code?: string): boolean {
  return code === 'TRIAL_EXPIRED' || code === 'INSTITUTE_SUSPENDED';
}

export function getApiErrorMessage(
  error: unknown,
  context?: { path?: string; fallback?: string },
): string {
  const fallback = context?.fallback ?? 'Something went wrong. Please try again.';
  if (!error) return fallback;

  const err = error as ErrorLike;
  const code = err.errorCode ?? err.error_code;
  const status = err.status;
  const backendDetail =
    (typeof err.detail === 'string' && err.detail.trim()) ||
    (typeof err.message === 'string' && err.message.trim()) ||
    '';

  // 1. Always preserve explicit tenant lockout codes verbatim.
  if (isTenantLockoutErrorCode(code)) {
    return (
      backendDetail ||
      (code === 'TRIAL_EXPIRED'
        ? 'Your trial period has expired. Please contact support to activate your account.'
        : 'Your institute account is currently suspended. Please contact support.')
    );
  }

  // 2. Explicit contract error_code mappings take priority over HTTP status fallbacks.
  if (code && ERROR_CODE_MESSAGES[code]) {
    return ERROR_CODE_MESSAGES[code];
  }

  // 3. Context-aware plain HTTP status mappings when no known error_code is present.
  const path = (context?.path ?? '').toLowerCase();
  if (status === 403 && !code) {
    if (path.includes('/fees/receipts/bulk-pdf')) {
      return "You don't have permission to download these receipts.";
    }
    if (path.includes('/fees/receipts')) {
      return "You don't have permission to view these receipts.";
    }
  }

  if (status === 400 && path.includes('/fees/receipts/bulk-pdf')) {
    return 'Combined PDFs need receipts from one student.';
  }

  // 4. Readable fallback to backend detail / error message.
  if (backendDetail) {
    return backendDetail;
  }

  if (error instanceof Error && error.message.trim()) {
    return error.message;
  }

  return fallback;
}
