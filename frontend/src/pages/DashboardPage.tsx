import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowRight,
  Cake,
  CalendarCheck2,
  CheckCircle2,
  Circle,
  Clock,
  IndianRupee,
  MessageCircle,
  Rocket,
  Users,
  X,
} from 'lucide-react';
import { ApiError } from '../api/client';
import {
  attendanceApi,
  batchesApi,
  dashboardApi,
  feeHeadsApi,
  messagesApi,
  settingsApi,
  studentsApi,
} from '../api/endpoints';
import { BulkPaymentModal, type BulkPaymentTarget } from '../components/BulkPaymentModal';
import { RecordPaymentModal, type PaymentTarget } from '../components/RecordPaymentModal';
import { useToast } from '../components/Toast';
import {
  EmptyState,
  ErrorBanner,
  LoadingSkeleton,
  StatusBadge,
} from '../components/ViewStates';
import { useAuth } from '../context/AuthContext';
import type {
  DashboardOverdueStudent,
  DashboardSummaryResponse,
  FeeHead,
  StudentBirthdayItem,
} from '../types/api';
import { formatClassLabel } from '../utils/academicYear';
import {
  buildWhatsAppDirectUrl,
  formatDisplayDate,
  formatFeeMonth,
  formatSentTime,
} from '../utils/dateFormat';
import {
  currentMonthIST,
  formatINR,
  formatWhatsAppDisplay,
} from '../utils/format';
import { getTerms } from '../utils/terminology';

interface GroupedOverdueStudent {
  student_id: string;
  student_code: string;
  full_name: string;
  parent_name: string;
  parent_whatsapp: string;
  batch_id: string;
  batch_name: string;
  batch_academic_year: string | null;
  total_balance: number;
  total_due: number;
  max_days_overdue: number;
  items: DashboardOverdueStudent[];
}

function groupOverdueByStudent(items: DashboardOverdueStudent[]): GroupedOverdueStudent[] {
  const map = new Map<string, GroupedOverdueStudent>();
  for (const item of items) {
    const existing = map.get(item.student_id);
    if (existing) {
      existing.items.push(item);
      existing.total_balance += Number(item.balance_remaining || 0);
      existing.total_due += Number(item.amount_due || 0);
      existing.max_days_overdue = Math.max(existing.max_days_overdue, Number(item.days_overdue || 0));
    } else {
      map.set(item.student_id, {
        student_id: item.student_id,
        student_code: item.student_code,
        full_name: item.full_name,
        parent_name: item.parent_name,
        parent_whatsapp: item.parent_whatsapp,
        batch_id: item.batch_id,
        batch_name: item.batch_name,
        batch_academic_year: item.batch_academic_year ?? null,
        total_balance: Number(item.balance_remaining || 0),
        total_due: Number(item.amount_due || 0),
        max_days_overdue: Number(item.days_overdue || 0),
        items: [item],
      });
    }
  }
  return Array.from(map.values());
}

function formatOverdueItemPeriod(item: DashboardOverdueStudent): string {
  if (item.is_monthly === false && item.academic_year) {
    return `Session: ${item.academic_year}`;
  }
  return formatFeeMonth(item.fee_month);
}

function buildConsolidatedOverdueUrl(
  group: GroupedOverdueStudent,
  instituteUpiId?: string | null,
): string {
  const lines = group.items.map((item) => {
    const head = item.fee_head_name || item.head_name || 'Tuition Fee';
    const period = formatOverdueItemPeriod(item);
    return `• ${head} (${period}): ${formatINR(item.balance_remaining)}`;
  });
  const msgLines = [
    `Hello ${group.parent_name || 'Parent'},`,
    `Fee reminder for *${group.full_name}* (${group.student_code}):`,
    '',
    ...lines,
    '',
    `*Total Pending:* ${formatINR(group.total_balance)}`,
  ];
  if (instituteUpiId && instituteUpiId.trim()) {
    msgLines.push(`*UPI ID:* ${instituteUpiId.trim()}`);
  }
  msgLines.push('Thank you!');
  return buildWhatsAppDirectUrl(group.parent_whatsapp, msgLines.join('\n'));
}

