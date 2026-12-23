import type { FeeHead, StudentFeeOverride } from '../types/api';

export interface ChecklistRow {
  key: string;
  fee_head_id: string;
  head_name: string;
  fee_month: string;
  section: 'pending' | 'advance' | 'onetime';
  isOverdue?: boolean;
  checked: boolean;
  amount: string;
  maxAmount?: number;
  rateHint?: number;
  expectedAmount?: number;
  paidSoFar?: number;
  statusTag?: 'Exempt' | 'Fully Paid';
}

export interface ReceiptPaidEntry {
  fee_head_id?: string | null;
  fee_month: string;
  amount_paid: number;
  discount_amount?: number;
  status: string;
}

export interface BuildMonthlyRowsInput {
  targetStudentId: string;
  /** Real current IST month (YYYY-MM) from `currentMonthIST()`. Anchors Pending (<=) vs Advance (>). */
  currentMonth: string;
  targetFeeMonth: string;
  targetFeeHeadId?: string;
  targetAmountDue?: number;
  targetBalanceRemaining?: number;
  /** True when opened from a grouped/multi-item caller (e.g. Dashboard overdue row). Never applies targetBalanceRemaining. */
  isGroupedTarget?: boolean;
  isSchoolMode: boolean;
  monthlyTuitionRate: number;
  enrollmentMonth: string | null;
  activeFeeHeads: FeeHead[];
  overrides: StudentFeeOverride[];
  /** Map from `fee_head_id` to that head's `overdue_months` returned by API-039 (`getPriorDues`). */
  priorOverdueMonthsByHead: Record<string, string[]>;
  nonBillingMonths: Iterable<string>;
  receipts: ReceiptPaidEntry[];
}

export function round2(n: number): number {
  return Math.round((n + Number.EPSILON) * 100) / 100;
}

/**
 * Returns the next calendar month in YYYY-MM format (e.g. "2026-12" -> "2027-01").
 * Useful for API-039 `before_month`, which is EXCLUSIVE.
 */
export function nextFeeMonth(ym: string): string {
  const [yStr, mStr] = ym.split('-');
  const y = Number(yStr);
  const m = Number(mStr);
  if (!Number.isInteger(y) || !Number.isInteger(m) || m < 1 || m > 12) {
    return ym;
  }
  if (m === 12) {
    return `${y + 1}-01`;
  }
  return `${y}-${String(m + 1).padStart(2, '0')}`;
}

/**
 * Derive Indian academic session (Jun–May) string & remaining months after refMonth.
 * month >= 6 -> through (YYYY+1)-05; month <= 5 -> through YYYY-05.
 */
export function getAcademicYearInfo(refMonth: string): {
  academicYear: string;
  remainingMonths: string[];
} {
  const [yStr, mStr] = refMonth.split('-');
  const y = Number(yStr);
  const m = Number(mStr);
  if (!Number.isInteger(y) || !Number.isInteger(m) || m < 1 || m > 12) {
    return { academicYear: '', remainingMonths: [] };
  }
  const startYear = m >= 6 ? y : y - 1;
  const endYear = startYear + 1;
  const academicYear = `${startYear}-${String(endYear).slice(-2)}`;

  const allMonths: string[] = [];
  for (let i = 0; i < 12; i++) {
    const mm = ((5 + i) % 12) + 1;
    const yy = mm >= 6 ? startYear : endYear;
    allMonths.push(`${yy}-${String(mm).padStart(2, '0')}`);
  }
  const remainingMonths = allMonths.filter((ym) => ym > refMonth);
  return { academicYear, remainingMonths };
}

/**
 * Returns the latest override row for `feeHeadId` whose `effective_from <= YYYY-MM-01`,
 * sorted by `effective_from` descending with `created_at` descending as tie-breaker.
 */
export function resolveEffectiveOverrideForMonth(
  overrides: StudentFeeOverride[],
  feeHeadId: string,
  month: string,
): StudentFeeOverride | null {
  const monthStart = `${month}-01`;
  const candidates = overrides.filter((ov) => {
    if (ov.fee_head_id !== feeHeadId) return false;
    const eff = (ov.effective_from ?? '').slice(0, 10);
    return eff !== '' && eff <= monthStart;
  });
  if (candidates.length === 0) return null;

  candidates.sort((a, b) => {
    const effA = (a.effective_from ?? '').slice(0, 10);
    const effB = (b.effective_from ?? '').slice(0, 10);
    if (effA !== effB) return effB.localeCompare(effA);
    const createdA = a.created_at ?? '';
    const createdB = b.created_at ?? '';
    return createdB.localeCompare(createdA);
  });

  return candidates[0];
}

