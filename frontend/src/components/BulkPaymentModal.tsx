import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertCircle,
  CalendarDays,
  CheckCircle2,
  Download,
  IndianRupee,
  Layers,
  Loader2,
  RefreshCw,
  Send,
} from 'lucide-react';
import { ApiError } from '../api/client';
import {
  feesApi,
  notificationsApi,
  settingsApi,
  studentFeeOverridesApi,
  studentsApi,
} from '../api/endpoints';
import { useAuth } from '../context/AuthContext';
import { useWhatsAppAutomation } from '../hooks/useWhatsAppAutomation';
import type {
  BulkFeeReceiptResponse,
  FeeHead,
  NotificationStatus,
  PaymentMode,
} from '../types/api';
import { formatClassLabel } from '../utils/academicYear';
import {
  buildMonthlyAndAdvanceRows,
  getAcademicYearInfo,
  nextFeeMonth,
  round2,
  type ChecklistRow,
} from '../utils/bulkPaymentRows';
import { formatFeeMonth } from '../utils/dateFormat';
import { getApiErrorMessage } from '../utils/errors';
import { formatINR, currentMonthIST, todayIST, YMD_REGEX } from '../utils/format';
import { makeNotificationIdempotencyKey } from '../utils/whatsappStatus';
import { Modal } from './Modal';
import { useToast } from './Toast';
import { WhatsAppStatusBadge } from './WhatsAppStatusBadge';

function makeIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `bulk-${crypto.randomUUID()}`.slice(0, 100);
  }
  return `bulk-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`.slice(0, 100);
}

export interface BulkPaymentTarget {
  student_id: string;
  student_code: string;
  full_name: string;
  batch_id: string;
  batch_name: string;
  batch_academic_year?: string | null;
  fee_month: string;
  amount_due?: number;
  balance_remaining?: number;
  fee_head_id?: string;
  is_grouped_target?: boolean;
  prefill_items?: Array<{ fee_head_id: string; fee_month: string }>;
}

const EMPTY_FEE_HEADS: FeeHead[] = [];

