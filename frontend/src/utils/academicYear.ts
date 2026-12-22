/**
 * Academic Year utilities (Asia/Kolkata, June 1 – May 31 cycle)
 * and clean class label formatting (EDGE-050).
 */

const IST_TIME_ZONE = 'Asia/Kolkata';

function getISTYearAndMonth(now: Date = new Date()): { year: number; month: number } {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: IST_TIME_ZONE,
    year: 'numeric',
    month: 'numeric',
  }).formatToParts(now);

  const yearPart = parts.find((p) => p.type === 'year')?.value;
  const monthPart = parts.find((p) => p.type === 'month')?.value;

  const year = yearPart ? parseInt(yearPart, 10) : now.getUTCFullYear();
  const month = monthPart ? parseInt(monthPart, 10) : now.getUTCMonth() + 1;
  return { year, month };
}

function formatAY(startYear: number): string {
  return `${startYear}-${String((startYear + 1) % 100).padStart(2, '0')}`;
}

/**
 * Returns the current Academic Year in Asia/Kolkata (rolls over on June 1 IST).
 * Example: May 31, 2026 -> "2025-26"; June 1, 2026 -> "2026-27".
 */
export function getCurrentAcademicYearIST(now: Date = new Date()): string {
  const { year, month } = getISTYearAndMonth(now);
  const startYear = month >= 6 ? year : year - 1;
  return formatAY(startYear);
}

/**
 * Returns 4 consecutive Academic Year options:
 *   [currentStart - 2, currentStart - 1, currentStart, currentStart + 1]
 * If `existingValue` is non-empty and outside that 4-option window, it is included
 * so editing legacy batches preserves their current value.
 */
export function getAcademicYearOptions(
  existingValue?: string | null,
  now: Date = new Date(),
): string[] {
  const current = getCurrentAcademicYearIST(now);
  const currentStart = parseInt(current.slice(0, 4), 10);
  const options = [
    formatAY(currentStart - 2),
    formatAY(currentStart - 1),
    formatAY(currentStart),
    formatAY(currentStart + 1),
  ];

  const trimmed = existingValue?.trim();
  if (trimmed && !options.includes(trimmed)) {
    return [...options, trimmed].sort();
  }
  return options;
}

/**
 * EDGE-050: Formats a class/batch name with its academic year without duplication.
 * - If academicYear is null/empty -> returns batchName.
 * - If batchName already contains academicYear (case-insensitive) -> returns batchName unchanged.
 * - Otherwise -> returns `${batchName} (${academicYear})`.
 */
export function formatClassLabel(
  batchName: string,
  academicYear?: string | null,
): string {
  const name = batchName ?? '';
  const ay = academicYear?.trim();
  if (!ay) return name;
  if (name.toLowerCase().includes(ay.toLowerCase())) {
    return name;
  }
  return `${name} (${ay})`;
}

/**
 * Detects whether a batch/class name already contains an embedded academic year
 * pattern (e.g., "2026-27") so forms can show a soft non-blocking warning.
 */
export function hasEmbeddedAcademicYear(batchName: string): boolean {
  return /\b20\d{2}-\d{2}\b/.test(batchName);
}
