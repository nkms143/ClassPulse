const ISO_DATE_PREFIX_RE = /^(\d{4})-(\d{2})-(\d{2})/;
const FEE_MONTH_RE = /^(\d{4})-(0[1-9]|1[0-2])$/;

/**
 * Formats an ISO date string ("YYYY-MM-DD" or ISO-8601 datetime) as "DD-MM-YYYY"
 * using pure string parsing so there is never a UTC timezone day-shift.
 */
export function formatDisplayDate(isoDate: string): string {
  if (!isoDate) return '—';
  const match = ISO_DATE_PREFIX_RE.exec(isoDate.trim());
  if (!match) return isoDate;
  const [, year, month, day] = match;
  return `${day}-${month}-${year}`;
}

/**
 * Formats a fee month string ("YYYY-MM") as "Month - YYYY" (e.g. "December - 2026")
 * using en-IN month names without timezone day-shift.
 */
export function formatFeeMonth(feeMonth: string): string {
  if (!feeMonth) return '—';
  const match = FEE_MONTH_RE.exec(feeMonth.trim());
  if (!match) return feeMonth;
  const yearNum = Number(match[1]);
  const monthNum = Number(match[2]);
  const utcDate = new Date(Date.UTC(yearNum, monthNum - 1, 1));
  const monthName = new Intl.DateTimeFormat('en-IN', {
    month: 'long',
    timeZone: 'UTC',
  }).format(utcDate);
  return `${monthName} - ${match[1]}`;
}

/**
 * Builds a human-readable WhatsApp fee reminder message with formatted fee month.
 */
export function buildFeeReminderMessage(params: {
  parentName: string;
  studentName: string;
  studentCode?: string;
  feeMonth: string;
  pendingAmount: number;
  upiId: string;
}): string {
  const formattedMonth = formatFeeMonth(params.feeMonth);
  const codeSuffix = params.studentCode ? ` (${params.studentCode})` : '';
  const formattedAmount = params.pendingAmount.toLocaleString('en-IN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return `Dear ${params.parentName}, fee reminder for ${params.studentName}${codeSuffix} for ${formattedMonth}: Pending amount is INR ${formattedAmount}. Please pay via UPI ID: ${params.upiId}.`;
}

/**
 * Rewrites a backend-generated WhatsApp fee reminder URL so any raw YYYY-MM fee month
 * in its text query parameter renders as "Month - YYYY" (e.g. "December - 2026").
 */
export function formatWhatsAppReminderUrl(rawUrl: string, feeMonth: string): string {
  if (!rawUrl || !FEE_MONTH_RE.test(feeMonth)) return rawUrl;
  try {
    const parsed = new URL(rawUrl);
    const currentText = parsed.searchParams.get('text');
    if (!currentText) return rawUrl;
    const formattedMonth = formatFeeMonth(feeMonth);
    const updatedText = currentText.replace(
      new RegExp(`\\b${feeMonth}\\b`, 'g'),
      formattedMonth,
    );
    return `${parsed.origin}${parsed.pathname}?text=${encodeURIComponent(updatedText)}`;
  } catch {
    return rawUrl;
  }
}
