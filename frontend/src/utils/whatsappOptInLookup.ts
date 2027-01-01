import { studentsApi } from '../api/endpoints';
import { todayIST } from './format';

const MAX_OPT_IN_LOOKUP_PAGES = 20;
const PAGE_SIZE = 100;

export interface OptInLookupResult {
  optInMap: Map<string, boolean>;
  capHit: boolean;
}

/**
 * Fetches paginated GET /api/v1/students (API-011, omitting `status` so both
 * Active and Inactive students are included for historical receipts) sequentially,
 * capped at 20 pages (2,000 students).
 */
export async function fetchAllStudentsOptInMap(): Promise<OptInLookupResult> {
  const optInMap = new Map<string, boolean>();
  let capHit = false;

  for (let page = 1; page <= MAX_OPT_IN_LOOKUP_PAGES; page += 1) {
    const res = await studentsApi.list({ page, page_size: PAGE_SIZE });
    for (const s of res.items) {
      optInMap.set(s.id, Boolean(s.whatsapp_opt_in));
    }
    if (res.items.length < PAGE_SIZE || optInMap.size >= res.total) {
      return { optInMap, capHit: false };
    }
    if (page === MAX_OPT_IN_LOOKUP_PAGES && optInMap.size < res.total) {
      capHit = true;
    }
  }

  return { optInMap, capHit };
}

/**
 * Convert an ISO-8601 timestamp into its `YYYY-MM-DD` calendar date in IST (`Asia/Kolkata`).
 */
export function toISTDateString(isoTimestamp: string): string {
  const dt = new Date(isoTimestamp);
  if (Number.isNaN(dt.getTime())) return '';
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Kolkata',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(dt);
  const year = parts.find((p) => p.type === 'year')?.value;
  const month = parts.find((p) => p.type === 'month')?.value;
  const day = parts.find((p) => p.type === 'day')?.value;
  if (!year || !month || !day) return '';
  return `${year}-${month}-${day}`;
}

/**
 * Subtract `days` calendar days from a `YYYY-MM-DD` date string without UTC drift.
 */
function subtractDaysYMD(ymd: string, days: number): string {
  const [y, m, d] = ymd.split('-').map(Number);
  const utcDate = new Date(Date.UTC(y, m - 1, d));
  utcDate.setUTCDate(utcDate.getUTCDate() - days);
  const yy = utcDate.getUTCFullYear();
  const mm = String(utcDate.getUTCMonth() + 1).padStart(2, '0');
  const dd = String(utcDate.getUTCDate()).padStart(2, '0');
  return `${yy}-${mm}-${dd}`;
}

/**
 * Matches backend `OPERATOR_RECEIPT_WINDOW_EXCEEDED` math verbatim:
 *   cutoff_date = today_ist() - timedelta(days=window_days)
 *   eligible iff min(created_at in IST date) >= cutoff_date
 * `windowDays === 0` means today (IST) only.
 */
export function isWithinOperatorReceiptWindow(
  createdAtTimestamps: string[],
  windowDays: number,
  todayIstStr: string = todayIST(),
): boolean {
  const istDates = createdAtTimestamps
    .map((ts) => toISTDateString(ts))
    .filter((d) => d.length === 10);
  if (istDates.length === 0) return false;
  istDates.sort();
  const minIstDate = istDates[0];
  const cutoffDate = subtractDaysYMD(todayIstStr, windowDays);
  return minIstDate >= cutoffDate;
}
