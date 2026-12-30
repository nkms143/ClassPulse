import React, { useEffect, useState } from 'react';
import { AlertTriangle } from 'lucide-react';
import { ApiError } from '../api/client';
import { feesApi } from '../api/endpoints';
import type { VoidReceiptResponse } from '../types/api';
import { useWhatsAppAutomation } from '../hooks/useWhatsAppAutomation';
import { formatINR } from '../utils/format';
import { Modal } from './Modal';

export interface VoidTarget {
  id: string;
  receipt_no: string;
  student_name?: string;
  fee_month?: string;
  amount_paid: number;
}

export function VoidReceiptModal({
  target,
  onClose,
  onSuccess,
}: {
  target: VoidTarget | null;
  onClose: () => void;
  onSuccess: (res: VoidReceiptResponse) => void;
}) {
  const { active: waAutomationActive } = useWhatsAppAutomation();
  const [voidReason, setVoidReason] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (target) {
      setVoidReason('');
      setErrorMsg(null);
    }
  }, [target]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!target) return;

    const trimmed = voidReason.trim();
    if (!trimmed) {
      setErrorMsg('A non-empty void reason is mandatory.');
      return;
    }
    if (trimmed.length > 500) {
      setErrorMsg('Void reason cannot exceed 500 characters.');
      return;
    }

    setSubmitting(true);
    setErrorMsg(null);
    try {
      const res = await feesApi.voidReceipt(target.id, { void_reason: trimmed });
      onSuccess(res);
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorMsg(err.message);
      } else {
        setErrorMsg('Failed to void receipt. Please try again.');
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      isOpen={Boolean(target)}
      onClose={onClose}
      title="Void Confirmed Receipt"
      subtitle={target ? `Receipt ${target.receipt_no}` : undefined}
    >
      {target && (
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="rounded-xl border border-rose-200 bg-rose-50 p-3.5 flex items-start gap-3 text-sm text-rose-900">
            <AlertTriangle className="h-5 w-5 text-rose-600 shrink-0 mt-0.5" />
            <div className="space-y-1">
              <p className="font-semibold">Irreversible Audit Action</p>
              <p className="text-xs sm:text-sm text-rose-800">
                Voiding receipt <span className="font-mono font-semibold">{target.receipt_no}</span>{' '}
                ({formatINR(target.amount_paid)}) will mark it as <strong>Voided</strong>, exclude
                it from collected revenue, restore the student&apos;s pending balance, and render a{' '}
                <strong>VOID</strong> watermark on the PDF.
              </p>
              {waAutomationActive && (
                <p className="text-xs font-medium text-rose-900 pt-1">
                  Voiding does not send an automated WhatsApp message.
                </p>
              )}
            </div>
          </div>

          {errorMsg && (
            <div
              role="alert"
              className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800"
            >
              {errorMsg}
            </div>
          )}

          <div>
            <label
              htmlFor="void-reason"
              className="block text-sm font-medium text-slate-700 mb-1"
            >
              Void Reason <span className="text-rose-600">*</span>
            </label>
            <textarea
              id="void-reason"
              rows={3}
              required
              maxLength={500}
              placeholder="Explain why this receipt is being voided (e.g., Duplicate entry / Wrong student selected)"
              value={voidReason}
              onChange={(e) => setVoidReason(e.target.value)}
              className="w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-sm focus:border-rose-600 focus:outline-none focus:ring-2 focus:ring-rose-600/20"
            />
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
              className="rounded-xl bg-rose-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-rose-700 disabled:opacity-60"
            >
              {submitting ? 'Voiding Receipt...' : 'Confirm Void Receipt'}
            </button>
          </div>
        </form>
      )}
    </Modal>
  );
}
