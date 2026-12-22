import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Archive,
  BookOpen,
  Eye,
  HelpCircle,
  IndianRupee,
  Power,
  Search,
  Users,
  X,
} from 'lucide-react';
import { ApiError } from '../api/client';
import { batchesApi, feesApi, studentsApi } from '../api/endpoints';
import { Modal } from '../components/Modal';
import { RecordPaymentModal, type PaymentTarget } from '../components/RecordPaymentModal';
import { useToast } from '../components/Toast';
import {
  EmptyState,
  ErrorBanner,
  LoadingSkeleton,
  PaginationBar,
  StatusBadge,
} from '../components/ViewStates';
import { useAuth } from '../context/AuthContext';
import { formatClassLabel } from '../utils/academicYear';
import type {
  BatchItem,
  FeeLedgerItem,
  StudentDetail,
  StudentFeeHistoryItem,
  StudentItem,
} from '../types/api';
import { enumeratePriorMonths, formatDisplayDate, formatFeeMonth } from '../utils/dateFormat';
import {
  currentMonthIST,
  formatDateTimeIST,
  formatINR,
  formatWhatsAppDisplay,
} from '../utils/format';

export function ArchivedPage() {
  const { hasRole } = useAuth();
  const { showToast } = useToast();
  const isAdmin = hasRole('admin');
  const canSettleDues = hasRole('admin', 'operator');

  const [activeTab, setActiveTab] = useState<'batches' | 'students'>('batches');
  const [showTip, setShowTip] = useState(true);

  // Closed Batches state
  const [closedBatches, setClosedBatches] = useState<BatchItem[]>([]);
  const [batchesLoading, setBatchesLoading] = useState(true);
  const [batchesError, setBatchesError] = useState<unknown>(null);

  // Inactive Students state
  const [inactiveStudents, setInactiveStudents] = useState<StudentItem[]>([]);
  const [studentsTotal, setStudentsTotal] = useState(0);
  const [studentsPage, setStudentsPage] = useState(1);
  const [studentSearch, setStudentSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [studentsLoading, setStudentsLoading] = useState(false);
  const [studentsError, setStudentsError] = useState<unknown>(null);

  // Profile / Fee History Modal
  const [detailStudent, setDetailStudent] = useState<StudentDetail | null>(null);
  const [detailFeeHistory, setDetailFeeHistory] = useState<StudentFeeHistoryItem[]>([]);
  const [detailLoading, setDetailLoading] = useState(false);

  // Settle Pending Prior Dues Modal
  const [settleStudent, setSettleStudent] = useState<StudentItem | null>(null);
  const [unpaidEntries, setUnpaidEntries] = useState<FeeLedgerItem[]>([]);
  const [unpaidLoading, setUnpaidLoading] = useState(false);
  const [paymentTarget, setPaymentTarget] = useState<PaymentTarget | null>(null);

  useEffect(() => {
    const t = setTimeout(() => {
      setDebouncedSearch(studentSearch.trim());
      setStudentsPage(1);
    }, 300);
    return () => clearTimeout(t);
  }, [studentSearch]);

  const loadClosedBatches = useCallback(async () => {
    setBatchesLoading(true);
    setBatchesError(null);
    try {
      const res = await batchesApi.list({ is_active: false });
      setClosedBatches(res.items);
    } catch (err) {
      setBatchesError(err);
    } finally {
      setBatchesLoading(false);
    }
  }, []);

  const loadInactiveStudents = useCallback(async () => {
    setStudentsLoading(true);
    setStudentsError(null);
    try {
      const res = await studentsApi.list({
        status: 'Inactive',
        search: debouncedSearch || undefined,
        page: studentsPage,
        page_size: 20,
      });
      setInactiveStudents(res.items);
      setStudentsTotal(res.total);
    } catch (err) {
      setStudentsError(err);
    } finally {
      setStudentsLoading(false);
    }
  }, [debouncedSearch, studentsPage]);

  useEffect(() => {
    if (activeTab === 'batches') {
      void loadClosedBatches();
    } else {
      void loadInactiveStudents();
    }
  }, [activeTab, loadClosedBatches, loadInactiveStudents]);

  const handleReactivateBatch = async (batch: BatchItem) => {
    if (!isAdmin) return;
    try {
      await batchesApi.update(batch.id, { is_active: true });
      showToast(`${batch.batch_name} reactivated.`, 'success');
      await loadClosedBatches();
    } catch (err) {
      showToast(err instanceof ApiError ? err.message : 'Unable to reactivate batch.', 'error');
    }
  };

  const openProfileModal = async (studentId: string) => {
    setDetailLoading(true);
    setDetailStudent(null);
    setDetailFeeHistory([]);
    try {
      const [detail, historyRes] = await Promise.all([
        studentsApi.get(studentId),
        studentsApi.getFeeHistory(studentId).catch(() => ({ student_id: studentId, items: [] })),
      ]);
      setDetailStudent(detail);
      setDetailFeeHistory(historyRes.items);
    } catch (err) {
      showToast(
        err instanceof ApiError ? err.message : 'Unable to load student profile.',
        'error',
      );
    } finally {
      setDetailLoading(false);
    }
  };

  const openSettleDuesModal = async (student: StudentItem) => {
    setSettleStudent(student);
    setUnpaidEntries([]);
    setUnpaidLoading(true);
    try {
      const enrMonth = student.enrollment_date.slice(0, 7);
      const currMonth = currentMonthIST();
      const priorMonths = enumeratePriorMonths(enrMonth, currMonth);
      const monthsToCheck = [...priorMonths, currMonth];
      const ledgerResults = await Promise.all(
        monthsToCheck.map((month) =>
          feesApi
            .getLedger({
              fee_month: month,
              search: student.student_code,
              page: 1,
              page_size: 20,
            })
            .catch(() => null),
        ),
      );

      const pending: FeeLedgerItem[] = [];
      for (const res of ledgerResults) {
        if (!res) continue;
        const match = res.items.find(
          (item) => item.student_id === student.id && Number(item.balance_remaining || 0) > 0,
        );
        if (match) {
          pending.push(match);
        }
      }
      setUnpaidEntries(pending);
    } catch {
      showToast('Unable to check prior unpaid dues for this student.', 'error');
    } finally {
      setUnpaidLoading(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Header & Tabs */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Archived Records</h1>
          <p className="text-sm text-slate-600 mt-0.5">
            Closed batches and inactive / graduated students kept separate from daily operations
          </p>
        </div>

        <div className="flex rounded-xl bg-slate-200/70 p-1 self-start sm:self-auto">
          <button
            type="button"
            onClick={() => setActiveTab('batches')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-4 min-h-[44px] text-sm font-semibold transition-colors ${
              activeTab === 'batches'
                ? 'bg-white text-slate-900 shadow-sm'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            <BookOpen className="h-4 w-4" />
            Closed Batches
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('students')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-4 min-h-[44px] text-sm font-semibold transition-colors ${
              activeTab === 'students'
                ? 'bg-white text-slate-900 shadow-sm'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            <Users className="h-4 w-4" />
            Inactive Students
          </button>
        </div>
      </div>

      {showTip && (
        <div className="rounded-xl border border-brand-200 bg-brand-50/70 px-3.5 py-2.5 text-xs text-brand-900 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <HelpCircle className="h-4 w-4 text-brand-600 shrink-0" />
            <p className="truncate sm:whitespace-normal">
              Closed batches and inactive students are stored here to keep daily screens clean; you can still view fee history or settle prior unpaid dues.{' '}
              <Link to="/help" className="font-semibold underline hover:text-brand-700">
                Read Help Guide
              </Link>
            </p>
          </div>
          <button
            type="button"
            aria-label="Dismiss tip"
            onClick={() => setShowTip(false)}
            className="text-brand-600 hover:text-brand-800 p-1 shrink-0"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* TAB 1: CLOSED BATCHES */}
      {activeTab === 'batches' && (
        <>
          {batchesLoading && <LoadingSkeleton rows={5} cards={0} />}
          {!batchesLoading && batchesError != null && (
            <ErrorBanner
              error={batchesError}
              title="Unable to load closed batches"
              onRetry={loadClosedBatches}
            />
          )}
          {!batchesLoading && !batchesError && closedBatches.length === 0 && (
            <EmptyState
              icon={Archive}
              title="No closed batches"
              description="Archived batches from year-end rollovers or manual archival will appear here."
            />
          )}
          {!batchesLoading && !batchesError && closedBatches.length > 0 && (
            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
              {/* Desktop Table */}
              <div className="hidden lg:block overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                    <tr>
                      <th className="py-2.5 pr-3">Batch Name</th>
                      <th className="py-2.5 px-3">Academic Year</th>
                      <th className="py-2.5 px-3">Schedule / Details</th>
                      <th className="py-2.5 px-3 text-right">Default Fee</th>
                      <th className="py-2.5 px-3">Status</th>
                      {isAdmin && <th className="py-2.5 pl-3 text-right">Actions</th>}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {closedBatches.map((b) => (
                      <tr key={b.id} className="hover:bg-slate-50/70">
                        <td className="py-3 pr-3 font-semibold text-slate-900">
                          {formatClassLabel(b.batch_name, b.batch_academic_year ?? b.academic_year)}
                        </td>
                        <td className="py-3 px-3 text-slate-700">
                          {b.academic_year ? `AY ${b.academic_year}` : '—'}
                        </td>
                        <td className="py-3 px-3 text-slate-600">
                          {b.schedule_description || 'No schedule description'}
                        </td>
                        <td className="py-3 px-3 text-right font-semibold text-slate-900">
                          {b.default_monthly_fee != null ? formatINR(b.default_monthly_fee) : '—'}
                        </td>
                        <td className="py-3 px-3">
                          <StatusBadge value="Inactive" label="Archived" />
                        </td>
                        {isAdmin && (
                          <td className="py-3 pl-3 text-right">
                            <button
                              type="button"
                              onClick={() => void handleReactivateBatch(b)}
                              className="inline-flex items-center gap-1 rounded-lg border border-emerald-300 bg-emerald-50 px-3 min-h-[38px] text-xs font-semibold text-emerald-800 hover:bg-emerald-100"
                            >
                              <Power className="h-3.5 w-3.5" />
                              Reactivate
                            </button>
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* Mobile Cards */}
              <div className="lg:hidden space-y-3">
                {closedBatches.map((b) => (
                  <div key={b.id} className="rounded-xl border border-slate-200 p-4 space-y-2.5">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <p className="font-semibold text-slate-900">
                          {formatClassLabel(b.batch_name, b.batch_academic_year ?? b.academic_year)}
                        </p>
                        <p className="text-xs text-slate-500">
                          {b.academic_year ? `AY ${b.academic_year}` : 'No academic year'}
                          {b.default_monthly_fee != null ? ` • ${formatINR(b.default_monthly_fee)}/mo` : ''}
                        </p>
                      </div>
                      <StatusBadge value="Inactive" label="Archived" />
                    </div>
                    <p className="text-xs text-slate-600">
                      {b.schedule_description || 'No schedule description'}
                    </p>
                    {isAdmin && (
                      <button
                        type="button"
                        onClick={() => void handleReactivateBatch(b)}
                        className="w-full inline-flex items-center justify-center gap-1.5 rounded-xl border border-emerald-300 bg-emerald-50 px-3 min-h-[44px] text-xs font-semibold text-emerald-800"
                      >
                        <Power className="h-4 w-4" />
                        Reactivate Batch
                      </button>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}
        </>
      )}

      {/* TAB 2: INACTIVE STUDENTS */}
      {activeTab === 'students' && (
        <div className="space-y-4">
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
            <div className="relative max-w-md">
              <Search className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="text"
                value={studentSearch}
                onChange={(e) => setStudentSearch(e.target.value)}
                placeholder="Search inactive students by name, code, or phone..."
                className="w-full rounded-xl border border-slate-300 pl-10 pr-3.5 min-h-[44px] text-sm"
              />
            </div>
          </div>

          {studentsLoading && <LoadingSkeleton rows={6} cards={0} />}
          {!studentsLoading && studentsError != null && (
            <ErrorBanner
              error={studentsError}
              title="Unable to load inactive students"
              onRetry={loadInactiveStudents}
            />
          )}
          {!studentsLoading && !studentsError && inactiveStudents.length === 0 && (
            <EmptyState
              icon={Users}
              title="No inactive students found"
              description="Graduated, dropped-out, or deactivated students will appear here."
            />
          )}
          {!studentsLoading && !studentsError && inactiveStudents.length > 0 && (
            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
              {/* Desktop Table */}
              <div className="hidden lg:block overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                    <tr>
                      <th className="py-2.5 pr-3">Code</th>
                      <th className="py-2.5 px-3">Student</th>
                      <th className="py-2.5 px-3">Last Batch</th>
                      <th className="py-2.5 px-3 text-right">Monthly Fee</th>
                      <th className="py-2.5 px-3">Status</th>
                      <th className="py-2.5 pl-3 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {inactiveStudents.map((s) => (
                      <tr key={s.id} className="hover:bg-slate-50/70">
                        <td className="py-3 pr-3 font-mono text-xs font-semibold text-slate-900">
                          {s.student_code}
                        </td>
                        <td className="py-3 px-3">
                          <p className="font-medium text-slate-900">{s.full_name}</p>
                          <p className="text-xs text-slate-500">
                            Parent: {s.parent_name} ({formatWhatsAppDisplay(s.parent_whatsapp)})
                          </p>
                        </td>
                        <td className="py-3 px-3 text-slate-700">
                          {formatClassLabel(s.batch_name, s.batch_academic_year)}
                        </td>
                        <td className="py-3 px-3 text-right font-semibold text-slate-900">
                          {formatINR(s.monthly_fee_amount)}
                        </td>
                        <td className="py-3 px-3">
                          <StatusBadge value={s.status} />
                        </td>
                        <td className="py-3 pl-3 text-right">
                          <div className="inline-flex items-center gap-2">
                            <button
                              type="button"
                              onClick={() => void openProfileModal(s.id)}
                              className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 min-h-[38px] text-xs font-semibold text-slate-700 hover:bg-slate-100"
                            >
                              <Eye className="h-3.5 w-3.5" />
                              Profile / Fee History
                            </button>
                            {canSettleDues && (
                              <button
                                type="button"
                                onClick={() => void openSettleDuesModal(s)}
                                className="inline-flex items-center gap-1 rounded-lg border border-amber-300 bg-amber-50 px-3 min-h-[38px] text-xs font-semibold text-amber-900 hover:bg-amber-100"
                              >
                                <IndianRupee className="h-3.5 w-3.5" />
                                Settle Dues
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* Mobile Cards */}
              <div className="lg:hidden space-y-3">
                {inactiveStudents.map((s) => (
                  <div key={s.id} className="rounded-xl border border-slate-200 p-4 space-y-2.5">
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <p className="font-mono text-xs font-bold text-slate-700">
                          {s.student_code}
                        </p>
                        <p className="font-semibold text-slate-900 truncate">{s.full_name}</p>
                        <p className="text-xs text-slate-500">
                          Last Batch: {formatClassLabel(s.batch_name, s.batch_academic_year)} • {formatINR(s.monthly_fee_amount)}/mo
                        </p>
                      </div>
                      <StatusBadge value={s.status} />
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        onClick={() => void openProfileModal(s.id)}
                        className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-xs font-semibold text-slate-700"
                      >
                        <Eye className="h-4 w-4" />
                        Profile &amp; History
                      </button>
                      {canSettleDues && (
                        <button
                          type="button"
                          onClick={() => void openSettleDuesModal(s)}
                          className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-xl border border-amber-300 bg-amber-50 px-3 min-h-[44px] text-xs font-semibold text-amber-900"
                        >
                          <IndianRupee className="h-4 w-4" />
                          Settle Dues
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>

              <PaginationBar
                page={studentsPage}
                pageSize={20}
                total={studentsTotal}
                onPageChange={setStudentsPage}
              />
            </div>
          )}
        </div>
      )}

      {/* Student Profile & Fee History Modal */}
      <Modal
        isOpen={detailLoading || Boolean(detailStudent)}
        onClose={() => setDetailStudent(null)}
        title={detailStudent ? detailStudent.full_name : 'Student Profile'}
        subtitle={detailStudent?.student_code}
      >
        {detailLoading ? (
          <LoadingSkeleton rows={3} cards={0} />
        ) : (
          detailStudent && (
            <div className="space-y-4 text-sm">
              <div className="grid grid-cols-2 gap-3 bg-slate-50 rounded-xl p-4 border border-slate-200">
                <div>
                  <p className="text-xs text-slate-500">Status</p>
                  <div className="mt-1">
                    <StatusBadge value={detailStudent.status} />
                  </div>
                </div>
                <div>
                  <p className="text-xs text-slate-500">Last Batch</p>
                  <p className="font-semibold text-slate-900 mt-0.5">
                    {formatClassLabel(detailStudent.batch_name, detailStudent.batch_academic_year)}
                  </p>
                </div>
                <div>
                  <p className="text-xs text-slate-500">Parent</p>
                  <p className="font-medium text-slate-900 mt-0.5">
                    {detailStudent.parent_name} (
                    {formatWhatsAppDisplay(detailStudent.parent_whatsapp)})
                  </p>
                </div>
                <div>
                  <p className="text-xs text-slate-500">Last Updated</p>
                  <p className="text-xs text-slate-700 mt-0.5">
                    {formatDateTimeIST(detailStudent.updated_at)}
                  </p>
                </div>
              </div>

              <div className="space-y-2">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Fee History Timeline
                </h3>
                {detailFeeHistory.length === 0 ? (
                  <p className="text-xs text-slate-500 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5">
                    No fee history entries recorded.
                  </p>
                ) : (
                  <div className="relative pl-4 border-l-2 border-slate-200 space-y-3">
                    {detailFeeHistory.map((item) => (
                      <div key={item.id} className="relative">
                        <span
                          className={`absolute -left-[21px] top-1.5 h-2.5 w-2.5 rounded-full border-2 border-white ${
                            item.effective_to === null ? 'bg-brand-600' : 'bg-slate-400'
                          }`}
                        />
                        <div className="rounded-xl border border-slate-200 bg-white px-3.5 py-2.5 space-y-1">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="text-xs font-semibold text-slate-900">
                              {formatDisplayDate(item.effective_from)} –{' '}
                              {item.effective_to
                                ? formatDisplayDate(item.effective_to)
                                : 'Present'}
                            </span>
                            <span className="text-xs font-bold text-brand-700">
                              {formatINR(item.monthly_fee_amount)}/mo
                            </span>
                          </div>
                          <p className="text-xs text-slate-600">
                            {formatClassLabel(item.batch_name, item.batch_academic_year)}
                          </p>
                          {item.reason && (
                            <p className="text-[11px] text-slate-500 italic">{item.reason}</p>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )
        )}
      </Modal>

      {/* Settle Pending Prior Dues Modal */}
      <Modal
        isOpen={Boolean(settleStudent)}
        onClose={() => setSettleStudent(null)}
        title="Pending Unpaid Dues"
        subtitle={
          settleStudent
            ? `${settleStudent.full_name} (${settleStudent.student_code})`
            : undefined
        }
      >
        {unpaidLoading ? (
          <LoadingSkeleton rows={3} cards={0} />
        ) : unpaidEntries.length === 0 ? (
          <p className="text-sm text-slate-600 py-2">
            No pending unpaid fee balances found for this inactive student.
          </p>
        ) : (
          <div className="space-y-2.5">
            {unpaidEntries.map((entry) => (
              <div
                key={entry.fee_month}
                className="rounded-xl border border-slate-200 bg-slate-50 p-3 flex items-center justify-between gap-3"
              >
                <div>
                  <p className="text-sm font-semibold text-slate-900">
                    {formatFeeMonth(entry.fee_month)}
                  </p>
                  <p className="text-xs text-rose-700 font-semibold">
                    Balance Due: {formatINR(entry.balance_remaining)}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() =>
                    setPaymentTarget({
                      student_id: entry.student_id,
                      student_code: entry.student_code,
                      full_name: entry.full_name,
                      batch_name: entry.batch_name,
                      fee_month: entry.fee_month,
                      amount_due: entry.amount_due,
                      balance_remaining: entry.balance_remaining,
                    })
                  }
                  className="inline-flex items-center gap-1 rounded-xl bg-brand-600 px-3.5 min-h-[40px] text-xs font-semibold text-white hover:bg-brand-700"
                >
                  <IndianRupee className="h-3.5 w-3.5" />
                  Record Payment
                </button>
              </div>
            ))}
          </div>
        )}
      </Modal>

      <RecordPaymentModal
        target={paymentTarget}
        onClose={() => setPaymentTarget(null)}
        onSuccess={(receipt) => {
          setPaymentTarget(null);
          showToast(`Receipt ${receipt.receipt_no} created (${receipt.status}).`, 'success');
          if (settleStudent) {
            void openSettleDuesModal(settleStudent);
          }
        }}
      />
    </div>
  );
}
