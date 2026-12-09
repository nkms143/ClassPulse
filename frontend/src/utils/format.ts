const IST_TIMEZONE = 'Asia/Kolkata';

/**
 * Returns YYYY-MM-DD in Asia/Kolkata (IST) regardless of local browser timezone.
 */
export function todayIST(): string {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: IST_TIMEZONE,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(new Date());

  const year = parts.find((p) => p.type === 'year')?.value ?? '2026';
  const month = parts.find((p) => p.type === 'month')?.value ?? '01';
  const day = parts.find((p) => p.type === 'day')?.value ?? '01';
  return `${year}-${month}-${day}`;
}

/**
 * Returns YYYY-MM-DD for yesterday in Asia/Kolkata (IST).
 */
export function yesterdayIST(): string {
  const today = todayIST();
  const [y, m, d] = today.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  dt.setUTCDate(dt.getUTCDate() - 1);
  return dt.toISOString().slice(0, 10);
}

/**
 * Returns YYYY-MM in Asia/Kolkata (IST).
 */
export function currentMonthIST(): string {
  return todayIST().slice(0, 7);
}

/**
 * Formats an amount in INR (₹1,234.00 or ₹1,234).
 */
export function formatINR(amount: number | string | null | undefined): string {
  const num = typeof amount === 'string' ? parseFloat(amount) : (amount ?? 0);
  if (!Number.isFinite(num)) return '₹0.00';
  return new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency: 'INR',
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(num);
}

/**
 * Formats ISO-8601 timestamp into readable IST datetime string.
 */
export function formatDateTimeIST(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return new Intl.DateTimeFormat('en-IN', {
    timeZone: IST_TIMEZONE,
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(d);
}

/**
 * Formats YYYY-MM-DD into a clean Indian display date (e.g. 09 Dec 2026).
 */
export function formatDateDisplay(ymd: string | null | undefined): string {
  if (!ymd) return '—';
  const [y, m, d] = ymd.split('-').map(Number);
  if (!y || !m || !d) return ymd;
  const dt = new Date(Date.UTC(y, m - 1, d));
  return new Intl.DateTimeFormat('en-IN', {
    timeZone: 'UTC',
    day: '2-digit',
    month: 'short',
    year: 'numeric',
  }).format(dt);
}

/**
 * Formats YYYY-MM into Month Year (e.g. Dec 2026).
 */
export function formatMonthDisplay(ym: string | null | undefined): string {
  if (!ym) return '—';
  const [y, m] = ym.split('-').map(Number);
  if (!y || !m) return ym;
  const dt = new Date(Date.UTC(y, m - 1, 1));
  return new Intl.DateTimeFormat('en-IN', {
    timeZone: 'UTC',
    month: 'short',
    year: 'numeric',
  }).format(dt);
}

/**
 * Normalizes phone number per 02_system_contract.yaml:
 * Strip spaces, dashes, parentheses, leading '+', leading '91' (when len > 10),
 * or leading '0' (when len === 11).
 */
export function normalizeIndianPhone(raw: string): string {
  let digits = raw.replace(/[\s\-()+]/g, '');
  if (digits.startsWith('91') && digits.length > 10) {
    digits = digits.slice(2);
  } else if (digits.startsWith('0') && digits.length === 11) {
    digits = digits.slice(1);
  }
  return digits;
}

export function isValidIndianPhone(raw: string): boolean {
  return /^[0-9]{10}$/.test(normalizeIndianPhone(raw));
}

export function formatWhatsAppDisplay(tenDigits: string): string {
  const clean = normalizeIndianPhone(tenDigits);
  if (clean.length === 10) {
    return `+91 ${clean.slice(0, 5)} ${clean.slice(5)}`;
  }
  return tenDigits;
}

export const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
export const FEE_MONTH_REGEX = /^[0-9]{4}-(0[1-9]|1[0-2])$/;
export const PHONE_CONTACT_REGEX = /^[0-9+\-\s()]{7,20}$/;
export const UPI_ID_REGEX = /^[a-zA-Z0-9._-]+@[a-zA-Z0-9.-]+$/;
export const YMD_REGEX = /^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$/;