/**
 * Pure builder for Bulk Payment monthly pending + advance rows.
 *
 * Key invariants:
 * - Never crosses every pending month with every head.
 * - Each active monthly head (`is_monthly === true`) builds its pending rows strictly
 *   from its own `priorOverdueMonthsByHead[head.id]` list (returned by API-039 with `fee_head_id`).
 * - Override rates and enrollment state are resolved per-month using the latest override row
 *   with `effective_from <= YYYY-MM-01` (tie-break `created_at` desc).
 * - Unenroll rows (`is_enrolled === false`) exclude that month and subsequent months
 *   unless a non-voided receipt/prior-due already exists for that month.
 */
export function buildMonthlyAndAdvanceRows(input: BuildMonthlyRowsInput): {
  rows: ChecklistRow[];
  nonBillingSkippedCount: number;
} {
  const {
    currentMonth,
    targetFeeMonth,
    targetFeeHeadId,
    targetAmountDue,
    targetBalanceRemaining,
    isGroupedTarget = false,
    isSchoolMode,
    monthlyTuitionRate,
    enrollmentMonth,
    activeFeeHeads,
    overrides,
    priorOverdueMonthsByHead,
    nonBillingMonths,
    receipts,
  } = input;

  const cutoffMonth = currentMonth || targetFeeMonth;
  const tuitionHead = activeFeeHeads.find((h) => h.is_system_default);
  const monthlyHeads = activeFeeHeads.filter((h) => h.is_monthly);
  const nonBillingSet = new Set(nonBillingMonths);

  // Build map of already-paid amounts (excluding Voided) per `${fee_head_id}:${fee_month}`
  const paidMap = new Map<string, number>();
  for (const r of receipts) {
    if (r.status === 'Voided') continue;
    const headId = r.fee_head_id ?? tuitionHead?.id ?? '';
    const k = `${headId}:${r.fee_month}`;
    const prev = paidMap.get(k) ?? 0;
    paidMap.set(k, round2(prev + Number(r.amount_paid || 0) + Number(r.discount_amount || 0)));
  }

  // Zero-tuition guard in school mode
  const includeTuition =
    Boolean(tuitionHead) &&
    !(isSchoolMode && monthlyTuitionRate === 0) &&
    monthlyTuitionRate > 0;

  const pendingRows: ChecklistRow[] = [];
  const addedPendingKeys = new Set<string>();

  for (const mh of monthlyHeads) {
    const isTuition = Boolean(tuitionHead && mh.id === tuitionHead.id);
    if (isTuition && !includeTuition) continue;

    // Pending months for THIS head come strictly from THIS head's API-039 overdue_months.
    const headMonthSet = new Set<string>();
    for (const pm of priorOverdueMonthsByHead[mh.id] ?? []) {
      if (pm <= cutoffMonth && !nonBillingSet.has(pm) && (!enrollmentMonth || pm >= enrollmentMonth)) {
        headMonthSet.add(pm);
      }
    }

    // Preserve current IST month for Tuition when API-039 wasn't queried (e.g. teacher) or returned empty.
    if (
      isTuition &&
      !nonBillingSet.has(cutoffMonth) &&
      (!enrollmentMonth || cutoffMonth >= enrollmentMonth) &&
      (priorOverdueMonthsByHead[mh.id] === undefined ||
        priorOverdueMonthsByHead[mh.id].length === 0)
    ) {
      headMonthSet.add(cutoffMonth);
    }

    // Single-row fallback: if modal was opened directly on this monthly head with balance > 0
    // and API-039 did not return it, include targetFeeMonth (never for grouped targets).
    if (
      !isGroupedTarget &&
      !isTuition &&
      targetFeeHeadId === mh.id &&
      !nonBillingSet.has(targetFeeMonth) &&
      targetFeeMonth <= cutoffMonth &&
      (targetBalanceRemaining ?? 0) > 0
    ) {
      headMonthSet.add(targetFeeMonth);
    }

    const headMonths = Array.from(headMonthSet).sort();

    for (const month of headMonths) {
      let rate: number;
      if (isTuition) {
        rate = monthlyTuitionRate;
      } else {
        const effOv = resolveEffectiveOverrideForMonth(overrides, mh.id, month);
        if (effOv && effOv.is_enrolled) {
          rate = Number(effOv.amount || 0);
        } else if (
          !isGroupedTarget &&
          targetFeeHeadId === mh.id &&
          month === targetFeeMonth &&
          (targetAmountDue ?? 0) > 0
        ) {
          rate = Number(targetAmountDue);
        } else {
          // Do not invent a charge when there is no active enrolled override.
          continue;
        }
      }

      if (rate <= 0) continue;

      // Apply targetBalanceRemaining ONLY on an exact, non-grouped (fee_head_id, fee_month) match.
      // Never apply a grouped total or a non-Tuition head's balance onto Tuition Fee or another head.
      const isExactSingleTargetMatch =
        !isGroupedTarget &&
        targetBalanceRemaining !== undefined &&
        Boolean(targetFeeHeadId) &&
        targetFeeHeadId === mh.id &&
        month === targetFeeMonth;

      let balance: number;
      if (isExactSingleTargetMatch) {
        balance = round2(Math.max(0, targetBalanceRemaining));
      } else {
        const paid = paidMap.get(`${mh.id}:${month}`) ?? 0;
        balance = round2(Math.max(0, rate - paid));
      }

      if (balance > 0) {
        const rowKey = `pending:${mh.id}:${month}`;
        if (!addedPendingKeys.has(rowKey)) {
          addedPendingKeys.add(rowKey);
          pendingRows.push({
            key: rowKey,
            fee_head_id: mh.id,
            head_name: mh.head_name,
            fee_month: month,
            section: 'pending',
            isOverdue: month < cutoffMonth,
            checked: true,
            amount: balance.toFixed(2),
            maxAmount: balance,
            rateHint: rate,
          });
        }
      }
    }
  }

  // Sort pending rows chronologically by month, then Tuition first / head name.
  pendingRows.sort((a, b) => {
    if (a.fee_month !== b.fee_month) return a.fee_month.localeCompare(b.fee_month);
    const aIsTuition = tuitionHead?.id === a.fee_head_id ? 0 : 1;
    const bIsTuition = tuitionHead?.id === b.fee_head_id ? 0 : 1;
    if (aIsTuition !== bIsTuition) return aIsTuition - bIsTuition;
    return a.head_name.localeCompare(b.head_name);
  });

  // Section 2: Advance / remaining months of academic year strictly AFTER current IST month (unchecked by default)
  const { remainingMonths } = getAcademicYearInfo(cutoffMonth);
  const advanceRows: ChecklistRow[] = [];
  let nonBillingSkippedCount = 0;

  for (const month of remainingMonths) {
    if (nonBillingSet.has(month)) {
      nonBillingSkippedCount += 1;
      continue;
    }

    for (const mh of monthlyHeads) {
      const isTuition = Boolean(tuitionHead && mh.id === tuitionHead.id);
      let rate = 0;
      if (isTuition) {
        if (!includeTuition) continue;
        rate = monthlyTuitionRate;
      } else {
        const effOv = resolveEffectiveOverrideForMonth(overrides, mh.id, month);
        if (!effOv || !effOv.is_enrolled) continue;
        rate = Number(effOv.amount || 0);
      }

      if (rate <= 0) continue;

      const paid = paidMap.get(`${mh.id}:${month}`) ?? 0;
      const balance = round2(Math.max(0, rate - paid));
      if (balance > 0) {
        advanceRows.push({
          key: `advance:${mh.id}:${month}`,
          fee_head_id: mh.id,
          head_name: mh.head_name,
          fee_month: month,
          section: 'advance',
          checked: false,
          amount: balance.toFixed(2),
          maxAmount: balance,
          rateHint: rate,
        });
      }
    }
  }

  return { rows: [...pendingRows, ...advanceRows], nonBillingSkippedCount };
}
