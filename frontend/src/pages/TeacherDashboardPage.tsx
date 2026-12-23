import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  ArrowRight,
  BookOpen,
  CalendarCheck2,
  Download,
  IndianRupee,
  Receipt,
  Users,
} from 'lucide-react';
import { ApiError } from '../api/client';
import { feesApi, teachersApi } from '../api/endpoints';
import { useToast } from '../components/Toast';
import {
  EmptyState,
  ErrorBanner,
  LoadingSkeleton,
  StatusBadge,
} from '../components/ViewStates';
import { useAuth } from '../context/AuthContext';
import type { FeeReceiptItem, TeacherDashboardResponse } from '../types/api';
import { formatClassLabel } from '../utils/academicYear';
import { formatDisplayDate } from '../utils/dateFormat';
import { formatINR } from '../utils/format';
import { getTerms } from '../utils/terminology';

export function TeacherDashboardPage() {
  const { user } = useAuth();
  const { showToast } = useToast();

  const [dashboard, setDashboard] = useState<TeacherDashboardResponse | null>(null);
  const [myReceipts, setMyReceipts] = useState<FeeReceiptItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);

  const loadDashboard = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await teachersApi.getDashboard();
      setDashboard(data);
      if (data.can_collect_fees && user?.id) {
        const rcptRes = await feesApi
          .listReceipts({ created_by: user.id, page: 1, page_size: 20 })
          .catch(() => ({ items: [] as FeeReceiptItem[] }));
        setMyReceipts(rcptRes.items);
      } else {
        setMyReceipts([]);
      }
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }, [user?.id]);

  useEffect(() => {
    void loadDashboard();
  }, [loadDashboard]);

  const handleDownloadPdf = async (receiptId: string, receiptNo: string) => {
    setDownloadingId(receiptId);
    try {
      await feesApi.downloadReceiptPdf(receiptId, receiptNo);
      showToast(`Downloaded ${receiptNo}.pdf`, 'success');
    } catch (err) {
      showToast(err instanceof ApiError ? err.message : 'Failed to download PDF.', 'error');
    } finally {
      setDownloadingId(null);
    }
  };

  const terms = getTerms(dashboard?.institute_type ?? user?.institute_type);

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">
            {terms.supervisor} Dashboard
          </h1>
          <p className="text-sm text-slate-600 mt-0.5">
            {terms.modeLabel} • Scoped to your assigned {terms.batches.toLowerCase()}
          </p>
        </div>

        <Link
          to="/teacher/students"
          className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-brand-600 px-4 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 self-start sm:self-auto"
        >
          <Users className="h-4 w-4" />
          My Students
          <ArrowRight className="h-4 w-4" />
        </Link>
      </div>

      {loading && <LoadingSkeleton rows={4} cards={3} />}
      {!loading && error != null && (
        <ErrorBanner
          error={error}
          title="Unable to load teacher dashboard"
          onRetry={loadDashboard}
        />
      )}

      {!loading && !error && dashboard && (
        <>
          {/* End-of-Day Handover Summary (ONLY when can_collect_fees === true) */}
          {dashboard.can_collect_fees && dashboard.handover_summary && (
            <section className="rounded-2xl border border-emerald-200 bg-emerald-50/50 p-4 sm:p-5 shadow-sm space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <div className="h-9 w-9 rounded-xl bg-emerald-100 text-emerald-700 flex items-center justify-center shrink-0">
                    <IndianRupee className="h-5 w-5" />
                  </div>
                  <div>
                    <h2 className="text-base font-bold text-emerald-950">
                      Collected by Me Today
                    </h2>
                    <p className="text-xs text-emerald-800">
                      {formatDisplayDate(dashboard.handover_summary.date)} (IST) •{' '}
                      {dashboard.handover_summary.receipt_count} receipt
                      {dashboard.handover_summary.receipt_count === 1 ? '' : 's'}
                    </p>
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 text-center">
                <div className="rounded-xl bg-white border border-emerald-200 p-3">
                  <p className="text-[11px] uppercase font-semibold text-slate-500">Total</p>
                  <p className="text-lg font-bold text-emerald-700">
                    {formatINR(dashboard.handover_summary.total_collected)}
                  </p>
                </div>
                <div className="rounded-xl bg-white border border-slate-200 p-3">
                  <p className="text-[11px] uppercase font-semibold text-slate-500">Cash</p>
                  <p className="text-lg font-bold text-slate-900">
                    {formatINR(dashboard.handover_summary.by_payment_mode.cash)}
                  </p>
                </div>
                <div className="rounded-xl bg-white border border-slate-200 p-3">
                  <p className="text-[11px] uppercase font-semibold text-slate-500">UPI</p>
                  <p className="text-lg font-bold text-slate-900">
                    {formatINR(dashboard.handover_summary.by_payment_mode.upi)}
                  </p>
                </div>
                <div className="rounded-xl bg-white border border-slate-200 p-3">
                  <p className="text-[11px] uppercase font-semibold text-slate-500">
                    Bank Transfer
                  </p>
                  <p className="text-lg font-bold text-slate-900">
                    {formatINR(dashboard.handover_summary.by_payment_mode.bank_transfer)}
                  </p>
                </div>
              </div>
            </section>
          )}

          {/* Assigned Classes */}
          <section className="space-y-3">
            <h2 className="text-base font-semibold text-slate-900">
              Assigned {terms.batches} ({dashboard.assigned_classes.length})
            </h2>
            {dashboard.assigned_classes.length === 0 ? (
              <EmptyState
                icon={BookOpen}
                title={`No ${terms.batches.toLowerCase()} assigned yet`}
                description="Ask your institute administrator to assign your classes."
              />
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
                {dashboard.assigned_classes.map((cls) => (
                  <div
                    key={cls.batch_id}
                    className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm space-y-3"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <h3 className="text-base font-bold text-slate-900 break-words">
                        {formatClassLabel(cls.batch_name, cls.batch_academic_year)}
                      </h3>
                      <div className="flex items-center gap-1.5 shrink-0">
                        {cls.active_student_count > 0 && cls.today_marked_count === 0 && (
                          <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold bg-amber-50 text-amber-800 border border-amber-200">
                            Unmarked Today
                          </span>
                        )}
                        {cls.is_primary && (
                          <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold bg-indigo-50 text-indigo-700 border border-indigo-200">
                            Primary
                          </span>
                        )}
                      </div>
                    </div>

                    <p className="text-xs text-slate-600">
                      Active Students:{' '}
                      <strong className="text-slate-900">{cls.active_student_count}</strong>
                    </p>

                    <div className="grid grid-cols-4 gap-1.5 rounded-xl bg-slate-50 border border-slate-200 p-2.5 text-center">
                      <div>
                        <p className="text-[10px] text-slate-500 uppercase">Marked</p>
                        <p className="text-sm font-bold text-slate-900">{cls.today_marked_count}</p>
                      </div>
                      <div>
                        <p className="text-[10px] text-emerald-700 uppercase">Present</p>
                        <p className="text-sm font-bold text-emerald-700">
                          {cls.today_present_count}
                        </p>
                      </div>
                      <div>
                        <p className="text-[10px] text-amber-700 uppercase">Late</p>
                        <p className="text-sm font-bold text-amber-700">{cls.today_late_count}</p>
                      </div>
                      <div>
                        <p className="text-[10px] text-rose-700 uppercase">Absent</p>
                        <p className="text-sm font-bold text-rose-700">{cls.today_absent_count}</p>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                      <Link
                        to={`/teacher/students?batch_id=${cls.batch_id}`}
                        className="inline-flex items-center gap-1 text-xs font-semibold text-brand-600 hover:underline min-h-[36px]"
                      >
                        View students <ArrowRight className="h-3.5 w-3.5" />
                      </Link>
                      {cls.active_student_count > 0 && (
                        <Link
                          to={`/attendance?batch_id=${cls.batch_id}`}
                          className={`inline-flex items-center gap-1.5 rounded-lg px-3 min-h-[36px] text-xs font-semibold transition-colors ${
                            cls.today_marked_count > 0
                              ? 'border border-slate-300 bg-white text-slate-700 hover:bg-slate-50'
                              : 'bg-brand-600 text-white hover:bg-brand-700'
                          }`}
                        >
                          <CalendarCheck2 className="h-3.5 w-3.5" />
                          {cls.today_marked_count > 0 ? 'View Attendance' : 'Mark Attendance'}
                        </Link>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Own Collected Receipts (ONLY when can_collect_fees === true) */}
          {dashboard.can_collect_fees && (
            <section className="rounded-2xl border border-slate-200 bg-white p-4 sm:p-5 shadow-sm space-y-3">
              <div className="flex items-center gap-2">
                <Receipt className="h-5 w-5 text-slate-600" />
                <h2 className="text-base font-semibold text-slate-900">
                  My Collected Receipts
                </h2>
              </div>

              {myReceipts.length === 0 ? (
                <p className="text-sm text-slate-500 py-2">
                  No fee receipts collected by you yet.
                </p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                      <tr>
                        <th className="py-2 pr-3">Receipt No</th>
                        <th className="py-2 px-3">Student</th>
                        <th className="py-2 px-3">Mode / Date</th>
                        <th className="py-2 px-3 text-right">Paid</th>
                        <th className="py-2 px-3">Status</th>
                        <th className="py-2 pl-3 text-right">PDF</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {myReceipts.map((r) => (
                        <tr key={r.id}>
                          <td className="py-2.5 pr-3 font-mono text-xs font-semibold text-slate-900">
                            {r.receipt_no}
                          </td>
                          <td className="py-2.5 px-3">
                            <p className="font-medium text-slate-900">{r.student_name}</p>
                            <p className="text-xs text-slate-500">
                              {formatClassLabel(r.batch_name, r.batch_academic_year)}
                            </p>
                          </td>
                          <td className="py-2.5 px-3 text-xs text-slate-600">
                            {r.payment_mode} • {formatDisplayDate(r.payment_date)}
                          </td>
                          <td className="py-2.5 px-3 text-right font-bold text-slate-900">
                            {formatINR(r.amount_paid)}
                          </td>
                          <td className="py-2.5 px-3">
                            <StatusBadge value={r.status} />
                          </td>
                          <td className="py-2.5 pl-3 text-right">
                            <button
                              type="button"
                              disabled={downloadingId === r.id}
                              onClick={() => void handleDownloadPdf(r.id, r.receipt_no)}
                              className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 min-h-[36px] text-xs font-semibold text-slate-700 hover:bg-slate-100"
                            >
                              <Download className="h-3.5 w-3.5" />
                              PDF
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          )}
        </>
      )}
    </div>
  );
}
