const ISO_DATE_PREFIX_RE = /^(\d{4})-(\d{2})-(\d{2})/;
const FEE_MONTH_RE = /^(\d{4})-(0[1-9]|1[0-2])$/;

export interface PriorUnpaidMonth {
  month: string;
  monthLabel: string;
  balance: number;
}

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
 * Formats an ISO-8601 timestamp into a compact IST time label (e.g. "12:15 PM").
 */
export function formatSentTime(isoDatetime: string | null | undefined): string {
  if (!isoDatetime) return '';
  const parsed = new Date(isoDatetime);
  if (Number.isNaN(parsed.getTime())) return '';
  return new Intl.DateTimeFormat('en-IN', {
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
    timeZone: 'Asia/Kolkata',
  }).format(parsed);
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
 * Enumerates YYYY-MM strings starting from startMonth (inclusive) up to endMonthExclusive (exclusive).
 * Capped safely at 36 prior months to prevent runaway lookups on malformed dates.
 */
export function enumeratePriorMonths(
  startMonth: string,
  endMonthExclusive: string,
  maxMonths = 36,
): string[] {
  const startMatch = FEE_MONTH_RE.exec(startMonth.trim());
  const endMatch = FEE_MONTH_RE.exec(endMonthExclusive.trim());
  if (!startMatch || !endMatch) return [];

  let year = Number(startMatch[1]);
  let month = Number(startMatch[2]);
  const endYear = Number(endMatch[1]);
  const endMonth = Number(endMatch[2]);

  if (year > endYear || (year === endYear && month >= endMonth)) {
    return [];
  }

  const totalMonthsDiff = (endYear - year) * 12 + (endMonth - month);
  if (totalMonthsDiff > maxMonths) {
    const startOffset = totalMonthsDiff - maxMonths;
    const totalStart = year * 12 + (month - 1) + startOffset;
    year = Math.floor(totalStart / 12);
    month = (totalStart % 12) + 1;
  }

  const result: string[] = [];
  while (year < endYear || (year === endYear && month < endMonth)) {
    result.push(`${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}`);
    month += 1;
    if (month > 12) {
      month = 1;
      year += 1;
    }
  }
  return result;
}

function formatPlainAmountINR(amount: number): string {
  return amount.toLocaleString('en-IN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

/**
 * Builds a human-readable single-month WhatsApp fee reminder message.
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
  const formattedAmount = formatPlainAmountINR(params.pendingAmount);
  return `Dear ${params.parentName}, fee reminder for ${params.studentName}${codeSuffix} for ${formattedMonth}: Pending amount is INR ${formattedAmount}. Please pay via UPI ID: ${params.upiId}.`;
}

/**
 * Builds an arrears-aware WhatsApp fee reminder message including current month pending,
 * prior overdue month(s)/amount, and combined total pending.
 */
export function buildArrearsFeeReminderMessage(params: {
  parentName: string;
  studentName: string;
  feeMonth: string;
  currentBalance: number;
  priorMonths: PriorUnpaidMonth[];
  priorDueTotal: number;
  instituteName?: string;
}): string {
  const currentMonthLabel = formatFeeMonth(params.feeMonth);
  const priorMonthsLabel = params.priorMonths.map((m) => m.monthLabel).join(', ');
  const totalPending = params.currentBalance + params.priorDueTotal;
  const suffix = params.instituteName ? ` - ${params.instituteName}` : '';

  return (
    `Dear ${params.parentName}, fee reminder for ${params.studentName}: ` +
    `${currentMonthLabel} pending ₹${formatPlainAmountINR(params.currentBalance)}, ` +
    `plus prior overdue for ${priorMonthsLabel} of ₹${formatPlainAmountINR(params.priorDueTotal)}. ` +
    `Total amount pending: ₹${formatPlainAmountINR(totalPending)}. ` +
    `Kindly arrange payment at your earliest convenience.${suffix}`
  );
}

/**
 * Constructs a https://wa.me/91<10-digit>?text=... deep link.
 */
export function buildWhatsAppDirectUrl(parentWhatsapp: string, message: string): string {
  const digits = parentWhatsapp.replace(/\D/g, '').slice(-10);
  return `https://wa.me/91${digits}?text=${encodeURIComponent(message)}`;
}

/**
 * Builds a structured WhatsApp fee receipt message with Receipt No, Student, Batch,
 * Month, Paid amount, Balance Due, and Institute UPI ID.
 */
export function buildWhatsAppReceiptMessage(params: {
  receiptNo: string;
  studentName: string;
  studentCode?: string;
  batchName: string;
  feeMonth: string;
  amountPaid: number;
  balanceDue: number;
  upiId?: string | null;
  instituteName?: string | null;
}): string {
  const formattedMonth = formatFeeMonth(params.feeMonth);
  const studentLabel = params.studentCode
    ? `${params.studentName} (${params.studentCode})`
    : params.studentName;
  const lines = [
    params.instituteName ? `*${params.instituteName} - Fee Receipt*` : '*Fee Payment Receipt*',
    `*Receipt No*: ${params.receiptNo}`,
    `*Student*: ${studentLabel}`,
    `*Batch*: ${params.batchName}`,
    `*Month*: ${formattedMonth}`,
    `*Paid*: INR ${formatPlainAmountINR(params.amountPaid)}`,
    `*Balance Due*: INR ${formatPlainAmountINR(params.balanceDue)}`,
  ];
  if (params.upiId && params.upiId.trim()) {
    lines.push(`*Institute UPI ID*: ${params.upiId.trim()}`);
  }
  return lines.join('\n');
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