export function BulkPaymentModal({
  target,
  feeHeads = EMPTY_FEE_HEADS,
  isSchoolMode,
  isAdmin,
  onClose,
  onSuccess,
}: {
  target: BulkPaymentTarget | null;
  feeHeads?: FeeHead[];
  isSchoolMode: boolean;
  isAdmin: boolean;
  onClose: () => void;
  onSuccess: (res: BulkFeeReceiptResponse) => void;
}) {
  const { hasRole } = useAuth();
  const { active: waAutomationActive } = useWhatsAppAutomation();
  const canQueryPriorDues = hasRole('admin', 'operator', 'viewer');
  const canSendAutoReceipt =
    waAutomationActive && hasRole('admin', 'operator');
  const { showToast } = useToast();
  const idempotencyRef = useRef<{ fingerprint: string; key: string } | null>(null);
  const waReceiptIdemRef = useRef<string | null>(null);

  const [waReceiptSending, setWaReceiptSending] = useState(false);
  const [waReceiptStatus, setWaReceiptStatus] = useState<{
    status: NotificationStatus;
    errorCode?: string | null;
    excludedVoidedCount?: number;
  } | null>(null);
  const [waReceiptError, setWaReceiptError] = useState<string | null>(null);

  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [items, setItems] = useState<ChecklistRow[]>([]);
  const [academicYear, setAcademicYear] = useState('');
  const [nonBillingSkippedCount, setNonBillingSkippedCount] = useState(0);
  const [tuitionRate, setTuitionRate] = useState<number | null>(null);

  // Shared payment fields
  const [paymentMode, setPaymentMode] = useState<PaymentMode>('UPI');
  const [transactionRefNo, setTransactionRefNo] = useState('');
  const [paymentDate, setPaymentDate] = useState(todayIST());
  const [remarks, setRemarks] = useState('');

  // Submission & confirmation
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [confirmedResult, setConfirmedResult] = useState<BulkFeeReceiptResponse | null>(null);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);
  const [downloadingCombined, setDownloadingCombined] = useState(false);

  const loadChecklist = useCallback(async (t: BulkPaymentTarget) => {
    setLoading(true);
    setLoadError(null);
    setErrorMsg(null);
    setConfirmedResult(null);

    try {
      // Anchor Pending (<=) vs Advance (>) strictly on the real current IST month (Asia/Kolkata).
      const cutoffMonth = currentMonthIST();
      const { academicYear: ay } = getAcademicYearInfo(cutoffMonth);
      setAcademicYear(ay);

      const activeFeeHeads = feeHeads.filter((h) => h.is_active);
      const tuitionHead = activeFeeHeads.find((h) => h.is_system_default);
      const monthlyHeads = activeFeeHeads.filter((h) => h.is_monthly);
      // API-039 `before_month` is EXCLUSIVE; pass next month so `cutoffMonth` itself is evaluated.
      const priorDuesCutoff = nextFeeMonth(cutoffMonth);

      const [studentRes, nonBillingRes, overridesRes, receiptsRes, ...priorDuesPerHead] =
        await Promise.all([
          studentsApi.get(t.student_id).catch(() => null),
          ay
            ? settingsApi.getNonBillingMonths({ academic_year: ay }).catch(() => ({ items: [] }))
            : Promise.resolve({ items: [] }),
          // Fetch ALL overrides (including is_enrolled=false) so unenroll rows & rate changes resolve per month.
          isAdmin
            ? studentFeeOverridesApi
                .list({ student_id: t.student_id })
                .catch(() => ({ items: [] }))
            : Promise.resolve({ items: [] }),
          feesApi
            .listReceipts({ student_id: t.student_id, page: 1, page_size: 100 })
            .catch(() => ({ items: [] })),
          // Call API-039 strictly for is_monthly === true heads when the user role is allowed by API-039
          // (`admin`, `operator`, `viewer`); teachers (even with can_collect_fees=true) are excluded.
          ...(canQueryPriorDues
            ? monthlyHeads.map((mh) =>
                feesApi
                  .getPriorDues({
                    before_month: priorDuesCutoff,
                    batch_id: t.batch_id,
                    fee_head_id: mh.id,
                  })
                  .catch(() => ({ items: [] })),
              )
            : []),
        ]);

      // Build map from each monthly head's id to this student's own overdue_months from API-039.
      const priorOverdueMonthsByHead: Record<string, string[]> = {};
      if (canQueryPriorDues) {
        for (let idx = 0; idx < monthlyHeads.length; idx++) {
          const mh = monthlyHeads[idx];
          const res = priorDuesPerHead[idx];
          const match = res?.items.find((p) => p.student_id === t.student_id);
          priorOverdueMonthsByHead[mh.id] = match?.overdue_months ?? [];
        }
      }

      // Non-billing months relevant to this institute or student's batch
      const nonBillingSet = new Set<string>();
      for (const nbm of nonBillingRes.items) {
        if (nbm.batch_id === null || nbm.batch_id === t.batch_id) {
          nonBillingSet.add(nbm.fee_month);
        }
      }

      // Determine student's monthly tuition fee rate
      let monthlyTuitionRate = 0;
      if (studentRes) {
        monthlyTuitionRate = Number(studentRes.monthly_fee_amount || 0);
      } else if (tuitionHead && (!t.fee_head_id || t.fee_head_id === tuitionHead.id)) {
        monthlyTuitionRate = Number(t.amount_due || 0);
      }
      setTuitionRate(monthlyTuitionRate);

      // Enrollment month guard so we don't invent prior dues before student joined
      const enrollmentMonth = studentRes?.enrollment_date
        ? studentRes.enrollment_date.slice(0, 7)
        : null;

      const { rows: monthlyAndAdvanceRows, nonBillingSkippedCount: skippedCount } =
        buildMonthlyAndAdvanceRows({
          targetStudentId: t.student_id,
          currentMonth: cutoffMonth,
          targetFeeMonth: t.fee_month,
          targetFeeHeadId: t.fee_head_id,
          targetAmountDue: t.amount_due,
          targetBalanceRemaining: t.balance_remaining,
          isGroupedTarget: Boolean(t.is_grouped_target || (t.prefill_items && t.prefill_items.length > 0)),
          isSchoolMode,
          monthlyTuitionRate,
          enrollmentMonth,
          activeFeeHeads,
          overrides: overridesRes.items,
          priorOverdueMonthsByHead,
          nonBillingMonths: nonBillingSet,
          receipts: receiptsRes.items,
        });

      const nextRows: ChecklistRow[] = [...monthlyAndAdvanceRows];
      setNonBillingSkippedCount(skippedCount);

      // Section 3: One-Time / Term / Annual Heads (is_monthly === false, unchecked by default)
      const oneTimeHeads = activeFeeHeads.filter((h) => !h.is_monthly);
      const oneTimeLedgers = await Promise.all(
        oneTimeHeads.map((fh) =>
          feesApi
            .getLedger({
              fee_month: t.fee_month,
              fee_head_id: fh.id,
              batch_id: t.batch_id,
              search: t.student_code,
              page: 1,
              page_size: 20,
            })
            .then((res) => res.items.find((i) => i.student_id === t.student_id) ?? null)
            .catch(() => null),
        ),
      );

      for (let idx = 0; idx < oneTimeHeads.length; idx++) {
        const fh = oneTimeHeads[idx];
        const match = oneTimeLedgers[idx];
        const expectedAmount = match
          ? round2(Number(match.amount_due || 0))
          : round2(Number(fh.default_amount || 0));
        const paidSoFar = match ? round2(Number(match.total_paid || 0)) : 0;
        const balanceRemaining = match
          ? round2(Math.max(0, Number(match.balance_remaining || 0)))
          : round2(Math.max(0, expectedAmount - paidSoFar));

        let statusTag: 'Exempt' | 'Fully Paid' | undefined;
        if (expectedAmount === 0) {
          statusTag = 'Exempt';
        } else if (balanceRemaining === 0) {
          statusTag = 'Fully Paid';
        }

        nextRows.push({
          key: `onetime:${fh.id}:${t.fee_month}`,
          fee_head_id: fh.id,
          head_name: fh.head_name,
          fee_month: t.fee_month,
          section: 'onetime',
          checked: false,
          amount: statusTag ? '0.00' : balanceRemaining.toFixed(2),
          maxAmount: statusTag ? 0 : balanceRemaining,
          rateHint: expectedAmount,
          expectedAmount,
          paidSoFar,
          statusTag,
        });
      }

      const prefillSet = t.prefill_items?.length
        ? new Set(t.prefill_items.map((p) => `${p.fee_head_id}:${p.fee_month}`))
        : null;
      setItems(
        prefillSet
          ? nextRows.map((row) =>
              row.statusTag
                ? row
                : {
                    ...row,
                    checked:
                      row.checked ||
                      prefillSet.has(`${row.fee_head_id}:${row.fee_month}`),
                  },
            )
          : nextRows,
      );
    } catch (err) {
      setLoadError(err instanceof ApiError ? err.message : 'Unable to load student fee checklist.');
    } finally {
      setLoading(false);
    }
  }, [feeHeads, isAdmin, isSchoolMode, canQueryPriorDues]);

  useEffect(() => {
    idempotencyRef.current = null;
    waReceiptIdemRef.current = null;
    setWaReceiptStatus(null);
    setWaReceiptError(null);
    if (target) {
      setPaymentMode('UPI');
      setTransactionRefNo('');
      setPaymentDate(todayIST());
      setRemarks('');
      void loadChecklist(target);
    } else {
      setItems([]);
      setConfirmedResult(null);
      setErrorMsg(null);
      setLoadError(null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target?.student_id, target?.fee_month, target?.fee_head_id]);

  const pendingItems = useMemo(() => items.filter((i) => i.section === 'pending'), [items]);
  const advanceItems = useMemo(() => items.filter((i) => i.section === 'advance'), [items]);
  const oneTimeItems = useMemo(() => items.filter((i) => i.section === 'onetime'), [items]);

  const allAdvanceChecked =
    advanceItems.length > 0 && advanceItems.every((i) => i.checked);

  const selectedItems = useMemo(
    () => items.filter((i) => i.checked && !i.statusTag),
    [items],
  );

  const grandTotal = useMemo(() => {
    return round2(
      selectedItems.reduce((sum, item) => {
        const val = Number(item.amount);
        return sum + (Number.isFinite(val) && val > 0 ? val : 0);
      }, 0),
    );
  }, [selectedItems]);

  const toggleItem = (key: string) => {
    setItems((prev) =>
      prev.map((row) => (row.key === key ? { ...row, checked: !row.checked } : row)),
    );
  };

  const updateItemAmount = (key: string, nextAmount: string) => {
    setItems((prev) =>
      prev.map((row) => (row.key === key ? { ...row, amount: nextAmount } : row)),
    );
  };

  const toggleFullYear = () => {
    const nextState = !allAdvanceChecked;
    setItems((prev) =>
      prev.map((row) =>
        row.section === 'advance' ? { ...row, checked: nextState } : row,
      ),
    );
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!target) return;

    if (selectedItems.length === 0) {
      setErrorMsg('Please select at least one fee item to collect.');
      return;
    }
    if (selectedItems.length > 36) {
      setErrorMsg('A single bulk payment can contain at most 36 items.');
      return;
    }
    if (!YMD_REGEX.test(paymentDate)) {
      setErrorMsg('Payment Date must be a valid YYYY-MM-DD date.');
      return;
    }
    if (transactionRefNo.trim().length > 100) {
      setErrorMsg('Transaction Ref No cannot exceed 100 characters.');
      return;
    }
    if (remarks.trim().length > 500) {
      setErrorMsg('Remarks cannot exceed 500 characters.');
      return;
    }

    const payloadItems: Array<{
      fee_head_id: string;
      fee_month: string;
      amount_paid: number;
    }> = [];

    for (const row of selectedItems) {
      const amt = Number(row.amount);
      if (row.amount.trim() === '' || Number.isNaN(amt) || !Number.isFinite(amt) || amt <= 0) {
        setErrorMsg(
          `Enter a valid amount greater than ₹0 for ${row.head_name} (${formatFeeMonth(row.fee_month)}).`,
        );
        return;
      }
      if (amt > 1000000) {
        setErrorMsg(`Amount for ${row.head_name} cannot exceed ₹10,00,000.`);
        return;
      }
      if (row.maxAmount !== undefined && amt > row.maxAmount + 0.001) {
        setErrorMsg(
          `Amount for ${row.head_name} (${formatFeeMonth(row.fee_month)}) cannot exceed remaining balance (${formatINR(row.maxAmount)}).`,
        );
        return;
      }
      payloadItems.push({
        fee_head_id: row.fee_head_id,
        fee_month: row.fee_month,
        amount_paid: round2(amt),
      });
    }

    const normalizedRef = paymentMode === 'Cash' ? null : transactionRefNo.trim() || null;
    const normalizedRemarks = remarks.trim() || undefined;
    const payloadFingerprint = JSON.stringify({
      student_id: target.student_id,
      payment_mode: paymentMode,
      transaction_ref_no: normalizedRef,
      payment_date: paymentDate,
      remarks: normalizedRemarks ?? null,
      items: payloadItems,
    });
    const idempotencyKey =
      idempotencyRef.current?.fingerprint === payloadFingerprint
        ? idempotencyRef.current.key
        : makeIdempotencyKey();
    idempotencyRef.current = { fingerprint: payloadFingerprint, key: idempotencyKey };

    setSubmitting(true);
    setErrorMsg(null);
    try {
      const res = await feesApi.createBulkReceipts({
        student_id: target.student_id,
        payment_mode: paymentMode,
        transaction_ref_no: normalizedRef,
        payment_date: paymentDate,
        remarks: normalizedRemarks,
        idempotency_key: idempotencyKey,
        items: payloadItems,
      });
      idempotencyRef.current = null;
      setConfirmedResult(res);
      showToast(
        `${res.receipt_count} receipt${res.receipt_count === 1 ? '' : 's'} created (${formatINR(res.total_paid)}).`,
        'success',
      );
      onSuccess(res);
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 400 && err.errorCode === 'OVERPAYMENT_EXCEEDS_BALANCE') {
          setErrorMsg(`Overpayment rejected: ${err.message}`);
        } else {
          setErrorMsg(
            getApiErrorMessage(err, {
              path: '/api/v1/fees/receipts/bulk',
              fallback: err.message,
            }),
          );
        }
      } else {
        setErrorMsg('Failed to record bulk payment. Please try again.');
      }
    } finally {
      setSubmitting(false);
    }
  };

  const handleDownloadPdf = async (receiptId: string, receiptNo: string) => {
    setDownloadingId(receiptId);
    try {
      await feesApi.downloadReceiptPdf(receiptId, receiptNo);
    } catch (err) {
      showToast(
        err instanceof ApiError ? err.message : 'Unable to download receipt PDF.',
        'error',
      );
    } finally {
      setDownloadingId(null);
    }
  };

  const handleSendAutoReceiptWhatsApp = async (isRetry = false) => {
    if (!canSendAutoReceipt || !confirmedResult || waReceiptSending) return;
    const groupKey = confirmedResult.payment_group_key ?? null;
    const singleReceiptId =
      !groupKey && confirmedResult.receipts.length === 1
        ? confirmedResult.receipts[0].id
        : null;
    if (!groupKey && !singleReceiptId) return;

    const idemKey =
      isRetry || !waReceiptIdemRef.current
        ? makeNotificationIdempotencyKey('rcptwa')
        : waReceiptIdemRef.current;
    waReceiptIdemRef.current = idemKey;

    setWaReceiptSending(true);
    setWaReceiptError(null);
    try {
      const res = await notificationsApi.sendFeeReceipt({
        ...(groupKey ? { payment_group_key: groupKey } : { receipt_id: singleReceiptId }),
        idempotency_key: idemKey,
      });
      waReceiptIdemRef.current = null;
      setWaReceiptStatus({
        status: res.status,
        errorCode: res.error_code,
        excludedVoidedCount: res.excluded_voided_count,
      });
      if (res.status === 'sent') {
        showToast(
          res.excluded_voided_count > 0
            ? `WhatsApp receipt sent (text only), excluding ${res.excluded_voided_count} voided receipt(s).`
            : 'WhatsApp receipt sent (text only, awaiting delivery).',
          'success',
        );
      } else {
        showToast('Automated WhatsApp receipt failed to send.', 'error');
      }
    } catch (err) {
      if (err instanceof ApiError && (err.status === 408 || err.status === 0)) {
        setWaReceiptError('Request took too long — refresh delivery status before retrying.');
      } else {
        waReceiptIdemRef.current = null;
        setWaReceiptError(
          getApiErrorMessage(err, {
            path: '/api/v1/notifications/whatsapp/fee-receipt',
            fallback: 'Unable to send WhatsApp receipt.',
          }),
        );
      }
    } finally {
      setWaReceiptSending(false);
    }
  };

  const handleDownloadCombinedPdf = async () => {
    if (!confirmedResult || !target) return;
    setDownloadingCombined(true);
    try {
      await feesApi.downloadBulkReceiptPdf(
        confirmedResult.receipts.map((r) => r.id),
        target.student_code,
      );
    } catch (err) {
      showToast(
        err instanceof ApiError ? err.message : 'Unable to download combined receipt PDF.',
        'error',
      );
    } finally {
      setDownloadingCombined(false);
    }
  };

  const renderRow = (row: ChecklistRow) => {
    const isLocked = Boolean(row.statusTag);
    return (
      <div
        key={row.key}
        className={`flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 rounded-xl border px-3.5 py-2.5 transition-colors ${
          isLocked
            ? 'border-slate-200 bg-slate-50/80 opacity-80'
            : row.checked
              ? 'border-brand-300 bg-brand-50/40'
              : 'border-slate-200 bg-white hover:bg-slate-50/70'
        }`}
      >
        <label
          className={`flex items-start sm:items-center gap-3 flex-1 min-w-0 min-h-[44px] ${
            isLocked ? 'cursor-default' : 'cursor-pointer'
          }`}
        >
          <input
            type="checkbox"
            checked={!isLocked && row.checked}
            disabled={isLocked}
            onChange={() => !isLocked && toggleItem(row.key)}
            className="mt-1 sm:mt-0 h-4 w-4 rounded border-slate-300 text-brand-600 focus:ring-brand-600 shrink-0 disabled:opacity-50"
          />
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-sm font-semibold text-slate-900 break-words">
                {row.head_name}
              </span>
              {row.section !== 'onetime' && (
                <span className="text-xs font-medium text-slate-600">
                  • {formatFeeMonth(row.fee_month)}
                </span>
              )}
              {row.isOverdue && (
                <span className="inline-flex items-center px-1.5 py-0.5 rounded-full text-[10px] font-semibold bg-amber-100 text-amber-800 border border-amber-200">
                  Overdue
                </span>
              )}
              {row.statusTag === 'Fully Paid' && (
                <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-semibold bg-emerald-100 text-emerald-800 border border-emerald-200">
                  Fully Paid
                </span>
              )}
              {row.statusTag === 'Exempt' && (
                <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-semibold bg-slate-200 text-slate-700 border border-slate-300">
                  Exempt
                </span>
              )}
            </div>
            {row.section === 'onetime' ? (
              <p className="text-[11px] text-slate-500">
                Due: {formatINR(row.expectedAmount ?? 0)} | Paid so far:{' '}
                {formatINR(row.paidSoFar ?? 0)} | Remaining:{' '}
                {formatINR(row.maxAmount ?? 0)}
              </p>
            ) : row.maxAmount !== undefined ? (
              <p className="text-[11px] text-slate-500">
                Balance due: {formatINR(row.maxAmount)}
              </p>
            ) : null}
          </div>
        </label>

        {!isLocked && (
          <div className="flex items-center gap-2 pl-7 sm:pl-0 shrink-0">
            <span className="text-xs font-medium text-slate-500">₹</span>
            <input
              type="number"
              step="0.01"
              min="0.01"
              max={row.maxAmount !== undefined ? row.maxAmount : 1000000}
              aria-label={`Amount for ${row.head_name} ${formatFeeMonth(row.fee_month)}`}
              disabled={!row.checked}
              value={row.amount}
              onChange={(e) => updateItemAmount(row.key, e.target.value)}
              className="w-28 rounded-lg border border-slate-300 bg-white px-2.5 min-h-[40px] text-sm font-semibold text-slate-900 text-right disabled:bg-slate-100 disabled:text-slate-400"
            />
          </div>
        )}
      </div>
    );
  };

  return (
    <Modal
      isOpen={target !== null}
      onClose={onClose}
      title={confirmedResult ? 'Payment Confirmed' : 'Pay Full / Bulk'}
      subtitle={
        target
          ? `${target.full_name} (${target.student_code}) • ${formatClassLabel(target.batch_name, target.batch_academic_year)}`
          : undefined
      }
      maxWidthClass="max-w-3xl"
    >
      {confirmedResult ? (
        <div className="space-y-4">
          <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-4 flex items-start gap-3">
            <CheckCircle2 className="h-5 w-5 text-emerald-600 shrink-0 mt-0.5" />
            <div>
              <p className="text-sm font-semibold text-emerald-900">
                {confirmedResult.receipt_count}{' '}
                {confirmedResult.receipt_count === 1 ? 'receipt' : 'receipts'} recorded
                successfully
              </p>
              <p className="text-xs text-emerald-800 mt-0.5">
                Total collected: <span className="font-bold">{formatINR(confirmedResult.total_paid)}</span>. The Fee Ledger has been updated behind this dialog.
              </p>
            </div>
          </div>

          <button
            type="button"
            disabled={downloadingCombined}
            onClick={() => void handleDownloadCombinedPdf()}
            className="w-full inline-flex items-center justify-center gap-2 rounded-xl bg-brand-600 px-4 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60 shadow-sm"
          >
            {downloadingCombined ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Download className="h-4 w-4" />
            )}
            {downloadingCombined ? 'Generating Combined PDF...' : 'Download Combined Receipt (PDF)'}
          </button>

          {canSendAutoReceipt &&
            (confirmedResult.payment_group_key || confirmedResult.receipts.length === 1) && (
              <div className="rounded-xl border border-indigo-200 bg-indigo-50/50 p-3 space-y-2">
                {waReceiptStatus ? (
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <WhatsAppStatusBadge
                      status={waReceiptStatus.status}
                      errorCode={waReceiptStatus.errorCode}
                      retrying={waReceiptSending}
                      onRetry={() => void handleSendAutoReceiptWhatsApp(true)}
                    />
                    {(waReceiptStatus.excludedVoidedCount ?? 0) > 0 && (
                      <span className="text-[11px] font-medium text-slate-600">
                        Sent excluding {waReceiptStatus.excludedVoidedCount} voided receipt
                        {waReceiptStatus.excludedVoidedCount === 1 ? '' : 's'}
                      </span>
                    )}
                  </div>
                ) : (
                  <button
                    type="button"
                    disabled={waReceiptSending}
                    onClick={() => void handleSendAutoReceiptWhatsApp(false)}
                    className="w-full inline-flex items-center justify-center gap-2 rounded-xl border border-indigo-300 bg-white px-4 min-h-[44px] text-sm font-semibold text-indigo-800 hover:bg-indigo-50 disabled:opacity-60"
                  >
                    <Send className="h-4 w-4" />
                    {waReceiptSending
                      ? 'Sending...'
                      : 'Send Receipt on WhatsApp (Text Only)'}
                  </button>
                )}
                {waReceiptError && (
                  <p role="alert" className="text-xs text-rose-700">
                    {waReceiptError}
                  </p>
                )}
              </div>
            )}

          <div className="space-y-2 max-h-[50vh] overflow-y-auto pr-1">
            {confirmedResult.receipts.map((r) => (
              <div
                key={r.id}
                className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white p-3"
              >
                <div className="min-w-0">
                  <p className="text-sm font-semibold text-slate-900 font-mono">
                    {r.receipt_no}
                  </p>
                  <p className="text-xs text-slate-600 mt-0.5">
                    {r.head_name || 'Fee'} • {formatFeeMonth(r.fee_month)} •{' '}
                    <span className="font-semibold text-emerald-700">
                      {formatINR(r.amount_paid)}
                    </span>
                  </p>
                </div>
                <button
                  type="button"
                  disabled={downloadingId === r.id}
                  onClick={() => void handleDownloadPdf(r.id, r.receipt_no)}
                  className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-60 shrink-0"
                >
                  <Download className="h-4 w-4" />
                  {downloadingId === r.id ? 'Downloading...' : 'Download PDF'}
                </button>
              </div>
            ))}
          </div>

          <div className="flex justify-end pt-2 border-t border-slate-200">
            <button
              type="button"
              onClick={onClose}
              className="rounded-xl bg-brand-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700"
            >
              Done
            </button>
          </div>
        </div>
      ) : loading ? (
        <div className="py-12 flex flex-col items-center justify-center gap-3 text-slate-600">
          <Loader2 className="h-6 w-6 animate-spin text-brand-600" />
          <p className="text-sm">Loading pending dues and fee heads...</p>
        </div>
      ) : loadError ? (
        <div className="space-y-4">
          <div
            role="alert"
            className="flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-3 text-sm text-rose-800"
          >
            <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
            <span>{loadError}</span>
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-medium text-slate-700"
            >
              Close
            </button>
            <button
              type="button"
              onClick={() => target && void loadChecklist(target)}
              className="inline-flex items-center gap-1.5 rounded-xl bg-brand-600 px-4 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700"
            >
              <RefreshCw className="h-4 w-4" />
              Retry
            </button>
          </div>
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-5">
          {errorMsg && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800"
            >
              <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
              <span>{errorMsg}</span>
            </div>
          )}

          {isSchoolMode && tuitionRate === 0 && (
            <div className="rounded-xl border border-indigo-200 bg-indigo-50 px-3.5 py-2.5 text-xs text-indigo-800">
              Tuition Fee is ₹0 for this student in school mode, so monthly Tuition Fee rows are omitted.
            </div>
          )}

          {/* Section 1: Pending / Overdue Monthly Items */}
          <section className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-600 flex items-center gap-1.5">
                <IndianRupee className="h-3.5 w-3.5 text-amber-600" />
                Pending / Overdue Monthly Items ({pendingItems.length})
              </h3>
            </div>
            {pendingItems.length === 0 ? (
              <p className="rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-3 text-xs text-slate-500">
                No unpaid or partially paid monthly items found for this period.
              </p>
            ) : (
              <div className="space-y-2">{pendingItems.map(renderRow)}</div>
            )}
          </section>

          {/* Section 2: Advance / Remaining Months of Academic Year */}
          <section className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-xs font-bold uppercase tracking-wider text-slate-600 flex items-center gap-1.5">
                  <CalendarDays className="h-3.5 w-3.5 text-brand-600" />
                  Advance / Remaining Months {academicYear ? `(AY ${academicYear})` : ''} (
                  {advanceItems.length})
                </h3>
                {nonBillingSkippedCount > 0 && (
                  <p className="text-[11px] text-slate-500 mt-0.5">
                    Skipped {nonBillingSkippedCount} non-billing month
                    {nonBillingSkippedCount === 1 ? '' : 's'}.
                  </p>
                )}
              </div>
              {advanceItems.length > 0 && (
                <button
                  type="button"
                  onClick={toggleFullYear}
                  className={`rounded-lg border px-3 min-h-[36px] text-xs font-semibold transition-colors ${
                    allAdvanceChecked
                      ? 'border-brand-300 bg-brand-100 text-brand-800 hover:bg-brand-200'
                      : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-50'
                  }`}
                >
                  {allAdvanceChecked ? 'Unselect Full Year' : 'Select Full Year'}
                </button>
              )}
            </div>
            {advanceItems.length === 0 ? (
              <p className="rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-3 text-xs text-slate-500">
                No remaining advance billable months available in the current academic year.
              </p>
            ) : (
              <div className="space-y-2 max-h-56 overflow-y-auto pr-1">
                {advanceItems.map(renderRow)}
              </div>
            )}
          </section>

          {/* Section 3: One-Time / Term / Annual Heads */}
          <section className="space-y-2">
            <h3 className="text-xs font-bold uppercase tracking-wider text-slate-600 flex items-center gap-1.5">
              <Layers className="h-3.5 w-3.5 text-indigo-600" />
              One-Time / Term / Annual Heads ({oneTimeItems.length})
            </h3>
            {oneTimeItems.length === 0 ? (
              <p className="rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-3 text-xs text-slate-500">
                No active one-time, term, or annual fee heads configured.
              </p>
            ) : (
              <div className="space-y-2">{oneTimeItems.map(renderRow)}</div>
            )}
          </section>

          {/* Shared Payment Details */}
          <section className="space-y-3 pt-3 border-t border-slate-200">
            <div
              className={`grid grid-cols-1 gap-3 ${
                paymentMode === 'Cash' ? 'sm:grid-cols-2' : 'sm:grid-cols-3'
              }`}
            >
              <div>
                <label htmlFor="bulk-mode" className="block text-xs font-medium text-slate-700 mb-1">
                  Payment Mode <span className="text-rose-600">*</span>
                </label>
                <select
                  id="bulk-mode"
                  value={paymentMode}
                  onChange={(e) => {
                    const nextMode = e.target.value as PaymentMode;
                    setPaymentMode(nextMode);
                    if (nextMode === 'Cash') {
                      setTransactionRefNo('');
                    }
                  }}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm"
                >
                  <option value="UPI">UPI</option>
                  <option value="Cash">Cash</option>
                  <option value="Bank Transfer">Bank Transfer</option>
                </select>
              </div>

              <div>
                <label htmlFor="bulk-date" className="block text-xs font-medium text-slate-700 mb-1">
                  Payment Date <span className="text-rose-600">*</span>
                </label>
                <input
                  id="bulk-date"
                  type="date"
                  required
                  value={paymentDate}
                  onChange={(e) => setPaymentDate(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 px-3 min-h-[44px] text-sm"
                />
              </div>

              {paymentMode !== 'Cash' && (
                <div>
                  <label htmlFor="bulk-ref" className="block text-xs font-medium text-slate-700 mb-1">
                    Transaction Ref No <span className="text-slate-400">(Optional)</span>
                  </label>
                  <input
                    id="bulk-ref"
                    type="text"
                    maxLength={100}
                    placeholder={
                      paymentMode === 'UPI' ? 'UPI UTR / Ref No' : 'Bank Ref / NEFT'
                    }
                    value={transactionRefNo}
                    onChange={(e) => setTransactionRefNo(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 px-3 min-h-[44px] text-sm"
                  />
                </div>
              )}
            </div>

            <div>
              <label htmlFor="bulk-remarks" className="block text-xs font-medium text-slate-700 mb-1">
                Remarks <span className="text-slate-400">(Optional)</span>
              </label>
              <input
                id="bulk-remarks"
                type="text"
                maxLength={500}
                placeholder="e.g., Paid full academic year in advance"
                value={remarks}
                onChange={(e) => setRemarks(e.target.value)}
                className="w-full rounded-xl border border-slate-300 px-3 min-h-[44px] text-sm"
              />
            </div>
          </section>

          {/* Grand Total & Submit */}
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 rounded-xl bg-slate-900 text-white px-4 py-3">
            <div>
              <p className="text-[11px] uppercase tracking-wider text-slate-300">
                Grand Total ({selectedItems.length} item{selectedItems.length === 1 ? '' : 's'})
              </p>
              <p className="text-xl font-bold">{formatINR(grandTotal)}</p>
            </div>
            <div className="flex flex-col-reverse sm:flex-row gap-2">
              <button
                type="button"
                onClick={onClose}
                disabled={submitting}
                className="rounded-xl border border-slate-600 bg-transparent px-4 min-h-[44px] text-sm font-medium text-slate-100 hover:bg-slate-800 disabled:opacity-60"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={submitting || selectedItems.length === 0}
                className="rounded-xl bg-brand-500 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-600 disabled:opacity-50"
              >
                {submitting ? 'Processing...' : `Collect ${formatINR(grandTotal)}`}
              </button>
            </div>
          </div>
        </form>
      )}
    </Modal>
  );
}