export function DashboardPage() {
  const { user, hasRole } = useAuth();
  const { showToast } = useToast();
  const terms = getTerms(user?.institute_type);
  const canMutate = hasRole('admin', 'operator');
  const isAdmin = hasRole('admin');
  const isSchool = user?.institute_type === 'school';

  const onboardingDismissKey = `classpulse_onboarding_dismissed_${user?.institute_id || 'default'}`;

  const [feeMonth, setFeeMonth] = useState(currentMonthIST());
  const [summary, setSummary] = useState<DashboardSummaryResponse | null>(null);
  const [birthdays, setBirthdays] = useState<StudentBirthdayItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [attendanceTab, setAttendanceTab] = useState<'absent' | 'present'>('absent');
  const [alertSendingId, setAlertSendingId] = useState<string | null>(null);
  const [paymentTarget, setPaymentTarget] = useState<PaymentTarget | null>(null);
  const [bulkTarget, setBulkTarget] = useState<BulkPaymentTarget | null>(null);
  const [feeHeads, setFeeHeads] = useState<FeeHead[]>([]);

  // First-time onboarding checklist state (admin only)
  const [onboardingDismissed, setOnboardingDismissed] = useState(() => {
    try {
      return window.localStorage.getItem(onboardingDismissKey) === 'true';
    } catch {
      return false;
    }
  });
  const [hasInstituteUpi, setHasInstituteUpi] = useState(false);
  const [nonBillingCount, setNonBillingCount] = useState(0);
  const [batchCount, setBatchCount] = useState(0);

  useEffect(() => {
    try {
      setOnboardingDismissed(window.localStorage.getItem(onboardingDismissKey) === 'true');
    } catch {
      setOnboardingDismissed(false);
    }
  }, [onboardingDismissKey]);

  const handleDismissOnboarding = () => {
    setOnboardingDismissed(true);
    try {
      window.localStorage.setItem(onboardingDismissKey, 'true');
    } catch {
      // Ignore storage errors (private browsing / quota)
    }
  };

  const fetchSummary = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [data, bdayRes, settingsRes, nonBillingRes, batchesRes, feeHeadsRes] = await Promise.all([
        dashboardApi.getSummary({ fee_month: feeMonth }),
        studentsApi.getBirthdays({ days_ahead: 0 }).catch(() => ({ items: [] })),
        isAdmin ? settingsApi.getInstitute().catch(() => null) : Promise.resolve(null),
        isAdmin ? settingsApi.getNonBillingMonths().catch(() => ({ items: [] })) : Promise.resolve({ items: [] }),
        isAdmin ? batchesApi.list().catch(() => ({ items: [], total: 0 })) : Promise.resolve({ items: [], total: 0 }),
        canMutate ? feeHeadsApi.list({ is_active: true }).catch(() => ({ items: [] })) : Promise.resolve({ items: [] }),
      ]);
      setSummary(data);
      setBirthdays(bdayRes.items);
      if (canMutate) {
        setFeeHeads(feeHeadsRes.items);
      }
      if (isAdmin) {
        setHasInstituteUpi(Boolean(settingsRes?.upi_id && settingsRes.upi_id.trim().length > 0));
        setNonBillingCount(nonBillingRes.items.length);
        setBatchCount(batchesRes.total || batchesRes.items.length);
      }
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }, [feeMonth, isAdmin, canMutate]);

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
          {/* First-Time Setup Onboarding Checklist (Admin only) */}
          {isAdmin &&
            !onboardingDismissed &&
            (() => {
              const steps = [
                {
                  id: 'settings',
                  title: 'Configure Institute UPI & Holidays',
                  description: hasInstituteUpi
                    ? 'UPI configured — set holiday/non-billing months for the year.'
                    : 'Add your institute UPI ID and holiday/non-billing months.',
                  done: hasInstituteUpi && nonBillingCount > 0,
                  to: '/settings',
                  cta: 'Open Settings',
                },
                {
                  id: 'batch',
                  title: 'Create Your First Batch',
                  description: 'Define a class/batch with a default monthly fee.',
                  done: batchCount > 0,
                  to: '/batches',
                  cta: 'Create Batch',
                },
                {
                  id: 'student',
                  title: 'Enroll Your First Student',
                  description: 'Add a student and parent WhatsApp contact.',
                  done: summary.total_active_students > 0,
                  to: '/students',
                  cta: 'Add Student',
                },
                {
                  id: 'activity',
                  title: 'Mark Attendance or Collect a Fee',
                  description: 'Record today’s attendance or create your first fee receipt.',
                  done:
                    summary.today_attendance.total_marked > 0 ||
                    summary.current_month_fees.total_collected > 0,
                  to: '/attendance',
                  cta: 'Attendance',
                  secondaryTo: '/fees',
                  secondaryCta: 'Fees',
                },
              ];

              const completedCount = steps.filter((s) => s.done).length;
              if (completedCount === steps.length) return null;
              const progressPct = Math.round((completedCount / steps.length) * 100);

              return (
                <section
                  aria-label="First-Time Setup Checklist"
                  className="rounded-2xl border border-brand-200 bg-gradient-to-br from-brand-50/70 via-white to-indigo-50/40 p-4 sm:p-5 shadow-sm space-y-4"
                >
                  <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-3">
                    <div className="flex items-start gap-3">
                      <div className="h-9 w-9 rounded-xl bg-brand-600 text-white flex items-center justify-center shrink-0">
                        <Rocket className="h-4 w-4" />
                      </div>
                      <div className="min-w-0">
                        <h2 className="text-base font-bold text-slate-900">
                          First-Time Setup Checklist
                        </h2>
                        <p className="text-xs text-slate-600 mt-0.5">
                          Complete these 4 quick steps to get your institute running smoothly (
                          {completedCount} of {steps.length} done).
                        </p>
                      </div>
                    </div>

                    <button
                      type="button"
                      onClick={handleDismissOnboarding}
                      className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 min-h-[40px] text-xs font-semibold text-slate-700 hover:bg-slate-50 self-start sm:self-auto shrink-0"
                    >
                      <X className="h-3.5 w-3.5" />
                      Dismiss Checklist
                    </button>
                  </div>

                  <div className="h-2 w-full rounded-full bg-slate-200/80 overflow-hidden">
                    <div
                      className="h-full bg-brand-600 rounded-full transition-all duration-300"
                      style={{ width: `${progressPct}%` }}
                    />
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    {steps.map((step) => (
                      <div
                        key={step.id}
                        className={`rounded-xl border p-3.5 flex flex-col justify-between gap-2.5 transition-colors ${
                          step.done
                            ? 'border-emerald-200 bg-emerald-50/50'
                            : 'border-slate-200 bg-white'
                        }`}
                      >
                        <div className="flex items-start gap-2.5">
                          {step.done ? (
                            <CheckCircle2 className="h-5 w-5 text-emerald-600 shrink-0 mt-0.5" />
                          ) : (
                            <Circle className="h-5 w-5 text-slate-300 shrink-0 mt-0.5" />
                          )}
                          <div className="min-w-0">
                            <p
                              className={`text-sm font-semibold ${
                                step.done ? 'text-emerald-900 line-through' : 'text-slate-900'
                              }`}
                            >
                              {step.title}
                            </p>
                            <p className="text-xs text-slate-600 mt-0.5">{step.description}</p>
                          </div>
                        </div>

                        {!step.done && (
                          <div className="flex flex-wrap items-center gap-2 pl-7">
                            <Link
                              to={step.to}
                              className="inline-flex items-center gap-1 rounded-lg bg-brand-600 px-3 min-h-[36px] text-xs font-semibold text-white hover:bg-brand-700"
                            >
                              {step.cta}
                              <ArrowRight className="h-3.5 w-3.5" />
                            </Link>
                            {step.secondaryTo && step.secondaryCta && (
                              <Link
                                to={step.secondaryTo}
                                className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 min-h-[36px] text-xs font-semibold text-slate-700 hover:bg-slate-50"
                              >
                                {step.secondaryCta}
                                <ArrowRight className="h-3.5 w-3.5" />
                              </Link>
                            )}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                </section>
              );
            })()}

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
                          {formatClassLabel(b.batch_name, b.batch_academic_year)}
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
          {(() => {
            const unmarkedBatches = summary.today_attendance.unmarked_batches.filter(
              (b) => b.active_student_count > 0,
            );
            return (
              <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm space-y-3">
                <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Clock className="h-5 w-5 text-amber-600 shrink-0" />
                    <h2 className="text-base font-semibold text-slate-900">
                      Unmarked {terms.batches} Today ({formatDisplayDate(summary.today_date)})
                    </h2>
                  </div>
                  <span className="text-xs font-medium text-slate-500">
                    {unmarkedBatches.length} pending
                  </span>
                </div>

                {unmarkedBatches.length === 0 ? (
                  <div className="rounded-xl bg-emerald-50 border border-emerald-200 px-4 py-3 text-sm text-emerald-800 flex items-center gap-2">
                    <CheckCircle2 className="h-5 w-5 text-emerald-600 shrink-0" />
                    <span>All active {terms.batches.toLowerCase()} have attendance marked for today.</span>
                  </div>
                ) : (
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                    {unmarkedBatches.map((b) => (
                      <div
                        key={b.batch_id}
                        className="rounded-xl border border-amber-200 bg-amber-50/70 p-3.5 flex items-center justify-between gap-3"
                      >
                        <div className="min-w-0">
                          <p className="font-semibold text-sm text-slate-900 truncate">
                            {formatClassLabel(b.batch_name, b.batch_academic_year)}
                          </p>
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
            );
          })()}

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
                            <td className="py-3 px-3 text-slate-700">
                              {formatClassLabel(s.batch_name, s.batch_academic_year)}
                            </td>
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
                              {s.student_code} •{' '}
                              {formatClassLabel(s.batch_name, s.batch_academic_year)}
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
                        {s.student_code} •{' '}
                        {formatClassLabel(s.batch_name, s.batch_academic_year)}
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
                        <th className="py-2.5 px-3">{terms.batch}</th>
                        <th className="py-2.5 px-3">Overdue Breakdown</th>
                        <th className="py-2.5 px-3">Overdue</th>
                        <th className="py-2.5 px-3 text-right">Total Balance</th>
                        {canMutate && <th className="py-2.5 pl-3 text-right">Actions</th>}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {groupOverdueByStudent(summary.overdue_students).map((group) => {
                        const firstItem = group.items[0];
                        return (
                          <tr key={group.student_id} className="hover:bg-slate-50/70">
                            <td className="py-3 pr-3 align-top">
                              <p className="font-medium text-slate-900">{group.full_name}</p>
                              <p className="text-xs text-slate-500">
                                {group.student_code} • {group.parent_name} (
                                {formatWhatsAppDisplay(group.parent_whatsapp)})
                              </p>
                            </td>
                            <td className="py-3 px-3 text-slate-700 align-top">
                              {formatClassLabel(group.batch_name, group.batch_academic_year)}
                            </td>
                            <td className="py-3 px-3 align-top">
                              <ul className="space-y-1 text-xs">
                                {group.items.map((item) => {
                                  const head = item.fee_head_name || item.head_name || 'Tuition Fee';
                                  return (
                                    <li
                                      key={`${item.student_id}-${item.fee_head_id ?? 'tuition'}-${item.fee_month}`}
                                      className="flex flex-wrap items-center gap-x-1.5"
                                    >
                                      <span className="font-medium text-slate-800">{head}</span>
                                      <span className="text-slate-500">
                                        ({formatOverdueItemPeriod(item)})
                                      </span>
                                      <span className="font-semibold text-rose-700">
                                        {formatINR(item.balance_remaining)}
                                      </span>
                                    </li>
                                  );
                                })}
                              </ul>
                            </td>
                            <td className="py-3 px-3 align-top">
                              <StatusBadge
                                value="Overdue"
                                label={`${group.max_days_overdue} days`}
                              />
                            </td>
                            <td className="py-3 px-3 text-right align-top">
                              <p className="font-bold text-rose-700">
                                {formatINR(group.total_balance)}
                              </p>
                              <p className="text-xs text-slate-500">
                                {group.items.length} item{group.items.length === 1 ? '' : 's'}
                              </p>
                            </td>
                            {canMutate && (
                              <td className="py-3 pl-3 text-right align-top">
                                <div className="inline-flex items-center gap-2">
                                  <a
                                    href={buildConsolidatedOverdueUrl(
                                      group,
                                      summary.institute_upi_id,
                                    )}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    onClick={() => {
                                      void messagesApi
                                        .logSent({
                                          student_id: group.student_id,
                                          message_type: 'fee_reminder',
                                          context_key: firstItem.fee_month,
                                        })
                                        .catch(() => {});
                                    }}
                                    className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 min-h-[40px] text-xs font-semibold text-white hover:bg-emerald-700"
                                  >
                                    <MessageCircle className="h-3.5 w-3.5" />
                                    Remind
                                  </a>
                                  <button
                                    type="button"
                                    onClick={() => {
                                      if (group.items.length > 1) {
                                        setBulkTarget({
                                          student_id: group.student_id,
                                          student_code: group.student_code,
                                          full_name: group.full_name,
                                          batch_id: group.batch_id,
                                          batch_name: group.batch_name,
                                          batch_academic_year: group.batch_academic_year,
                                          fee_month: firstItem.fee_month,
                                          amount_due: group.total_due,
                                          balance_remaining: group.total_balance,
                                          fee_head_id: firstItem.fee_head_id ?? undefined,
                                          prefill_items: group.items
                                            .filter((i) => Boolean(i.fee_head_id))
                                            .map((i) => ({
                                              fee_head_id: i.fee_head_id as string,
                                              fee_month: i.fee_month,
                                            })),
                                        });
                                      } else {
                                        setPaymentTarget({
                                          student_id: firstItem.student_id,
                                          student_code: firstItem.student_code,
                                          full_name: firstItem.full_name,
                                          batch_name: firstItem.batch_name,
                                          batch_academic_year: firstItem.batch_academic_year,
                                          fee_month: firstItem.fee_month,
                                          amount_due: firstItem.amount_due,
                                          balance_remaining: firstItem.balance_remaining,
                                          fee_head_id: firstItem.fee_head_id ?? undefined,
                                        });
                                      }
                                    }}
                                    className="inline-flex items-center gap-1 rounded-lg bg-brand-600 px-3 min-h-[40px] text-xs font-semibold text-white hover:bg-brand-700"
                                  >
                                    Pay
                                  </button>
                                </div>
                              </td>
                            )}
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>

                {/* Mobile / Tablet Cards */}
                <div className="lg:hidden space-y-3">
                  {groupOverdueByStudent(summary.overdue_students).map((group) => {
                    const firstItem = group.items[0];
                    return (
                      <div
                        key={group.student_id}
                        className="rounded-xl border border-slate-200 p-4 space-y-3"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <p className="font-semibold text-slate-900 truncate">
                              {group.full_name}
                            </p>
                            <p className="text-xs text-slate-500">
                              {group.student_code} •{' '}
                              {formatClassLabel(group.batch_name, group.batch_academic_year)}
                            </p>
                            <p className="text-xs text-slate-500 mt-0.5">
                              {group.parent_name} ({formatWhatsAppDisplay(group.parent_whatsapp)})
                            </p>
                          </div>
                          <StatusBadge
                            value="Overdue"
                            label={`${group.max_days_overdue}d overdue`}
                          />
                        </div>

                        <div className="rounded-lg bg-slate-50 p-2.5 space-y-1.5 text-xs">
                          {group.items.map((item) => {
                            const head = item.fee_head_name || item.head_name || 'Tuition Fee';
                            return (
                              <div
                                key={`${item.student_id}-${item.fee_head_id ?? 'tuition'}-${item.fee_month}`}
                                className="flex items-center justify-between gap-2"
                              >
                                <span className="text-slate-700 truncate">
                                  <span className="font-medium text-slate-900">{head}</span> (
                                  {formatOverdueItemPeriod(item)})
                                </span>
                                <span className="font-semibold text-rose-700 shrink-0">
                                  {formatINR(item.balance_remaining)}
                                </span>
                              </div>
                            );
                          })}
                          <div className="flex items-center justify-between gap-2 pt-1.5 border-t border-slate-200 font-semibold">
                            <span className="text-slate-700">Total Pending</span>
                            <span className="text-rose-700">{formatINR(group.total_balance)}</span>
                          </div>
                        </div>

                        {canMutate && (
                          <div className="grid grid-cols-2 gap-2">
                            <a
                              href={buildConsolidatedOverdueUrl(group, summary.institute_upi_id)}
                              target="_blank"
                              rel="noopener noreferrer"
                              onClick={() => {
                                void messagesApi
                                  .logSent({
                                    student_id: group.student_id,
                                    message_type: 'fee_reminder',
                                    context_key: firstItem.fee_month,
                                  })
                                  .catch(() => {});
                              }}
                              className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-emerald-600 px-3 min-h-[44px] text-sm font-semibold text-white hover:bg-emerald-700"
                            >
                              <MessageCircle className="h-4 w-4" />
                              Remind
                            </a>
                            <button
                              type="button"
                              onClick={() => {
                                if (group.items.length > 1) {
                                  setBulkTarget({
                                    student_id: group.student_id,
                                    student_code: group.student_code,
                                    full_name: group.full_name,
                                    batch_id: group.batch_id,
                                    batch_name: group.batch_name,
                                    batch_academic_year: group.batch_academic_year,
                                    fee_month: firstItem.fee_month,
                                    amount_due: group.total_due,
                                    balance_remaining: group.total_balance,
                                    fee_head_id: firstItem.fee_head_id ?? undefined,
                                    prefill_items: group.items
                                      .filter((i) => Boolean(i.fee_head_id))
                                      .map((i) => ({
                                        fee_head_id: i.fee_head_id as string,
                                        fee_month: i.fee_month,
                                      })),
                                  });
                                } else {
                                  setPaymentTarget({
                                    student_id: firstItem.student_id,
                                    student_code: firstItem.student_code,
                                    full_name: firstItem.full_name,
                                    batch_name: firstItem.batch_name,
                                    batch_academic_year: firstItem.batch_academic_year,
                                    fee_month: firstItem.fee_month,
                                    amount_due: firstItem.amount_due,
                                    balance_remaining: firstItem.balance_remaining,
                                    fee_head_id: firstItem.fee_head_id ?? undefined,
                                  });
                                }
                              }}
                              className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-brand-600 px-3 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700"
                            >
                              Pay
                            </button>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              </>
            )}
          </section>
        </>
      )}

      <RecordPaymentModal
        target={paymentTarget}
        feeHeads={feeHeads}
        onClose={() => setPaymentTarget(null)}
        onSuccess={(receipt) => {
          setPaymentTarget(null);
          showToast(`Receipt ${receipt.receipt_no} saved successfully.`, 'success');
          void fetchSummary();
        }}
      />

      <BulkPaymentModal
        target={bulkTarget}
        feeHeads={feeHeads}
        isSchoolMode={isSchool}
        isAdmin={isAdmin}
        onClose={() => setBulkTarget(null)}
        onSuccess={() => {
          void fetchSummary();
        }}
      />
    </div>
  );
}
