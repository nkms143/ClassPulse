import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  CalendarCheck2,
  Check,
  CheckCircle2,
  Clock,
  Info,
  Keyboard,
  Lock,
  MessageCircle,
  Search,
  Unlock,
  Users,
  X,
} from 'lucide-react';
import { ApiError } from '../api/client';
import { attendanceApi, batchesApi, messagesApi, studentsApi } from '../api/endpoints';
import { Modal } from '../components/Modal';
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
  AttendanceLogItem,
  AttendanceSheetResponse,
  AttendanceSheetStudent,
  AttendanceStatus,
  BatchItem,
  StudentItem,
} from '../types/api';
import { formatDisplayDate } from '../utils/dateFormat';
import {
  formatDateTimeIST,
  formatWhatsAppDisplay,
  todayIST,
  yesterdayIST,
} from '../utils/format';

export function AttendancePage() {
  const { user, hasRole } = useAuth();
  const { showToast } = useToast();
  const [searchParams, setSearchParams] = useSearchParams();
  const canMutate = hasRole('admin', 'operator', 'teacher');

  const initialTab = searchParams.get('tab') === 'logs' ? 'logs' : 'mark';
  const [activeTab, setActiveTab] = useState<'mark' | 'logs'>(initialTab);

  // Shared Batches list
  const [batches, setBatches] = useState<BatchItem[]>([]);
  const [batchesLoading, setBatchesLoading] = useState(true);
  const [batchesError, setBatchesError] = useState<unknown>(null);

  // Mark Sheet state
  const [selectedBatchId, setSelectedBatchId] = useState<string>(searchParams.get('batch_id') ?? '');
  const [attendanceDate, setAttendanceDate] = useState<string>(
    searchParams.get('date') ?? todayIST(),
  );
  const [sheet, setSheet] = useState<AttendanceSheetResponse | null>(null);
  const [batchActiveStudents, setBatchActiveStudents] = useState<StudentItem[]>([]);
  const [draftStatuses, setDraftStatuses] = useState<Record<string, AttendanceStatus>>({});
  const [sheetLoading, setSheetLoading] = useState(false);
  const [sheetError, setSheetError] = useState<unknown>(null);
  const [saveError, setSaveError] = useState<unknown>(null);
  const [saving, setSaving] = useState(false);
  const [isRegisterLocked, setIsRegisterLocked] = useState(false);
  const [hasUnlockedManually, setHasUnlockedManually] = useState(false);
  const [unlockConfirmOpen, setUnlockConfirmOpen] = useState(false);
  const [sheetSearch, setSheetSearch] = useState('');
  const [alertLoadingId, setAlertLoadingId] = useState<string | null>(null);
  const rowRefs = useRef<Array<HTMLDivElement | null>>([]);

  // Logs state
  const [logDateFrom, setLogDateFrom] = useState('');
  const [logDateTo, setLogDateTo] = useState('');
  const [logBatchId, setLogBatchId] = useState('');
  const [logStatus, setLogStatus] = useState<'' | AttendanceStatus>('');
  const [logAlertSent, setLogAlertSent] = useState<'' | 'true' | 'false'>('');
  const [logPage, setLogPage] = useState(1);
  const [logs, setLogs] = useState<AttendanceLogItem[]>([]);
  const [logsTotal, setLogsTotal] = useState(0);
  const [logsLoading, setLogsLoading] = useState(false);
  const [logsError, setLogsError] = useState<unknown>(null);

  const loadBatches = useCallback(async () => {
    setBatchesLoading(true);
    setBatchesError(null);
    try {
      const res = await batchesApi.list({ is_active: true });
      setBatches(res.items);
      setSelectedBatchId((prev) => {
        if (prev && res.items.some((b) => b.id === prev)) return prev;
        return res.items[0]?.id ?? '';
      });
    } catch (err) {
      setBatchesError(err);
    } finally {
      setBatchesLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadBatches();
  }, [loadBatches]);

  const todayStr = todayIST();
  const yesterdayStr = yesterdayIST();
  const selectedBatch = useMemo(
    () => batches.find((b) => b.id === selectedBatchId) ?? null,
    [batches, selectedBatchId],
  );
  const isFutureDate = attendanceDate > todayStr;
  const isBeforeBatchStart = Boolean(
    selectedBatch?.start_date && attendanceDate < selectedBatch.start_date,
  );
  const isOperatorRestrictedDate =
    (user?.role === 'operator' || user?.role === 'teacher') && attendanceDate < yesterdayStr;

  const effectiveMinDate = useMemo(() => {
    const batchStart = selectedBatch?.start_date ?? undefined;
    if (user?.role === 'operator' || user?.role === 'teacher') {
      if (batchStart && batchStart > yesterdayStr) return batchStart;
      return yesterdayStr;
    }
    return batchStart;
  }, [selectedBatch, user?.role, yesterdayStr]);

  const loadBatchStudents = useCallback(async () => {
    // Teachers do not have access to GET /api/v1/students (403); skip mid-month joiner lookup.
    if (!selectedBatchId || user?.role === 'teacher') {
      setBatchActiveStudents([]);
      return;
    }
    try {
      const firstPage = await studentsApi.list({
        batch_id: selectedBatchId,
        status: 'Active',
        page: 1,
        page_size: 100,
      });
      let all = firstPage.items;
      const totalPages = Math.ceil(firstPage.total / 100);
      for (let p = 2; p <= totalPages; p += 1) {
        const nextPage = await studentsApi.list({
          batch_id: selectedBatchId,
          status: 'Active',
          page: p,
          page_size: 100,
        });
        all = all.concat(nextPage.items);
      }
      setBatchActiveStudents(all);
    } catch {
      setBatchActiveStudents([]);
    }
  }, [selectedBatchId, user?.role]);

  useEffect(() => {
    if (activeTab === 'mark') {
      void loadBatchStudents();
    }
  }, [activeTab, loadBatchStudents]);

  const loadSheet = useCallback(async () => {
    setSaveError(null);
    setHasUnlockedManually(false);
    setUnlockConfirmOpen(false);
    if (!selectedBatchId || !attendanceDate || isFutureDate || isBeforeBatchStart) {
      setSheet(null);
      setIsRegisterLocked(false);
      return;
    }
    setSheetLoading(true);
    setSheetError(null);
    try {
      const data = await attendanceApi.getSheet({
        batch_id: selectedBatchId,
        attendance_date: attendanceDate,
      });
      setSheet(data);
      const initialDraft: Record<string, AttendanceStatus> = {};
      for (const s of data.students) {
        initialDraft[s.student_id] = s.status;
      }
      setDraftStatuses(initialDraft);
      const allLoadedSaved =
        data.students.length > 0 && data.students.every((s) => s.is_saved);
      setIsRegisterLocked(allLoadedSaved);
    } catch (err) {
      setSheetError(err);
      setIsRegisterLocked(false);
    } finally {
      setSheetLoading(false);
    }
  }, [selectedBatchId, attendanceDate, isFutureDate, isBeforeBatchStart]);

  useEffect(() => {
    if (activeTab === 'mark') {
      void loadSheet();
    }
  }, [activeTab, loadSheet]);

  const loadLogs = useCallback(async () => {
    setLogsLoading(true);
    setLogsError(null);
    try {
      const res = await attendanceApi.listLogs({
        date_from: logDateFrom || undefined,
        date_to: logDateTo || undefined,
        batch_id: logBatchId || undefined,
        status: logStatus || undefined,
        alert_sent: logAlertSent === '' ? undefined : logAlertSent === 'true',
        page: logPage,
        page_size: 20,
      });
      setLogs(res.items);
      setLogsTotal(res.total);
    } catch (err) {
      setLogsError(err);
    } finally {
      setLogsLoading(false);
    }
  }, [logDateFrom, logDateTo, logBatchId, logStatus, logAlertSent, logPage]);

  useEffect(() => {
    if (activeTab === 'logs') {
      void loadLogs();
    }
  }, [activeTab, loadLogs]);

  const switchTab = (tab: 'mark' | 'logs') => {
    setActiveTab(tab);
    const next = new URLSearchParams(searchParams);
    next.set('tab', tab);
    setSearchParams(next, { replace: true });
  };

  const enrollmentByStudentId = useMemo(() => {
    const map = new Map<string, string>();
    for (const s of batchActiveStudents) {
      map.set(s.id, s.enrollment_date);
    }
    return map;
  }, [batchActiveStudents]);

  const eligibleSheetStudents = useMemo(() => {
    if (!sheet) return [];
    return sheet.students.filter((s) => {
      const enrollmentDate = enrollmentByStudentId.get(s.student_id);
      return !enrollmentDate || enrollmentDate <= attendanceDate;
    });
  }, [sheet, enrollmentByStudentId, attendanceDate]);

  const excludedNewStudentsCount = useMemo(
    () => batchActiveStudents.filter((s) => s.enrollment_date > attendanceDate).length,
    [batchActiveStudents, attendanceDate],
  );

  const allEligibleSaved = useMemo(
    () =>
      eligibleSheetStudents.length > 0 &&
      eligibleSheetStudents.every((s) => s.is_saved),
    [eligibleSheetStudents],
  );

  useEffect(() => {
    if (!sheet) {
      setIsRegisterLocked(false);
      return;
    }
    if (!hasUnlockedManually) {
      setIsRegisterLocked(allEligibleSaved);
    }
  }, [sheet, allEligibleSaved, hasUnlockedManually]);

  const canEditSheet = Boolean(
    canMutate &&
      sheet &&
      sheet.is_editable &&
      !isFutureDate &&
      !isBeforeBatchStart &&
      !isOperatorRestrictedDate &&
      eligibleSheetStudents.length > 0,
  );

  const isEditingAllowed = Boolean(canEditSheet && !isRegisterLocked);

  const setStudentStatus = (studentId: string, status: AttendanceStatus) => {
    if (!isEditingAllowed) return;
    setDraftStatuses((prev) => ({ ...prev, [studentId]: status }));
  };

  const markAllPresent = () => {
    if (!isEditingAllowed || !sheet) return;
    const next: Record<string, AttendanceStatus> = {};
    for (const s of eligibleSheetStudents) {
      next[s.student_id] = 'Present';
    }
    setDraftStatuses(next);
  };

  const handleConfirmUnlock = () => {
    setHasUnlockedManually(true);
    setIsRegisterLocked(false);
    setUnlockConfirmOpen(false);
  };

  const handleCancelUnlock = () => {
    if (sheet) {
      const resetDraft: Record<string, AttendanceStatus> = {};
      for (const s of sheet.students) {
        resetDraft[s.student_id] = s.status;
      }
      setDraftStatuses(resetDraft);
    }
    setSaveError(null);
    setHasUnlockedManually(false);
    setIsRegisterLocked(allEligibleSaved);
  };

  const handleBulkSave = useCallback(async () => {
    if (!sheet || !isEditingAllowed || saving) return;
    setSaving(true);
    setSaveError(null);
    try {
      const payload = {
        batch_id: sheet.batch_id,
        attendance_date: sheet.attendance_date,
        records: eligibleSheetStudents.map((s) => ({
          student_id: s.student_id,
          status: draftStatuses[s.student_id] ?? s.status,
        })),
      };
      const res = await attendanceApi.bulkSave(payload);
      showToast(
        `Saved attendance for ${res.total_processed} student${res.total_processed === 1 ? '' : 's'}.`,
        'success',
      );
      setHasUnlockedManually(false);
      setIsRegisterLocked(true);
      await loadSheet();
    } catch (err) {
      setSaveError(err);
      showToast(
        err instanceof ApiError ? err.message : 'Failed to save attendance.',
        'error',
      );
    } finally {
      setSaving(false);
    }
  }, [sheet, isEditingAllowed, saving, eligibleSheetStudents, draftStatuses, showToast, loadSheet]);

  // Ctrl+S / Cmd+S shortcut on desktop (disabled when locked)
  useEffect(() => {
    if (activeTab !== 'mark' || !isEditingAllowed) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
        e.preventDefault();
        void handleBulkSave();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [activeTab, isEditingAllowed, handleBulkSave]);

  const handleAbsentAlert = async (attendanceId: string) => {
    setAlertLoadingId(attendanceId);
    try {
      const res = await attendanceApi.sendAbsentAlert(attendanceId);
      const sheetMatch = sheet?.students.find((s) => s.attendance_id === attendanceId);
      const logMatch = logs.find((l) => l.id === attendanceId);
      const targetStudentId = sheetMatch?.student_id ?? logMatch?.student_id;
      const targetDate = sheet?.attendance_date ?? logMatch?.attendance_date ?? todayIST();
      if (targetStudentId) {
        void messagesApi
          .logSent({
            student_id: targetStudentId,
            message_type: 'absent_alert',
            context_key: targetDate,
          })
          .catch(() => {});
      }
      setSheet((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          students: prev.students.map((s) =>
            s.attendance_id === attendanceId ? { ...s, alert_sent: true } : s,
          ),
        };
      });
      setLogs((prev) =>
        prev.map((l) =>
          l.id === attendanceId
            ? { ...l, alert_sent: true, alert_sent_at: res.alert_sent_at }
            : l,
        ),
      );
      window.open(res.whatsapp_url, '_blank', 'noopener,noreferrer');
      showToast('Absent alert marked as sent and WhatsApp opened.', 'success');
    } catch (err) {
      showToast(err instanceof ApiError ? err.message : 'Failed to trigger alert.', 'error');
    } finally {
      setAlertLoadingId(null);
    }
  };

  const filteredSheetStudents = useMemo(() => {
    const q = sheetSearch.trim().toLowerCase();
    if (!q) return eligibleSheetStudents;
    return eligibleSheetStudents.filter(
      (s) =>
        s.full_name.toLowerCase().includes(q) ||
        s.student_code.toLowerCase().includes(q) ||
        s.parent_name.toLowerCase().includes(q),
    );
  }, [eligibleSheetStudents, sheetSearch]);

  const counts = useMemo(() => {
    const summary = { Present: 0, Absent: 0, Late: 0 };
    for (const s of eligibleSheetStudents) {
      const st = draftStatuses[s.student_id] ?? s.status;
      summary[st] += 1;
    }
    return summary;
  }, [eligibleSheetStudents, draftStatuses]);

  const handleRowKeyDown = (
    e: React.KeyboardEvent<HTMLDivElement>,
    student: AttendanceSheetStudent,
    idx: number,
  ) => {
    const key = e.key.toLowerCase();
    if (key === 'arrowdown') {
      e.preventDefault();
      rowRefs.current[idx + 1]?.focus();
      return;
    }
    if (key === 'arrowup') {
      e.preventDefault();
      rowRefs.current[idx - 1]?.focus();
      return;
    }
    if (!isEditingAllowed) return;
    if (key === 'p') {
      e.preventDefault();
      setStudentStatus(student.student_id, 'Present');
      rowRefs.current[idx + 1]?.focus();
    } else if (key === 'a') {
      e.preventDefault();
      setStudentStatus(student.student_id, 'Absent');
      rowRefs.current[idx + 1]?.focus();
    } else if (key === 'l') {
      e.preventDefault();
      setStudentStatus(student.student_id, 'Late');
      rowRefs.current[idx + 1]?.focus();
    }
  };

  return (
    <div className="space-y-6">
      {/* Header & Tabs */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Daily Attendance</h1>
          <p className="text-sm text-slate-600 mt-0.5">
            Fast batch marking and searchable attendance history with 1-click WhatsApp absent alerts
          </p>
        </div>

        <div className="flex rounded-xl bg-slate-200/70 p-1 self-start sm:self-auto">
          <button
            type="button"
            onClick={() => switchTab('mark')}
            className={`rounded-lg px-4 min-h-[44px] text-sm font-semibold transition-colors ${
              activeTab === 'mark'
                ? 'bg-white text-slate-900 shadow-sm'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Mark Attendance
          </button>
          <button
            type="button"
            onClick={() => switchTab('logs')}
            className={`rounded-lg px-4 min-h-[44px] text-sm font-semibold transition-colors ${
              activeTab === 'logs'
                ? 'bg-white text-slate-900 shadow-sm'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Attendance Logs
          </button>
        </div>
      </div>

      {batchesLoading && <LoadingSkeleton rows={4} cards={0} />}
      {!batchesLoading && batchesError != null && (
        <ErrorBanner error={batchesError} title="Unable to load batches" onRetry={loadBatches} />
      )}

      {!batchesLoading && !batchesError && activeTab === 'mark' && (
        <div className="space-y-4">
          {batches.length === 0 ? (
            <EmptyState
              icon={CalendarCheck2}
              title="No active batches found"
              description="Create an active batch first before marking daily attendance."
            />
          ) : (
            <>
              {/* Batch & Date Selector */}
              <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm grid grid-cols-1 md:grid-cols-3 gap-4 items-end">
                <div>
                  <label
                    htmlFor="att-batch"
                    className="block text-sm font-medium text-slate-700 mb-1"
                  >
                    Select Active Batch
                  </label>
                  <select
                    id="att-batch"
                    value={selectedBatchId}
                    onChange={(e) => setSelectedBatchId(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
                  >
                    {batches.map((b) => (
                      <option key={b.id} value={b.id}>
                        {formatClassLabel(b.batch_name, b.batch_academic_year ?? b.academic_year)} ({b.active_student_count} active)
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label
                    htmlFor="att-date"
                    className="block text-sm font-medium text-slate-700 mb-1"
                  >
                    Attendance Date (IST)
                  </label>
                  <input
                    id="att-date"
                    type="date"
                    max={todayStr}
                    min={effectiveMinDate}
                    value={attendanceDate}
                    onChange={(e) => {
                      if (e.target.value) setAttendanceDate(e.target.value);
                    }}
                    className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
                  />
                </div>

                <div>
                  <label
                    htmlFor="att-search"
                    className="block text-sm font-medium text-slate-700 mb-1"
                  >
                    Quick Filter Student
                  </label>
                  <div className="relative">
                    <Search className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                    <input
                      id="att-search"
                      type="text"
                      value={sheetSearch}
                      onChange={(e) => setSheetSearch(e.target.value)}
                      placeholder="Name or Student ID..."
                      className="w-full rounded-xl border border-slate-300 pl-9 pr-3.5 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
                    />
                  </div>
                </div>
              </div>

              {/* Date / Role Guard Notices */}
              {isFutureDate && (
                <div
                  role="alert"
                  className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
                >
                  Future attendance dates (after {formatDisplayDate(todayStr)}) are not allowed.
                </div>
              )}

              {!isFutureDate && isBeforeBatchStart && selectedBatch?.start_date && (
                <div
                  role="alert"
                  className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
                >
                  Attendance date ({formatDisplayDate(attendanceDate)}) cannot be earlier than the
                  batch start date ({formatDisplayDate(selectedBatch.start_date)}).
                </div>
              )}

              {!isFutureDate && !isBeforeBatchStart && isOperatorRestrictedDate && (
                <div
                  role="alert"
                  className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"
                >
                  Operators may only mark or edit attendance for <strong>Today</strong> (
                  {formatDisplayDate(todayStr)}) and <strong>Yesterday</strong> (
                  {formatDisplayDate(yesterdayStr)}). Contact an Admin to modify older records.
                </div>
              )}

              {!isFutureDate && !isBeforeBatchStart && user?.role === 'viewer' && (
                <div className="rounded-xl border border-slate-200 bg-slate-100 px-4 py-3 text-sm text-slate-700">
                  Read-only viewer mode: attendance status toggles and saving are disabled.
                </div>
              )}

              {!isFutureDate && !isBeforeBatchStart && excludedNewStudentsCount > 0 && (
                <div
                  role="status"
                  className="rounded-xl border border-sky-200 bg-sky-50/80 px-4 py-3 text-xs sm:text-sm text-sky-900 flex items-start gap-2.5"
                >
                  <Info className="h-4 w-4 text-sky-600 shrink-0 mt-0.5" />
                  <span>
                    {excludedNewStudentsCount} newly enrolled student
                    {excludedNewStudentsCount === 1 ? ' is' : 's are'} excluded for{' '}
                    <strong>{formatDisplayDate(attendanceDate)}</strong> because{' '}
                    {excludedNewStudentsCount === 1 ? 'their' : 'their'} enrollment date is after
                    this selected date.
                  </span>
                </div>
              )}

              {saveError != null && (
                <ErrorBanner
                  error={saveError}
                  title="Attendance validation error"
                  onRetry={() => setSaveError(null)}
                />
              )}

              {!isFutureDate && !isBeforeBatchStart && sheetLoading && (
                <LoadingSkeleton rows={6} cards={0} />
              )}
              {!isFutureDate && !isBeforeBatchStart && !sheetLoading && sheetError != null && (
                <ErrorBanner
                  error={sheetError}
                  title="Unable to load attendance sheet"
                  onRetry={loadSheet}
                />
              )}

              {!isFutureDate && !isBeforeBatchStart && !sheetLoading && !sheetError && sheet && (
                <>
                  {eligibleSheetStudents.length === 0 ? (
                    <EmptyState
                      icon={Users}
                      title="No eligible active students for this date"
                      description={
                        excludedNewStudentsCount > 0
                          ? `All ${excludedNewStudentsCount} active student(s) in this batch enrolled after ${formatDisplayDate(attendanceDate)}.`
                          : 'Assign active students to this batch in the Students Directory to mark attendance.'
                      }
                    />
                  ) : (
                    <div className="rounded-2xl border border-slate-200 bg-white shadow-sm overflow-hidden">
                      {/* Sheet Summary & Controls */}
                      <div className="p-4 border-b border-slate-200 bg-slate-50/70 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-xs font-semibold text-slate-700 mr-1">
                            {formatClassLabel(sheet.batch_name, sheet.batch_academic_year)} • {formatDisplayDate(sheet.attendance_date)}
                          </span>
                          {isRegisterLocked && (
                            <span className="inline-flex items-center gap-1 rounded-full bg-slate-200/80 text-slate-700 border border-slate-300 px-2.5 py-0.5 text-xs font-semibold">
                              <Lock className="h-3 w-3 shrink-0" />
                              Attendance Locked (Saved)
                            </span>
                          )}
                          <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-100 text-emerald-800 px-3 py-1 text-xs font-semibold">
                            Present: {counts.Present}
                          </span>
                          <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-100 text-amber-800 px-3 py-1 text-xs font-semibold">
                            Late: {counts.Late}
                          </span>
                          <span className="inline-flex items-center gap-1.5 rounded-full bg-rose-100 text-rose-800 px-3 py-1 text-xs font-semibold">
                            Absent: {counts.Absent}
                          </span>
                          <span className="text-xs text-slate-500 ml-1">
                            ({eligibleSheetStudents.length} eligible)
                          </span>
                        </div>

                        <div className="flex flex-wrap items-center gap-2">
                          {isEditingAllowed && (
                            <span className="hidden xl:inline-flex items-center gap-1.5 text-xs text-slate-500 mr-2">
                              <Keyboard className="h-4 w-4" />
                              Focus row: <kbd className="px-1.5 py-0.5 rounded bg-slate-200">P</kbd>{' '}
                              <kbd className="px-1.5 py-0.5 rounded bg-slate-200">A</kbd>{' '}
                              <kbd className="px-1.5 py-0.5 rounded bg-slate-200">L</kbd> • Save:{' '}
                              <kbd className="px-1.5 py-0.5 rounded bg-slate-200">Ctrl+S</kbd>
                            </span>
                          )}

                          {canEditSheet && isRegisterLocked && (
                            <button
                              type="button"
                              onClick={() => setUnlockConfirmOpen(true)}
                              className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-amber-300 bg-amber-50 px-4 min-h-[44px] text-xs sm:text-sm font-semibold text-amber-900 hover:bg-amber-100"
                            >
                              <Unlock className="h-4 w-4" />
                              Unlock to Edit
                            </button>
                          )}

                          {isEditingAllowed && (
                            <>
                              {hasUnlockedManually && allEligibleSaved && (
                                <button
                                  type="button"
                                  onClick={handleCancelUnlock}
                                  disabled={saving}
                                  className="rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-xs sm:text-sm font-medium text-slate-700 hover:bg-slate-100"
                                >
                                  Cancel
                                </button>
                              )}
                              <button
                                type="button"
                                onClick={markAllPresent}
                                className="rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-xs sm:text-sm font-medium text-slate-700 hover:bg-slate-100"
                              >
                                Mark All Present
                              </button>
                              <button
                                type="button"
                                onClick={() => void handleBulkSave()}
                                disabled={saving}
                                className="rounded-xl bg-brand-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
                              >
                                {saving
                                  ? 'Saving...'
                                  : hasUnlockedManually && allEligibleSaved
                                    ? 'Save Changes'
                                    : 'Save Attendance'}
                              </button>
                            </>
                          )}
                        </div>
                      </div>

                      {/* Student Rows */}
                      <div className="divide-y divide-slate-100">
                        {filteredSheetStudents.map((student, idx) => {
                          const currentStatus = draftStatuses[student.student_id] ?? student.status;
                          return (
                            <div
                              key={student.student_id}
                              ref={(el) => {
                                rowRefs.current[idx] = el;
                              }}
                              tabIndex={0}
                              onKeyDown={(e) => handleRowKeyDown(e, student, idx)}
                              className="p-3.5 sm:px-5 sm:py-3.5 flex flex-col md:flex-row md:items-center md:justify-between gap-3 focus:outline-none focus:bg-brand-50/40"
                            >
                              <div className="min-w-0 flex-1">
                                <div className="flex items-center gap-2 flex-wrap">
                                  <p className="font-semibold text-slate-900">
                                    {student.full_name}
                                  </p>
                                  <span className="text-xs font-mono text-slate-500">
                                    {student.student_code}
                                  </span>
                                  {student.is_saved && (
                                    <span className="inline-flex items-center gap-1 text-[11px] font-medium text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-full px-2 py-0.5">
                                      <CheckCircle2 className="h-3 w-3" />
                                      Saved
                                    </span>
                                  )}
                                </div>
                                <p className="text-xs text-slate-500 mt-0.5">
                                  Parent: {student.parent_name} (
                                  {formatWhatsAppDisplay(student.parent_whatsapp)})
                                </p>
                              </div>

                              <div className="flex flex-col sm:flex-row sm:items-center gap-2">
                                <div
                                  role="group"
                                  aria-label={`Attendance status for ${student.full_name}`}
                                  className="grid grid-cols-3 gap-1.5"
                                >
                                  {(
                                    [
                                      {
                                        value: 'Present',
                                        icon: Check,
                                        activeClass: 'bg-emerald-600 text-white border-emerald-600',
                                      },
                                      {
                                        value: 'Absent',
                                        icon: X,
                                        activeClass: 'bg-rose-600 text-white border-rose-600',
                                      },
                                      {
                                        value: 'Late',
                                        icon: Clock,
                                        activeClass: 'bg-amber-500 text-white border-amber-500',
                                      },
                                    ] as const
                                  ).map(({ value, icon: Icon, activeClass }) => {
                                    const isSelected = currentStatus === value;
                                    return (
                                      <button
                                        key={value}
                                        type="button"
                                        disabled={!isEditingAllowed}
                                        onClick={() => setStudentStatus(student.student_id, value)}
                                        aria-pressed={isSelected}
                                        className={`inline-flex items-center justify-center gap-1 rounded-xl border px-3 min-h-[44px] text-xs sm:text-sm font-semibold transition-colors disabled:cursor-not-allowed ${
                                          isSelected
                                            ? `${activeClass} ${!isEditingAllowed ? 'shadow-sm' : ''}`
                                            : isEditingAllowed
                                              ? 'border-slate-300 bg-white text-slate-700 hover:bg-slate-50'
                                              : 'border-slate-200 bg-slate-50 text-slate-400 opacity-45'
                                        }`}
                                      >
                                        <Icon className="h-4 w-4 shrink-0" />
                                        <span>{value}</span>
                                      </button>
                                    );
                                  })}
                                </div>

                                {canMutate &&
                                  student.is_saved &&
                                  student.status === 'Absent' &&
                                  student.attendance_id && (
                                    <button
                                      type="button"
                                      disabled={alertLoadingId === student.attendance_id}
                                      onClick={() => void handleAbsentAlert(student.attendance_id!)}
                                      className={`inline-flex items-center justify-center gap-1.5 rounded-xl px-3.5 min-h-[44px] text-xs sm:text-sm font-semibold transition-colors ${
                                        student.alert_sent
                                          ? 'border border-emerald-300 bg-emerald-50 text-emerald-800 hover:bg-emerald-100'
                                          : 'bg-emerald-600 text-white hover:bg-emerald-700'
                                      }`}
                                    >
                                      <MessageCircle className="h-4 w-4" />
                                      {student.alert_sent ? 'Alert Sent (Resend)' : 'WhatsApp Alert'}
                                    </button>
                                  )}
                              </div>
                            </div>
                          );
                        })}
                      </div>

                      {isEditingAllowed && (
                        <div className="p-4 border-t border-slate-200 bg-slate-50/70 flex flex-col-reverse sm:flex-row sm:justify-end gap-2">
                          {hasUnlockedManually && allEligibleSaved && (
                            <button
                              type="button"
                              onClick={handleCancelUnlock}
                              disabled={saving}
                              className="w-full sm:w-auto rounded-xl border border-slate-300 bg-white px-5 min-h-[44px] text-sm font-medium text-slate-700 hover:bg-slate-100"
                            >
                              Cancel
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => void handleBulkSave()}
                            disabled={saving}
                            className="w-full sm:w-auto rounded-xl bg-brand-600 px-6 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
                          >
                            {saving
                              ? 'Saving...'
                              : hasUnlockedManually && allEligibleSaved
                                ? 'Save Changes'
                                : 'Save Batch Attendance'}
                          </button>
                        </div>
                      )}
                    </div>
                  )}
                </>
              )}
            </>
          )}
        </div>
      )}

      {!batchesLoading && !batchesError && activeTab === 'logs' && (
        <div className="space-y-4">
          {/* Logs Filter Bar */}
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
            <div>
              <label htmlFor="log-from" className="block text-xs font-medium text-slate-600 mb-1">
                From Date
              </label>
              <input
                id="log-from"
                type="date"
                value={logDateFrom}
                onChange={(e) => {
                  setLogDateFrom(e.target.value);
                  setLogPage(1);
                }}
                className="w-full rounded-xl border border-slate-300 px-3 min-h-[44px] text-sm"
              />
            </div>

            <div>
              <label htmlFor="log-to" className="block text-xs font-medium text-slate-600 mb-1">
                To Date
              </label>
              <input
                id="log-to"
                type="date"
                value={logDateTo}
                onChange={(e) => {
                  setLogDateTo(e.target.value);
                  setLogPage(1);
                }}
                className="w-full rounded-xl border border-slate-300 px-3 min-h-[44px] text-sm"
              />
            </div>

            <div>
              <label htmlFor="log-batch" className="block text-xs font-medium text-slate-600 mb-1">
                Batch
              </label>
              <select
                id="log-batch"
                value={logBatchId}
                onChange={(e) => {
                  setLogBatchId(e.target.value);
                  setLogPage(1);
                }}
                className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm"
              >
                <option value="">All Batches</option>
                {batches.map((b) => (
                  <option key={b.id} value={b.id}>
                    {formatClassLabel(b.batch_name, b.batch_academic_year ?? b.academic_year)}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label htmlFor="log-status" className="block text-xs font-medium text-slate-600 mb-1">
                Status
              </label>
              <select
                id="log-status"
                value={logStatus}
                onChange={(e) => {
                  setLogStatus(e.target.value as '' | AttendanceStatus);
                  setLogPage(1);
                }}
                className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm"
              >
                <option value="">All Statuses</option>
                <option value="Present">Present</option>
                <option value="Absent">Absent</option>
                <option value="Late">Late</option>
              </select>
            </div>

            <div>
              <label htmlFor="log-alert" className="block text-xs font-medium text-slate-600 mb-1">
                WhatsApp Alert
              </label>
              <select
                id="log-alert"
                value={logAlertSent}
                onChange={(e) => {
                  setLogAlertSent(e.target.value as '' | 'true' | 'false');
                  setLogPage(1);
                }}
                className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm"
              >
                <option value="">All</option>
                <option value="true">Alert Sent</option>
                <option value="false">Not Sent</option>
              </select>
            </div>
          </div>

          {logsLoading && <LoadingSkeleton rows={6} cards={0} />}
          {!logsLoading && logsError != null && (
            <ErrorBanner error={logsError} title="Unable to load attendance logs" onRetry={loadLogs} />
          )}

          {!logsLoading && !logsError && (
            <>
              {logs.length === 0 ? (
                <EmptyState
                  icon={CalendarCheck2}
                  title="No attendance logs match your filters"
                  description="Try clearing date filters or select Mark Attendance to record a batch session."
                  actionLabel="Reset Filters"
                  onAction={() => {
                    setLogDateFrom('');
                    setLogDateTo('');
                    setLogBatchId('');
                    setLogStatus('');
                    setLogAlertSent('');
                    setLogPage(1);
                  }}
                />
              ) : (
                <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
                  {/* Desktop Table */}
                  <div className="hidden lg:block overflow-x-auto">
                    <table className="w-full text-left text-sm">
                      <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                        <tr>
                          <th className="py-2.5 pr-3">Attendance ID</th>
                          <th className="py-2.5 px-3">Date</th>
                          <th className="py-2.5 px-3">Student</th>
                          <th className="py-2.5 px-3">Batch</th>
                          <th className="py-2.5 px-3">Status</th>
                          <th className="py-2.5 px-3">Marked By</th>
                          <th className="py-2.5 px-3">Alert</th>
                          {canMutate && <th className="py-2.5 pl-3 text-right">Action</th>}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {logs.map((row) => (
                          <tr key={row.id} className="hover:bg-slate-50/70">
                            <td className="py-3 pr-3 font-mono text-xs text-slate-600">
                              {row.attendance_code}
                            </td>
                            <td className="py-3 px-3 whitespace-nowrap">
                              {formatDisplayDate(row.attendance_date)}
                            </td>
                            <td className="py-3 px-3">
                              <p className="font-medium text-slate-900">{row.student_name}</p>
                              <p className="text-xs font-mono text-slate-500">{row.student_code}</p>
                            </td>
                            <td className="py-3 px-3 text-slate-700">
                              {formatClassLabel(row.batch_name, row.batch_academic_year)}
                            </td>
                            <td className="py-3 px-3">
                              <StatusBadge value={row.status} />
                            </td>
                            <td className="py-3 px-3 text-xs text-slate-600">
                              {row.marked_by_name}
                            </td>
                            <td className="py-3 px-3">
                              {row.status === 'Absent' ? (
                                <div>
                                  <StatusBadge
                                    value={row.alert_sent ? 'Paid' : 'Pending'}
                                    label={row.alert_sent ? 'Sent' : 'Not Sent'}
                                  />
                                  {row.alert_sent_at && (
                                    <p className="text-[11px] text-slate-400 mt-0.5">
                                      {formatDateTimeIST(row.alert_sent_at)}
                                    </p>
                                  )}
                                </div>
                              ) : (
                                <span className="text-xs text-slate-400">—</span>
                              )}
                            </td>
                            {canMutate && (
                              <td className="py-3 pl-3 text-right">
                                {row.status === 'Absent' && (
                                  <button
                                    type="button"
                                    disabled={alertLoadingId === row.id}
                                    onClick={() => void handleAbsentAlert(row.id)}
                                    className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 min-h-[38px] text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-60"
                                  >
                                    <MessageCircle className="h-3.5 w-3.5" />
                                    {row.alert_sent ? 'Resend' : 'WhatsApp'}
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
                    {logs.map((row) => (
                      <div
                        key={row.id}
                        className="rounded-xl border border-slate-200 p-3.5 space-y-2.5"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <p className="font-semibold text-slate-900 truncate">
                              {row.student_name}
                            </p>
                            <p className="text-xs text-slate-500">
                              {row.student_code} • {formatClassLabel(row.batch_name, row.batch_academic_year)}
                            </p>
                          </div>
                          <StatusBadge value={row.status} />
                        </div>

                        <div className="grid grid-cols-2 gap-1.5 text-xs text-slate-600 bg-slate-50 rounded-lg p-2.5">
                          <div>
                            <span className="text-slate-400">Date: </span>
                            <span className="font-medium text-slate-800">
                              {formatDisplayDate(row.attendance_date)}
                            </span>
                          </div>
                          <div>
                            <span className="text-slate-400">ID: </span>
                            <span className="font-mono">{row.attendance_code}</span>
                          </div>
                          <div>
                            <span className="text-slate-400">By: </span>
                            <span>{row.marked_by_name}</span>
                          </div>
                          <div>
                            <span className="text-slate-400">Alert: </span>
                            <span>
                              {row.status === 'Absent'
                                ? row.alert_sent
                                  ? 'Sent'
                                  : 'Not Sent'
                                : 'N/A'}
                            </span>
                          </div>
                        </div>

                        {canMutate && row.status === 'Absent' && (
                          <button
                            type="button"
                            disabled={alertLoadingId === row.id}
                            onClick={() => void handleAbsentAlert(row.id)}
                            className="w-full inline-flex items-center justify-center gap-2 rounded-xl bg-emerald-600 px-3 min-h-[44px] text-sm font-semibold text-white hover:bg-emerald-700"
                          >
                            <MessageCircle className="h-4 w-4" />
                            {row.alert_sent ? 'Resend Absent Alert' : 'Send WhatsApp Absent Alert'}
                          </button>
                        )}
                      </div>
                    ))}
                  </div>

                  <PaginationBar
                    page={logPage}
                    pageSize={20}
                    total={logsTotal}
                    onPageChange={setLogPage}
                  />
                </div>
              )}
            </>
          )}
        </div>
      )}
      <Modal
        isOpen={unlockConfirmOpen}
        onClose={() => setUnlockConfirmOpen(false)}
        title="Unlock Saved Attendance"
        subtitle={
          sheet
            ? `${formatClassLabel(sheet.batch_name, sheet.batch_academic_year)} • ${formatDisplayDate(sheet.attendance_date)}`
            : undefined
        }
      >
        <div className="space-y-4">
          <p className="text-sm text-slate-700">
            Attendance for this date is already saved. Unlock to modify records?
          </p>
          <div className="flex flex-col-reverse sm:flex-row sm:justify-end gap-2">
            <button
              type="button"
              onClick={() => setUnlockConfirmOpen(false)}
              className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Keep Locked
            </button>
            <button
              type="button"
              onClick={handleConfirmUnlock}
              className="rounded-xl bg-amber-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-amber-700"
            >
              Unlock Register
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
