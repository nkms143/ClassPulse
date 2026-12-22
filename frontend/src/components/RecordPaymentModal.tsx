import React, { useEffect, useRef, useState } from 'react';
import { AlertCircle } from 'lucide-react';
import { ApiError } from '../api/client';
import { feesApi } from '../api/endpoints';
import type { CreateFeeReceiptResponse, FeeHead, PaymentMode } from '../types/api';
import { formatClassLabel } from '../utils/academicYear';
import { formatFeeMonth } from '../utils/dateFormat';
import { getApiErrorMessage } from '../utils/errors';
import { FEE_MONTH_REGEX, formatINR, todayIST, YMD_REGEX } from '../utils/format';
import { Modal } from './Modal';

function makeIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `rcpt-${crypto.randomUUID()}`.slice(0, 100);
  }
  return `rcpt-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`.slice(0, 100);
}

export interface PaymentTarget {
  student_id: string;
  student_code: string;
  full_name: string;
  batch_name: string;
  batch_academic_year?: string | null;
  fee_month: string;
  amount_due: number;
  balance_remaining: number;
  fee_head_id?: string;
}

const EMPTY_FEE_HEADS: FeeHead[] = [];

export function RecordPaymentModal({
  target,
  feeHeads = EMPTY_FEE_HEADS,
  defaultFeeHeadId,
  onClose,
  onSuccess,
}: {
  target: PaymentTarget | null;
  feeHeads?: FeeHead[];
  defaultFeeHeadId?: string;
  onClose: () => void;
  onSuccess: (receipt: CreateFeeReceiptResponse) => void;
}) {
  const idempotencyRef = useRef<{ fingerprint: string; key: string } | null>(null);
  const [selectedFeeHeadId, setSelectedFeeHeadId] = useState('');
  const [amountPaid, setAmountPaid] = useState('');
  const [discountAmount, setDiscountAmount] = useState('0');
  const [discountReason, setDiscountReason] = useState('');
  const [paymentMode, setPaymentMode] = useState<PaymentMode>('UPI');
  const [transactionRefNo, setTransactionRefNo] = useState('');
  const [paymentDate, setPaymentDate] = useState(todayIST());
  const [remarks, setRemarks] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const targetKey = target
    ? `${target.student_id}:${target.fee_month}:${target.fee_head_id ?? ''}:${target.amount_due}:${target.balance_remaining}`
    : '';

  useEffect(() => {
    if (target) {
      const initialHeadId =
        target.fee_head_id ||
        defaultFeeHeadId ||
        feeHeads.find((h) => h.is_system_default)?.id ||
        feeHeads[0]?.id ||
        '';
      setSelectedFeeHeadId(initialHeadId);
      idempotencyRef.current = null;
      setAmountPaid(target.balance_remaining.toFixed(2));
      setDiscountAmount('0');
      setDiscountReason('');
      setPaymentMode('UPI');
      setTransactionRefNo('');
      setPaymentDate(todayIST());
      setRemarks('');
      setErrorMsg(null);
    }
    // Reset form only when opening for a new payment target, never on re-renders
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [targetKey]);

  const selectedFeeHead = feeHeads.find((h) => h.id === selectedFeeHeadId);
  const isNonMonthly = selectedFeeHead ? !selectedFeeHead.is_monthly : false;
  const isTargetHead =
    !selectedFeeHeadId ||
    selectedFeeHeadId === (target?.fee_head_id || defaultFeeHeadId || selectedFeeHeadId);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!target) return;

    if (!FEE_MONTH_REGEX.test(target.fee_month)) {
      setErrorMsg('Fee month must follow YYYY-MM format.');
      return;
    }

    const parsedAmount = Number(amountPaid);
    const parsedDiscount = discountAmount.trim() === '' ? 0 : Number(discountAmount);
    if (!Number.isFinite(parsedAmount) || parsedAmount <= 0 || parsedAmount > 1000000) {
      setErrorMsg('Amount paid must be greater than ₹0 and at most ₹10,00,000.');
      return;
    }
    if (!isNonMonthly && (!Number.isFinite(parsedDiscount) || parsedDiscount < 0 || parsedDiscount > 1000000)) {
      setErrorMsg('Discount / Rebate must be ₹0 or greater and at most ₹10,00,000.');
      return;
    }
    if (
      !isNonMonthly &&
      isTargetHead &&
      parsedAmount + parsedDiscount > target.balance_remaining + 0.001
    ) {
      setErrorMsg(
        `Paying Now + Discount (${formatINR(parsedAmount + parsedDiscount)}) cannot exceed remaining balance (${formatINR(target.balance_remaining)}).`,
      );
      return;
    }
    if (discountReason.trim().length > 255) {
      setErrorMsg('Discount Reason cannot exceed 255 characters.');
      return;
    }
    if (!YMD_REGEX.test(paymentDate) || paymentDate > todayIST()) {
      setErrorMsg('Payment date must be a valid date not in the future.');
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

    const normalizedRef = paymentMode === 'Cash' ? null : transactionRefNo.trim() || null;
    const normalizedRemarks = remarks.trim() || undefined;
    const normalizedAmount = Number(parsedAmount.toFixed(2));
    const normalizedDiscount =
      !isNonMonthly && parsedDiscount > 0 ? Number(parsedDiscount.toFixed(2)) : undefined;
    const normalizedDiscountReason =
      !isNonMonthly && discountReason.trim() ? discountReason.trim() : undefined;

    let idempotencyKeyToSend: string | undefined;
    if (isNonMonthly) {
      const fingerprint = JSON.stringify({
        student_id: target.student_id,
        fee_head_id: selectedFeeHeadId || null,
        fee_month: target.fee_month,
        amount_paid: normalizedAmount,
        payment_mode: paymentMode,
        transaction_ref_no: normalizedRef,
        payment_date: paymentDate,
        remarks: normalizedRemarks ?? null,
      });
      if (idempotencyRef.current?.fingerprint === fingerprint) {
        idempotencyKeyToSend = idempotencyRef.current.key;
      } else {
        idempotencyKeyToSend = makeIdempotencyKey();
        idempotencyRef.current = { fingerprint, key: idempotencyKeyToSend };
      }
    }

    setSubmitting(true);
    setErrorMsg(null);
    try {
      const receipt = await feesApi.createReceipt({
        student_id: target.student_id,
        ...(selectedFeeHeadId ? { fee_head_id: selectedFeeHeadId } : {}),
        ...(idempotencyKeyToSend ? { idempotency_key: idempotencyKeyToSend } : {}),
        fee_month: target.fee_month,
        amount_paid: normalizedAmount,
        ...(normalizedDiscount !== undefined ? { discount_amount: normalizedDiscount } : {}),
        ...(normalizedDiscountReason ? { discount_reason: normalizedDiscountReason } : {}),
        payment_mode: paymentMode,
        transaction_ref_no: normalizedRef,
        payment_date: paymentDate,
        remarks: normalizedRemarks,
      });
      idempotencyRef.current = null;
      onSuccess(receipt);
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 400 && err.errorCode === 'OVERPAYMENT_EXCEEDS_BALANCE') {
          setErrorMsg(`Overpayment rejected: ${err.message}`);
        } else {
          setErrorMsg(
            getApiErrorMessage(err, {
              path: '/api/v1/fees/receipts',
              fallback: err.message,
            }),
          );
        }
      } else {
        setErrorMsg('Failed to record payment. Please try again.');
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      isOpen={Boolean(target)}
      onClose={onClose}
      title="Record Fee Payment"
      subtitle={
        target
          ? `${target.full_name} (${target.student_code}) • ${formatClassLabel(target.batch_name, target.batch_academic_year)}`
          : undefined
      }
    >
      {target && (
        <form onSubmit={handleSubmit} className="space-y-4">
          {feeHeads.length > 0 && (
            <div>
              <label
                htmlFor="payment-fee-head"
                className="block text-sm font-medium text-slate-700 mb-1"
              >
                Fee Head <span className="text-rose-600">*</span>
              </label>
              <select
                id="payment-fee-head"
                value={selectedFeeHeadId}
                onChange={(e) => {
                  const nextId = e.target.value;
                  setSelectedFeeHeadId(nextId);
                  idempotencyRef.current = null;
                  const head = feeHeads.find((h) => h.id === nextId);
                  if (head && !head.is_monthly) {
                    setAmountPaid(Number(head.default_amount).toFixed(2));
                    setDiscountAmount('0');
                    setDiscountReason('');
                  } else if (head && nextId === (target.fee_head_id || defaultFeeHeadId)) {
                    setAmountPaid(target.balance_remaining.toFixed(2));
                  } else if (head) {
                    setAmountPaid(Number(head.default_amount).toFixed(2));
                  }
                }}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
              >
                {feeHeads.map((h) => (
                  <option key={h.id} value={h.id}>
                    {h.head_name} (
                    {h.is_monthly
                      ? 'Monthly (Recurring)'
                      : 'One-Time / Term / Annual (Pay on Demand)'}
                    )
                  </option>
                ))}
              </select>
            </div>
          )}

          {isNonMonthly ? (
            <div className="rounded-xl bg-indigo-50 border border-indigo-200 px-3.5 py-2.5 text-xs text-indigo-900">
              <strong>One-Time / Term / Annual (Pay on Demand):</strong> Recorded as a full paid
              receipt with automatic duplicate-payment protection (idempotency key).
            </div>
          ) : (
            <div className="rounded-xl bg-slate-50 border border-slate-200 p-3.5 grid grid-cols-3 gap-2 text-center">
              <div>
                <p className="text-[11px] font-medium text-slate-500 uppercase">Month</p>
                <p className="text-sm font-semibold text-slate-900 mt-0.5">
                  {formatFeeMonth(target.fee_month)}
                </p>
              </div>
              <div>
                <p className="text-[11px] font-medium text-slate-500 uppercase">Total Due</p>
                <p className="text-sm font-semibold text-slate-900 mt-0.5">
                  {formatINR(target.amount_due)}
                </p>
              </div>
              <div>
                <p className="text-[11px] font-medium text-slate-500 uppercase">Remaining</p>
                <p className="text-sm font-bold text-brand-700 mt-0.5">
                  {formatINR(target.balance_remaining)}
                </p>
              </div>
            </div>
          )}

          {errorMsg && (
            <div
              role="alert"
              className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800 flex items-start gap-2"
            >
              <AlertCircle className="h-4 w-4 shrink-0 mt-0.5 text-rose-600" />
              <span>{errorMsg}</span>
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label
                htmlFor="payment-amount"
                className="block text-sm font-medium text-slate-700 mb-1"
              >
                Amount Paid (INR) <span className="text-rose-600">*</span>
              </label>
              <input
                id="payment-amount"
                type="number"
                step="0.01"
                min="0.01"
                max={!isNonMonthly && isTargetHead ? target.balance_remaining : 1000000}
                required
                value={amountPaid}
                onChange={(e) => setAmountPaid(e.target.value)}
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
              />
              <p className="text-xs text-slate-500 mt-1">
                {isNonMonthly
                  ? 'Enter the exact amount collected for this one-time / term / annual fee.'
                  : `Partial payments allowed up to ${formatINR(target.balance_remaining)}.`}
              </p>
            </div>

            <div>
              <label
                htmlFor="payment-date"
                className="block text-sm font-medium text-slate-700 mb-1"
              >
                Payment Date <span className="text-rose-600">*</span>
              </label>
              <input
                id="payment-date"
                type="date"
                required
                max={todayIST()}
                value={paymentDate}
                onChange={(e) => setPaymentDate(e.target.value)}
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
              />
            </div>
          </div>

          {!isNonMonthly && (
            <>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label
                    htmlFor="payment-discount"
                    className="block text-sm font-medium text-slate-700 mb-1"
                  >
                    Discount / Rebate (₹)
                  </label>
                  <input
                    id="payment-discount"
                    type="number"
                    step="0.01"
                    min="0"
                    max={target.balance_remaining}
                    value={discountAmount}
                    onChange={(e) => setDiscountAmount(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
                  />
                </div>

                <div>
                  <label
                    htmlFor="payment-discount-reason"
                    className="block text-sm font-medium text-slate-700 mb-1"
                  >
                    Discount Reason <span className="text-xs text-slate-400">(Optional)</span>
                  </label>
                  <input
                    id="payment-discount-reason"
                    type="text"
                    maxLength={255}
                    placeholder="e.g. Sibling concession, scholarship"
                    value={discountReason}
                    onChange={(e) => setDiscountReason(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
                  />
                </div>
              </div>

              {isTargetHead && (() => {
                const alreadySettled = Math.max(0, target.amount_due - target.balance_remaining);
                const payingNow = Number.isFinite(Number(amountPaid)) ? Math.max(0, Number(amountPaid)) : 0;
                const discountNow = Number.isFinite(Number(discountAmount))
                  ? Math.max(0, Number(discountAmount))
                  : 0;
                const remainingAfter = target.amount_due - alreadySettled - payingNow - discountNow;
                return (
                  <div className="rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs text-slate-700 space-y-1">
                    <p className="font-semibold text-slate-800">Settlement Summary</p>
                    <p className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 font-mono text-[11px]">
                      <span>Due {formatINR(target.amount_due)}</span>
                      <span>−</span>
                      <span>Already Settled {formatINR(alreadySettled)}</span>
                      <span>−</span>
                      <span>Paying Now {formatINR(payingNow)}</span>
                      <span>−</span>
                      <span>Discount {formatINR(discountNow)}</span>
                      <span>=</span>
                      <span
                        className={`font-bold ${
                          remainingAfter < -0.001
                            ? 'text-rose-700'
                            : remainingAfter <= 0.001
                              ? 'text-emerald-700'
                              : 'text-brand-700'
                        }`}
                      >
                        Remaining {formatINR(Math.max(0, remainingAfter))}
                      </span>
                    </p>
                  </div>
                );
              })()}
            </>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label
                htmlFor="payment-mode"
                className="block text-sm font-medium text-slate-700 mb-1"
              >
                Payment Mode <span className="text-rose-600">*</span>
              </label>
              <select
                id="payment-mode"
                value={paymentMode}
                onChange={(e) => {
                  const mode = e.target.value as PaymentMode;
                  setPaymentMode(mode);
                  if (mode === 'Cash') {
                    setTransactionRefNo('');
                  }
                }}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
              >
                <option value="UPI">UPI</option>
                <option value="Cash">Cash</option>
                <option value="Bank Transfer">Bank Transfer</option>
              </select>
            </div>

            {paymentMode !== 'Cash' && (
              <div>
                <label
                  htmlFor="payment-ref"
                  className="block text-sm font-medium text-slate-700 mb-1"
                >
                  Transaction Ref No <span className="text-xs text-slate-400">(Optional)</span>
                </label>
                <input
                  id="payment-ref"
                  type="text"
                  maxLength={100}
                  placeholder={
                    paymentMode === 'UPI' ? 'UPI UTR / Ref (optional)' : 'Bank Ref / NEFT (optional)'
                  }
                  value={transactionRefNo}
                  onChange={(e) => setTransactionRefNo(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
                />
              </div>
            )}
          </div>

          <div>
            <label
              htmlFor="payment-remarks"
              className="block text-sm font-medium text-slate-700 mb-1"
            >
              Remarks
            </label>
            <textarea
              id="payment-remarks"
              rows={2}
              maxLength={500}
              placeholder="Optional notes..."
              value={remarks}
              onChange={(e) => setRemarks(e.target.value)}
              className="w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
            />
          </div>

          <div className="rounded-lg bg-amber-50 border border-amber-200 px-3 py-2 text-xs text-amber-900">
            Confirmed receipts (Paid or Partial) are immutable once saved and can only be voided by an
            Admin with an audit reason.
          </div>

          <div className="flex flex-col-reverse sm:flex-row sm:justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              disabled={submitting}
              className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="rounded-xl bg-brand-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
            >
              {submitting ? 'Saving Receipt...' : 'Confirm & Save Receipt'}
            </button>
          </div>
        </form>
      )}
    </Modal>
  );
}
