import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowRight,
  Cake,
  CalendarCheck2,
  CheckCircle2,
  Clock,
  IndianRupee,
  MessageCircle,
  Users,
} from 'lucide-react';
import { ApiError } from '../api/client';
import { attendanceApi, dashboardApi, messagesApi, studentsApi } from '../api/endpoints';
import { RecordPaymentModal, type PaymentTarget } from '../components/RecordPaymentModal';
import { useToast } from '../components/Toast';
import {
  EmptyState,
  ErrorBanner,
  LoadingSkeleton,
  StatusBadge,
} from '../components/ViewStates';
import { useAuth } from '../context/AuthContext';
import type { DashboardSummaryResponse, StudentBirthdayItem } from '../types/api';
import {
  buildWhatsAppDirectUrl,
  formatDisplayDate,
  formatFeeMonth,
  formatSentTime,
  formatWhatsAppReminderUrl,
} from '../utils/dateFormat';
import {
  currentMonthIST,
  formatINR,
  formatWhatsAppDisplay,
} from '../utils/format';

export function DashboardPage() {
  const { hasRole } = useAuth();
  const { showToast } = useToast();
  const canMutate = hasRole('admin', 'operator');

  const [feeMonth, setFeeMonth] = useState(currentMonthIST());
  const [summary, setSummary] = useState<DashboardSummaryResponse | null>(null);
  const [birthdays, setBirthdays] = useState<StudentBirthdayItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [attendanceTab, setAttendanceTab] = useState<'absent' | 'present'>('absent');
  const [alertSendingId, setAlertSendingId] = useState<string | null>(null);
  const [paymentTarget, setPaymentTarget] = useState<PaymentTarget | null>(null);

  const fetchSummary = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [data, bdayRes] = await Promise.all([
        dashboardApi.getSummary({ fee_month: feeMonth }),
        studentsApi.getBirthdays({ days_ahead: 0 }).catch(() => ({ items: [] })),
      ]);
      setSummary(data);
      setBirthdays(bdayRes.items);
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }, [feeMonth]);

  useEffect(() => {
    void fetchSummary();
  }, [fetchSummary]);

  const handleAbsentAlert = async (attendanceId: string) => {
    setAlertSendingId(attendanceId);
    try {
      const res = await attendanceApi.sendAbsentAlert(attendanceId);
      const absentStudent = summary?.today_attendance.absent_students.find(
        (s) => s.attendance_id === attendanceId,
      );
      if (absentStudent && summary?.today_date) {
        void messagesApi
          .logSent({
            student_id: absentStudent.student_id,
            message_type: 'absent_alert',
            context_key: summary.today_date,
          })
          .catch(() => {});
      }
      setSummary((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          today_attendance: {
            ...prev.today_attendance,
            absent_students: prev.today_attendance.absent_students.map((s) =>
              s.attendance_id === attendanceId ? { ...s, alert_sent: true } : s,
            ),
          },
        };
      });
      window.open(res.whatsapp_url, '_blank', 'noopener,noreferrer');
      showToast('Absent alert marked as sent and WhatsApp opened.', 'success');
    } catch (err) {
      showToast(err instanceof ApiError ? err.message : 'Failed to send absent alert.', 'error');
    } finally {
      setAlertSendingId(null);
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Executive Dashboard</h1>
          <p className="text-sm text-slate-600 mt-0.5">
            Real-time attendance &amp; fee collection overview (IST)
          </p>
        </div>

        <div className="flex items-center gap-2">
          <label htmlFor="dash-month" className="text-sm font-medium text-slate-700 shrink-0">
            Fee Month ({formatFeeMonth(feeMonth)}):
          </label>
          <input
            id="dash-month"
            type="month"
            value={feeMonth}
            onChange={(e) => {
              if (e.target.value) setFeeMonth(e.target.value);
            }}
            className="rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm font-medium text-slate-800 focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
          />
        </div>
      </div>

      {loading && <LoadingSkeleton rows={5} cards={4} />}
      {!loading && error != null && (
        <ErrorBanner error={error} title="Unable to load dashboard summary" onRetry={fetchSummary} />
      )}

      {!loading && !error && summary && (
        <>
          {/* KPI Grid */}
          <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between">
                <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Active Students
                </p>
                <div className="h-9 w-9 rounded-xl bg-brand-50 text-brand-600 flex items-center justify-center">
                  <Users className="h-5 w-5" />
                </div>
              </div>
              <p className="mt-3 text-3xl font-bold text-slate-900">
                {summary.total_active_students}
              </p>
              <Link
                to="/students"
                className="mt-2 inline-flex items-center gap-1 text-xs font-medium text-brand-600 hover:text-brand-700"
              >
                View student directory <ArrowRight className="h-3.5 w-3.5" />
              </Link>
            </div>

            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between">
                <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Today&apos;s Attendance
                </p>
                <div className="h-9 w-9 rounded-xl bg-emerald-50 text-emerald-600 flex items-center justify-center">
                  <CalendarCheck2 className="h-5 w-5" />
                </div>
              </div>
              <p className="mt-3 text-3xl font-bold text-slate-900">
                {summary.today_attendance.attendance_percentage.toFixed(1)}%
              </p>
              <p className="mt-2 text-xs text-slate-600">
                {summary.today_attendance.present_count} Present •{' '}
                {summary.today_attendance.late_count} Late •{' '}
                {summary.today_attendance.absent_count} Absent ({summary.today_attendance.total_marked}{' '}
                marked on {formatDisplayDate(summary.today_date)})
              </p>
            </div>

            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between">
                <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Collected ({formatFeeMonth(summary.current_month_fees.fee_month)})
                </p>
                <div className="h-9 w-9 rounded-xl bg-emerald-50 text-emerald-600 flex items-center justify-center">
                  <IndianRupee className="h-5 w-5" />
                </div>
              </div>
              <p className="mt-3 text-2xl sm:text-3xl font-bold text-emerald-700">
                {formatINR(summary.current_month_fees.total_collected)}
              </p>
              <div className="mt-2.5 space-y-1">
                <div className="h-2 w-full rounded-full bg-slate-100 overflow-hidden">
                  <div
                    className="h-full bg-emerald-500 rounded-full transition-all"
                    style={{
                      width: `${Math.min(100, Math.max(0, summary.current_month_fees.collection_percentage))}%`,
                    }}
                  />
                </div>
                <p className="text-xs text-slate-600">
                  Pending ({formatFeeMonth(feeMonth)}):{' '}
                  <span className="font-semibold text-slate-900">
                    {formatINR(summary.current_month_fees.total_pending)}
                  </span>{' '}
                  ({summary.current_month_fees.collection_percentage.toFixed(1)}% collected)
                </p>
              </div>
            </div>

            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between">
                <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Overdue Balances
                </p>
                <div className="h-9 w-9 rounded-xl bg-rose-50 text-rose-600 flex items-center justify-center">
                  <AlertTriangle className="h-5 w-5" />
                </div>
              </div>
              {(() => {
                const overdueAmount =
                  summary.overdue_amount ??
                  summary.overdue_students.reduce(
                    (sum, item) => sum + Number(item.balance_remaining || 0),
                    0,
                  );
                const priorMonthsOverdue = summary.overdue_students
                  .filter((item) => item.fee_month !== summary.current_month_fees.fee_month)
                  .reduce((sum, item) => sum + Number(item.balance_remaining || 0), 0);
                const allTimePendingAmount =
                  summary.all_time_pending_amount ??
                  Number(summary.current_month_fees.total_pending || 0) + priorMonthsOverdue;
                return (
                  <>
                    <div className="mt-3 flex items-baseline justify-between gap-2 flex-wrap">
                      <p className="text-2xl sm:text-3xl font-bold text-rose-700">
                        {formatINR(overdueAmount)}
                      </p>
                      <StatusBadge
                        value="Overdue"
                        label={`${summary.overdue_students.length} overdue`}
                      />
                    </div>
                    <p className="mt-2 text-xs text-slate-600">
                      All-Time Pending:{' '}
                      <span className="font-semibold text-slate-900">
                        {formatINR(allTimePendingAmount)}
                      </span>
                    </p>
                  </>
                );
              })()}
            </div>
          </div>

          {/* Today's Birthdays Compact Card */}
          <section className="rounded-2xl border border-pink-200/80 bg-gradient-to-r from-pink-50/70 via-white to-amber-50/50 p-4 sm:p-5 shadow-sm space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <div className="h-8 w-8 rounded-xl bg-pink-100 text-pink-600 flex items-center justify-center shrink-0">
                  <Cake className="h-4 w-4" />
                </div>
                <div>
                  <h2 className="text-sm sm:text-base font-semibold text-slate-900">
                    Today&apos;s Birthdays
                  </h2>
                  <p className="text-xs text-slate-500">
                    {birthdays.length > 0
                      ? `${birthdays.length} student${birthdays.length > 1 ? 's' : ''} celebrating today`
                      : 'No student birthdays today'}
                  </p>
                </div>
              </div>
              <Link
                to="/messages"
                className="text-xs font-semibold text-brand-600 hover:text-brand-700 hover:underline shrink-0"
              >
                Open Messages →
              </Link>
            </div>

            {birthdays.length > 0 && (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
                {birthdays.map((b) => {
                  const wishText = `Happy Birthday ${b.full_name}! Wishing you a wonderful year ahead filled with learning and success. Warm wishes from all of us!`;
                  const waUrl = buildWhatsAppDirectUrl(b.parent_whatsapp, wishText);
                  const sentTimeLabel = formatSentTime(b.last_sent_at);
                  return (
                    <div
                      key={b.student_id}
                      className="rounded-xl border border-pink-200 bg-white px-3.5 py-2.5 flex items-center justify-between gap-2"
                    >
                      <div className="min-w-0">
                        <p className="text-sm font-semibold text-slate-900 truncate">
                          {b.full_name}
                        </p>
                        <p className="text-xs text-slate-500 truncate">
                          {b.batch_name}
                          {b.turns_age > 0 ? ` • Turning ${b.turns_age}` : ''}
                        </p>
                        {sentTimeLabel && (
                          <p className="text-[11px] font-medium text-emerald-700 mt-0.5">
                            Sent at {sentTimeLabel}
                          </p>
                        )}
                      </div>
                      <a
                        href={waUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        onClick={() => {
                          void messagesApi
                            .logSent({
                              student_id: b.student_id,
                              message_type: 'birthday',
                              context_key: b.birthday_date.slice(0, 4),
                            })
                            .then((logRes) => {
                              setBirthdays((prev) =>
                                prev.map((item) =>
                                  item.student_id === b.student_id
                                    ? { ...item, last_sent_at: logRes.sent_at }
                                    : item,
                                ),
                              );
                            })
                            .catch(() => {});
                        }}
                        className={`inline-flex items-center gap-1 rounded-lg px-3 min-h-[38px] text-xs font-semibold shrink-0 transition-colors ${
                          sentTimeLabel
                            ? 'border border-emerald-200 bg-emerald-50 text-emerald-700 hover:bg-emerald-100'
                            : 'bg-emerald-600 text-white hover:bg-emerald-700'
                        }`}
                      >
                        <MessageCircle className="h-3.5 w-3.5" />
                        {sentTimeLabel ? 'Re-send' : 'Wish'}
                      </a>
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          {/* Unmarked Batches Alert Banner */}
          <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm space-y-3">
            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
              <div className="flex items-center gap-2">
                <Clock className="h-5 w-5 text-amber-600 shrink-0" />
                <h2 className="text-base font-semibold text-slate-900">
                  Unmarked Batches Today ({formatDisplayDate(summary.today_date)})
                </h2>
              </div>
              <span className="text-xs font-medium text-slate-500">
                {summary.today_attendance.unmarked_batches.length} pending
              </span>
            </div>

            {summary.today_attendance.unmarked_batches.length === 0 ? (
              <div className="rounded-xl bg-emerald-50 border border-emerald-200 px-4 py-3 text-sm text-emerald-800 flex items-center gap-2">
                <CheckCircle2 className="h-5 w-5 text-emerald-600 shrink-0" />
                <span>All active batches have attendance marked for today.</span>
              </div>
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                {summary.today_attendance.unmarked_batches.map((b) => (
                  <div
                    key={b.batch_id}
                    className="rounded-xl border border-amber-200 bg-amber-50/70 p-3.5 flex items-center justify-between gap-3"
                  >
                    <div className="min-w-0">
                      <p className="font-semibold text-sm text-slate-900 truncate">{b.batch_name}</p>
                      <p className="text-xs text-slate-600">
                        {b.active_student_count} active student
                        {b.active_student_count === 1 ? '' : 's'}
                      </p>
                    </div>
                    {canMutate && (
                      <Link
                        to={`/attendance?batch_id=${b.batch_id}&date=${summary.today_date}`}
                        className="inline-flex items-center justify-center rounded-lg bg-amber-600 px-3 min-h-[44px] text-xs font-semibold text-white hover:bg-amber-700 shrink-0"
                      >
                        Mark Now
                      </Link>
                    )}
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Today's Attendance Drill-Down */}
          <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm space-y-4">
            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
              <div>
                <h2 className="text-base font-semibold text-slate-900">
                  Today&apos;s Attendance Drill-Down
                </h2>
                <p className="text-xs text-slate-500">
                  Quick parent WhatsApp alerts for absent students
                </p>
              </div>
              <div className="flex rounded-xl bg-slate-100 p-1 self-start sm:self-auto">
                <button
                  type="button"
                  onClick={() => setAttendanceTab('absent')}
                  className={`rounded-lg px-3.5 min-h-[40px] text-xs sm:text-sm font-medium transition-colors ${
                    attendanceTab === 'absent'
                      ? 'bg-white text-slate-900 shadow-sm'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  Absent ({summary.today_attendance.absent_students.length})
                </button>
                <button
                  type="button"
                  onClick={() => setAttendanceTab('present')}
                  className={`rounded-lg px-3.5 min-h-[40px] text-xs sm:text-sm font-medium transition-colors ${
                    attendanceTab === 'present'
                      ? 'bg-white text-slate-900 shadow-sm'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  Present &amp; Late ({summary.today_attendance.present_or_late_students.length})
                </button>
              </div>
            </div>

            {attendanceTab === 'absent' ? (
              summary.today_attendance.absent_students.length === 0 ? (
                <EmptyState
                  icon={CheckCircle2}
                  title="No absent students marked today"
                  description="Either all marked students are Present/Late or attendance has not been submitted yet."
                />
              ) : (
                <>
                  {/* Desktop Table */}
                  <div className="hidden md:block overflow-x-auto">
                    <table className="w-full text-left text-sm">
                      <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                        <tr>
                          <th className="py-2.5 pr-3">Student</th>
                          <th className="py-2.5 px-3">Batch</th>
                          <th className="py-2.5 px-3">Parent WhatsApp</th>
                          <th className="py-2.5 px-3">Alert Status</th>
                          {canMutate && <th className="py-2.5 pl-3 text-right">Action</th>}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {summary.today_attendance.absent_students.map((s) => (
                          <tr key={s.attendance_id} className="hover:bg-slate-50/70">
                            <td className="py-3 pr-3">
                              <p className="font-medium text-slate-900">{s.full_name}</p>
                              <p className="text-xs font-mono text-slate-500">{s.student_code}</p>
                            </td>
                            <td className="py-3 px-3 text-slate-700">{s.batch_name}</td>
                            <td className="py-3 px-3 font-mono text-xs text-slate-700">
                              {formatWhatsAppDisplay(s.parent_whatsapp)}
                            </td>
                            <td className="py-3 px-3">
                              <StatusBadge
                                value={s.alert_sent ? 'Paid' : 'Pending'}
                                label={s.alert_sent ? 'Alert Sent' : 'Not Sent'}
                              />
                            </td>
                            {canMutate && (
                              <td className="py-3 pl-3 text-right">
                                <button
                                  type="button"
                                  disabled={alertSendingId === s.attendance_id}
                                  onClick={() => void handleAbsentAlert(s.attendance_id)}
                                  className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 min-h-[40px] text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-60"
                                >
                                  <MessageCircle className="h-4 w-4" />
                                  {s.alert_sent ? 'Resend Alert' : 'WhatsApp Alert'}
                                </button>
                              </td>
                            )}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  {/* Mobile Cards */}
                  <div className="md:hidden space-y-3">
                    {summary.today_attendance.absent_students.map((s) => (
                      <div
                        key={s.attendance_id}
                        className="rounded-xl border border-slate-200 p-3.5 space-y-2.5"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <p className="font-semibold text-slate-900 truncate">{s.full_name}</p>
                            <p className="text-xs text-slate-500">
                              {s.student_code} • {s.batch_name}
                            </p>
                          </div>
                          <StatusBadge
                            value={s.alert_sent ? 'Paid' : 'Pending'}
                            label={s.alert_sent ? 'Sent' : 'Not Sent'}
                          />
                        </div>
                        <p className="text-xs font-mono text-slate-600">
                          {formatWhatsAppDisplay(s.parent_whatsapp)}
                        </p>
                        {canMutate && (
                          <button
                            type="button"
                            disabled={alertSendingId === s.attendance_id}
                            onClick={() => void handleAbsentAlert(s.attendance_id)}
                            className="w-full inline-flex items-center justify-center gap-2 rounded-xl bg-emerald-600 px-3 min-h-[44px] text-sm font-semibold text-white hover:bg-emerald-700 disabled:opacity-60"
                          >
                            <MessageCircle className="h-4 w-4" />
                            {s.alert_sent ? 'Resend WhatsApp Alert' : 'Send WhatsApp Alert'}
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                </>
              )
            ) : summary.today_attendance.present_or_late_students.length === 0 ? (
              <EmptyState
                icon={Users}
                title="No Present or Late records yet today"
                description="Mark attendance for your active batches to see Present and Late students here."
              />
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
                {summary.today_attendance.present_or_late_students.map((s) => (
                  <div
                    key={s.student_id}
                    className="rounded-xl border border-slate-200 px-3.5 py-2.5 flex items-center justify-between gap-2"
                  >
                    <div className="min-w-0">
                      <p className="text-sm font-medium text-slate-900 truncate">{s.full_name}</p>
                      <p className="text-xs text-slate-500 truncate">
                        {s.student_code} • {s.batch_name}
                      </p>
                    </div>
                    <StatusBadge value={s.status} />
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Overdue Students List */}
          <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm space-y-4">
            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
              <div>
                <h2 className="text-base font-semibold text-slate-900">
                  Overdue Students (&gt; 7 Days Past Due Date)
                </h2>
                <p className="text-xs text-slate-500">
                  Evaluates current and prior unpaid months using clamped billing cycle days
                </p>
              </div>
              <Link
                to="/fees"
                className="text-sm font-medium text-brand-600 hover:text-brand-700 inline-flex items-center gap-1"
              >
                Open Full Fee Ledger <ArrowRight className="h-4 w-4" />
              </Link>
            </div>

            {summary.overdue_students.length === 0 ? (
              <EmptyState
                icon={CheckCircle2}
                title="Zero overdue fee balances"
                description="No students have unpaid balances more than 7 days past their clamped due date."
              />
            ) : (
              <>
                {/* Desktop Table */}
                <div className="hidden lg:block overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                      <tr>
                        <th className="py-2.5 pr-3">Student</th>
                        <th className="py-2.5 px-3">Batch</th>
                        <th className="py-2.5 px-3">Fee Month</th>
                        <th className="py-2.5 px-3">Clamped Due Date</th>
                        <th className="py-2.5 px-3">Overdue</th>
                        <th className="py-2.5 px-3 text-right">Balance</th>
                        {canMutate && <th className="py-2.5 pl-3 text-right">Actions</th>}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {summary.overdue_students.map((item) => (
                        <tr
                          key={`${item.student_id}-${item.fee_month}`}
                          className="hover:bg-slate-50/70"
                        >
                          <td className="py-3 pr-3">
                            <p className="font-medium text-slate-900">{item.full_name}</p>
                            <p className="text-xs text-slate-500">
                              {item.student_code} • {item.parent_name} (
                              {formatWhatsAppDisplay(item.parent_whatsapp)})
                            </p>
                          </td>
                          <td className="py-3 px-3 text-slate-700">{item.batch_name}</td>
                          <td className="py-3 px-3 font-medium text-slate-800">
                            {formatFeeMonth(item.fee_month)}
                          </td>
                          <td className="py-3 px-3 text-slate-700">
                            {formatDisplayDate(item.due_date)}
                          </td>
                          <td className="py-3 px-3">
                            <StatusBadge value="Overdue" label={`${item.days_overdue} days`} />
                          </td>
                          <td className="py-3 px-3 text-right">
                            <p className="font-bold text-rose-700">
                              {formatINR(item.balance_remaining)}
                            </p>
                            <p className="text-xs text-slate-500">
                              of {formatINR(item.amount_due)}
                            </p>
                          </td>
                          {canMutate && (
                            <td className="py-3 pl-3 text-right">
                              <div className="inline-flex items-center gap-2">
                                {item.whatsapp_reminder_url && (
                                  <a
                                    href={formatWhatsAppReminderUrl(
                                      item.whatsapp_reminder_url,
                                      item.fee_month,
                                    )}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    onClick={() => {
                                      void messagesApi
                                        .logSent({
                                          student_id: item.student_id,
                                          message_type: 'fee_reminder',
                                          context_key: item.fee_month,
                                        })
                                        .catch(() => {});
                                    }}
                                    className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 min-h-[40px] text-xs font-semibold text-white hover:bg-emerald-700"
                                  >
                                    <MessageCircle className="h-3.5 w-3.5" />
                                    Remind
                                  </a>
                                )}
                                <button
                                  type="button"
                                  onClick={() =>
                                    setPaymentTarget({
                                      student_id: item.student_id,
                                      student_code: item.student_code,
                                      full_name: item.full_name,
                                      batch_name: item.batch_name,
                                      fee_month: item.fee_month,
                                      amount_due: item.amount_due,
                                      balance_remaining: item.balance_remaining,
                                    })
                                  }
                                  className="inline-flex items-center gap-1 rounded-lg bg-brand-600 px-3 min-h-[40px] text-xs font-semibold text-white hover:bg-brand-700"
                                >
                                  Pay
                                </button>
                              </div>
                            </td>
                          )}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {/* Mobile / Tablet Cards */}
                <div className="lg:hidden space-y-3">
                  {summary.overdue_students.map((item) => (
                    <div
                      key={`${item.student_id}-${item.fee_month}`}
                      className="rounded-xl border border-slate-200 p-4 space-y-3"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <p className="font-semibold text-slate-900 truncate">{item.full_name}</p>
                          <p className="text-xs text-slate-500">
                            {item.student_code} • {item.batch_name}
                          </p>
                        </div>
                        <StatusBadge value="Overdue" label={`${item.days_overdue}d overdue`} />
                      </div>

                      <div className="grid grid-cols-2 gap-2 text-xs bg-slate-50 rounded-lg p-2.5">
                        <div>
                          <span className="text-slate-500">Fee Month: </span>
                          <span className="font-semibold text-slate-900">
                            {formatFeeMonth(item.fee_month)}
                          </span>
                        </div>
                        <div>
                          <span className="text-slate-500">Due: </span>
                          <span className="font-semibold text-slate-900">
                            {formatDisplayDate(item.due_date)}
                          </span>
                        </div>
                        <div>
                          <span className="text-slate-500">Balance: </span>
                          <span className="font-bold text-rose-700">
                            {formatINR(item.balance_remaining)}
                          </span>
                        </div>
                        <div>
                          <span className="text-slate-500">Total Due: </span>
                          <span className="font-medium text-slate-800">
                            {formatINR(item.amount_due)}
                          </span>
                        </div>
                      </div>

                      {canMutate && (
                        <div className="grid grid-cols-2 gap-2">
                          {item.whatsapp_reminder_url ? (
                            <a
                              href={formatWhatsAppReminderUrl(
                                item.whatsapp_reminder_url,
                                item.fee_month,
                              )}
                              target="_blank"
                              rel="noopener noreferrer"
                              onClick={() => {
                                void messagesApi
                                  .logSent({
                                    student_id: item.student_id,
                                    message_type: 'fee_reminder',
                                    context_key: item.fee_month,
                                  })
                                  .catch(() => {});
                              }}
                              className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-emerald-600 px-3 min-h-[44px] text-sm font-semibold text-white hover:bg-emerald-700"
                            >
                              <MessageCircle className="h-4 w-4" />
                              WhatsApp
                            </a>
                          ) : (
                            <div />
                          )}
                          <button
                            type="button"
                            onClick={() =>
                              setPaymentTarget({
                                student_id: item.student_id,
                                student_code: item.student_code,
                                full_name: item.full_name,
                                batch_name: item.batch_name,
                                fee_month: item.fee_month,
                                amount_due: item.amount_due,
                                balance_remaining: item.balance_remaining,
                              })
                            }
                            className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-brand-600 px-3 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700"
                          >
                            Record Fee
                          </button>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </>
            )}
          </section>
        </>
      )}

      <RecordPaymentModal
        target={paymentTarget}
        onClose={() => setPaymentTarget(null)}
        onSuccess={(receipt) => {
          setPaymentTarget(null);
          showToast(`Receipt ${receipt.receipt_no} saved successfully.`, 'success');
          void fetchSummary();
        }}
      />
    </div>
  );
}
