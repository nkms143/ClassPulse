import React, { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { IndianRupee, Search, Users } from 'lucide-react';
import { ApiError } from '../api/client';
import { feeHeadsApi, feesApi, teachersApi } from '../api/endpoints';
import { Modal } from '../components/Modal';
import { useToast } from '../components/Toast';
import {
  EmptyState,
  ErrorBanner,
  LoadingSkeleton,
  StatusBadge,
} from '../components/ViewStates';
import { useAuth } from '../context/AuthContext';
import type {
  FeeHead,
  PaymentMode,
  TeacherAssignedClassSummary,
  TeacherStudentItem,
} from '../types/api';
import { formatClassLabel } from '../utils/academicYear';
import { currentMonthIST, formatINR, formatWhatsAppDisplay, todayIST } from '../utils/format';
import { getTerms } from '../utils/terminology';

function makeIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `rcpt-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export function TeacherStudentsPage() {
  const { user } = useAuth();
  const { showToast } = useToast();
  const [searchParams] = useSearchParams();

  const [canCollectFees, setCanCollectFees] = useState(false);
  const [instituteType, setInstituteType] = useState<'tuition' | 'school'>(
    user?.institute_type ?? 'tuition',
  );
  const [assignedClasses, setAssignedClasses] = useState<TeacherAssignedClassSummary[]>([]);
  const [permittedFeeHeads, setPermittedFeeHeads] = useState<FeeHead[]>([]);

  const [batchFilter, setBatchFilter] = useState(searchParams.get('batch_id') ?? '');
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [students, setStudents] = useState<TeacherStudentItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);

  // Fee Collection Modal (only reachable when can_collect_fees === true)
  const [collectStudent, setCollectStudent] = useState<TeacherStudentItem | null>(null);
  const [selFeeHeadId, setSelFeeHeadId] = useState('');
  const [feeMonth, setFeeMonth] = useState(currentMonthIST());
  const [amountPaid, setAmountPaid] = useState('');
  const [paymentMode, setPaymentMode] = useState<PaymentMode>('Cash');
  const [txRef, setTxRef] = useState('');
  const [remarks, setRemarks] = useState('');
  const [idempotencyKey, setIdempotencyKey] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  useEffect(() => {
    const t = setTimeout(() => setDebouncedSearch(search.trim()), 300);
    return () => clearTimeout(t);
  }, [search]);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [dash, stuRes] = await Promise.all([
        teachersApi.getDashboard(),
        teachersApi.getStudents({
          batch_id: batchFilter || undefined,
          search: debouncedSearch || undefined,
        }),
      ]);
      setCanCollectFees(dash.can_collect_fees);
      setInstituteType(dash.institute_type);
      setAssignedClasses(dash.assigned_classes);
      setStudents(stuRes.items);

      if (dash.can_collect_fees) {
        const headsRes = await feeHeadsApi
          .list({ is_active: true })
          .catch(() => ({ items: [] as FeeHead[] }));
        setPermittedFeeHeads(headsRes.items);
      } else {
        setPermittedFeeHeads([]);
      }
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }, [batchFilter, debouncedSearch]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const terms = getTerms(instituteType);

  const openCollectModal = (student: TeacherStudentItem) => {
    const firstHead = permittedFeeHeads[0];
    setCollectStudent(student);
    setSelFeeHeadId(firstHead?.id ?? '');
    setFeeMonth(currentMonthIST());
    setAmountPaid(firstHead ? String(firstHead.default_amount) : '');
    setPaymentMode('Cash');
    setTxRef('');
    setRemarks('');
    setIdempotencyKey(makeIdempotencyKey());
    setFormError(null);
  };

  const selectedFeeHead = permittedFeeHeads.find((h) => h.id === selFeeHeadId);

  const handleCollectSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!collectStudent || !selectedFeeHead) return;
    const amt = Number(amountPaid);
    if (!Number.isFinite(amt) || amt <= 0 || amt > 1000000) {
      setFormError('Amount paid must be greater than ₹0.');
      return;
    }

    setSubmitting(true);
    setFormError(null);
    try {
      const receipt = await feesApi.createReceipt({
        student_id: collectStudent.id,
        fee_head_id: selectedFeeHead.id,
        ...(!selectedFeeHead.is_monthly ? { idempotency_key: idempotencyKey } : {}),
        fee_month: selectedFeeHead.is_monthly ? feeMonth : currentMonthIST(),
        amount_paid: Number(amt.toFixed(2)),
        payment_mode: paymentMode,
        transaction_ref_no: txRef.trim() || undefined,
        payment_date: todayIST(),
        remarks: remarks.trim() || undefined,
      });
      showToast(`Receipt ${receipt.receipt_no} created (${receipt.status}).`, 'success');
      setCollectStudent(null);
      await loadData();
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : 'Unable to collect fee.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">My Students</h1>
        <p className="text-sm text-slate-600 mt-0.5">
          Students in your assigned {terms.batches.toLowerCase()}
        </p>
      </div>

      {/* Filters */}
      <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div className="relative">
          <Search className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search student name or code..."
            className="w-full rounded-xl border border-slate-300 pl-10 pr-3.5 min-h-[44px] text-sm"
          />
        </div>
        <select
          aria-label={`Filter by ${terms.batch}`}
          value={batchFilter}
          onChange={(e) => setBatchFilter(e.target.value)}
          className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
        >
          <option value="">All Assigned {terms.batches}</option>
          {assignedClasses.map((cls) => (
            <option key={cls.batch_id} value={cls.batch_id}>
              {formatClassLabel(cls.batch_name, cls.batch_academic_year)}
            </option>
          ))}
        </select>
      </div>

      {loading && <LoadingSkeleton rows={5} cards={0} />}
      {!loading && error != null && (
        <ErrorBanner error={error} title="Unable to load students" onRetry={loadData} />
      )}
      {!loading && !error && students.length === 0 && (
        <EmptyState
          icon={Users}
          title="No students found"
          description="No students matched your assigned classes or search filter."
        />
      )}
      {!loading && !error && students.length > 0 && (
        <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
          {/* Desktop Table */}
          <div className="hidden lg:block overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                <tr>
                  <th className="py-2.5 pr-3">Code</th>
                  <th className="py-2.5 px-3">Student</th>
                  <th className="py-2.5 px-3">Parent / WhatsApp</th>
                  <th className="py-2.5 px-3">{terms.batch}</th>
                  <th className="py-2.5 px-3">Status</th>
                  {canCollectFees && <th className="py-2.5 px-3">Fee Balances</th>}
                  {canCollectFees && <th className="py-2.5 pl-3 text-right">Action</th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {students.map((s) => (
                  <tr key={s.id}>
                    <td className="py-3 pr-3 font-mono text-xs font-semibold text-slate-900">
                      {s.student_code}
                    </td>
                    <td className="py-3 px-3 font-medium text-slate-900">{s.full_name}</td>
                    <td className="py-3 px-3 text-xs text-slate-600">
                      {s.parent_name} ({formatWhatsAppDisplay(s.parent_whatsapp)})
                    </td>
                    <td className="py-3 px-3 text-slate-700">
                      {formatClassLabel(s.batch_name, s.batch_academic_year)}
                    </td>
                    <td className="py-3 px-3">
                      <StatusBadge value={s.status} />
                    </td>
                    {canCollectFees && (
                      <td className="py-3 px-3 text-xs">
                        {s.permitted_fee_balances && s.permitted_fee_balances.length > 0 ? (
                          <div className="space-y-0.5">
                            {s.permitted_fee_balances.map((fb) => (
                              <p key={`${fb.fee_head_id}-${fb.fee_month}`} className="text-slate-700">
                                {fb.head_name}:{' '}
                                <span
                                  className={
                                    fb.balance_remaining > 0
                                      ? 'font-semibold text-rose-700'
                                      : 'font-semibold text-emerald-700'
                                  }
                                >
                                  {formatINR(fb.balance_remaining)} due
                                </span>
                              </p>
                            ))}
                          </div>
                        ) : (
                          <span className="text-slate-400">—</span>
                        )}
                      </td>
                    )}
                    {canCollectFees && (
                      <td className="py-3 pl-3 text-right">
                        {permittedFeeHeads.length > 0 && s.status === 'Active' && (
                          <button
                            type="button"
                            onClick={() => openCollectModal(s)}
                            className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 min-h-[38px] text-xs font-semibold text-white hover:bg-emerald-700"
                          >
                            <IndianRupee className="h-3.5 w-3.5" />
                            Collect Fee
                          </button>
                        )}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* Mobile Cards */}
          <div className="lg:hidden space-y-3">
            {students.map((s) => (
              <div key={s.id} className="rounded-xl border border-slate-200 p-4 space-y-2.5">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="font-mono text-xs font-bold text-slate-700">{s.student_code}</p>
                    <p className="font-semibold text-slate-900 truncate">{s.full_name}</p>
                    <p className="text-xs text-slate-500">
                      {formatClassLabel(s.batch_name, s.batch_academic_year)} • {s.parent_name} ({formatWhatsAppDisplay(s.parent_whatsapp)})
                    </p>
                  </div>
                  <StatusBadge value={s.status} />
                </div>

                {canCollectFees && s.permitted_fee_balances && s.permitted_fee_balances.length > 0 && (
                  <div className="rounded-lg bg-slate-50 p-2.5 text-xs space-y-1">
                    {s.permitted_fee_balances.map((fb) => (
                      <div key={`${fb.fee_head_id}-${fb.fee_month}`} className="flex justify-between">
                        <span className="text-slate-600">{fb.head_name}</span>
                        <span
                          className={
                            fb.balance_remaining > 0
                              ? 'font-bold text-rose-700'
                              : 'font-semibold text-emerald-700'
                          }
                        >
                          {formatINR(fb.balance_remaining)} due
                        </span>
                      </div>
                    ))}
                  </div>
                )}

                {canCollectFees && permittedFeeHeads.length > 0 && s.status === 'Active' && (
                  <button
                    type="button"
                    onClick={() => openCollectModal(s)}
                    className="w-full inline-flex items-center justify-center gap-1.5 rounded-xl bg-emerald-600 px-3 min-h-[44px] text-xs font-semibold text-white hover:bg-emerald-700"
                  >
                    <IndianRupee className="h-4 w-4" />
                    Collect Fee
                  </button>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Teacher Fee Collection Modal (API-021) */}
      {canCollectFees && (
        <Modal
          isOpen={Boolean(collectStudent)}
          onClose={() => setCollectStudent(null)}
          title="Collect Fee"
          subtitle={
            collectStudent
              ? `${collectStudent.full_name} (${collectStudent.student_code})`
              : undefined
          }
        >
          <form onSubmit={handleCollectSubmit} className="space-y-4">
            {formError && (
              <div className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800">
                {formError}
              </div>
            )}

            <div>
              <label htmlFor="tc-head" className="block text-sm font-medium text-slate-700 mb-1">
                Permitted Fee Head <span className="text-rose-600">*</span>
              </label>
              <select
                id="tc-head"
                required
                value={selFeeHeadId}
                onChange={(e) => {
                  const id = e.target.value;
                  setSelFeeHeadId(id);
                  const matched = permittedFeeHeads.find((h) => h.id === id);
                  if (matched) setAmountPaid(String(matched.default_amount));
                  setIdempotencyKey(makeIdempotencyKey());
                }}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
              >
                {permittedFeeHeads.map((h) => (
                  <option key={h.id} value={h.id}>
                    {h.head_name} ({h.is_monthly ? 'Monthly' : 'One-Time'})
                  </option>
                ))}
              </select>
            </div>

            {selectedFeeHead?.is_monthly && (
              <div>
                <label htmlFor="tc-month" className="block text-sm font-medium text-slate-700 mb-1">
                  Fee Month
                </label>
                <input
                  id="tc-month"
                  type="month"
                  required
                  value={feeMonth}
                  onChange={(e) => setFeeMonth(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
                />
              </div>
            )}

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label htmlFor="tc-amt" className="block text-sm font-medium text-slate-700 mb-1">
                  Amount Paid (₹) <span className="text-rose-600">*</span>
                </label>
                <input
                  id="tc-amt"
                  type="number"
                  step="0.01"
                  min="0.01"
                  max="1000000"
                  required
                  value={amountPaid}
                  onChange={(e) => setAmountPaid(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
                />
              </div>
              <div>
                <label htmlFor="tc-mode" className="block text-sm font-medium text-slate-700 mb-1">
                  Payment Mode
                </label>
                <select
                  id="tc-mode"
                  value={paymentMode}
                  onChange={(e) => setPaymentMode(e.target.value as PaymentMode)}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
                >
                  <option value="Cash">Cash</option>
                  <option value="UPI">UPI</option>
                  <option value="Bank Transfer">Bank Transfer</option>
                </select>
              </div>
            </div>

            <div>
              <label htmlFor="tc-ref" className="block text-sm font-medium text-slate-700 mb-1">
                Transaction Ref No (Optional)
              </label>
              <input
                id="tc-ref"
                type="text"
                maxLength={100}
                value={txRef}
                onChange={(e) => setTxRef(e.target.value)}
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
              />
            </div>

            <div>
              <label htmlFor="tc-rem" className="block text-sm font-medium text-slate-700 mb-1">
                Remarks (Optional)
              </label>
              <input
                id="tc-rem"
                type="text"
                maxLength={500}
                value={remarks}
                onChange={(e) => setRemarks(e.target.value)}
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
              />
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setCollectStudent(null)}
                className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-medium text-slate-700"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={submitting}
                className="rounded-xl bg-emerald-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-emerald-700 disabled:opacity-60"
              >
                {submitting ? 'Collecting...' : 'Collect Fee'}
              </button>
            </div>
          </form>
        </Modal>
      )}
    </div>
  );
}
