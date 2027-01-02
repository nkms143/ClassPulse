import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Award,
  Lock,
  MessageCircle,
  Plus,
  RefreshCw,
  Save,
  Send,
  Unlock,
  Users,
  X,
} from 'lucide-react';
import { ApiError } from '../api/client';
import {
  batchesApi,
  examsApi,
  messagesApi,
  notificationsApi,
} from '../api/endpoints';
import { Modal } from '../components/Modal';
import { RowActionsMenu } from '../components/RowActionsMenu';
import { useToast } from '../components/Toast';
import { EmptyState, ErrorBanner, LoadingSkeleton } from '../components/ViewStates';
import { WhatsAppStatusBadge } from '../components/WhatsAppStatusBadge';
import { useAuth } from '../context/AuthContext';
import { useWhatsAppAutomation } from '../hooks/useWhatsAppAutomation';
import type {
  AttendanceStatus,
  BatchItem,
  ExamItem,
  ExamScoreItem,
  NotificationLogListItem,
  WhatsAppExamSummaryResponse,
  WhatsAppMarksBatchSendResponse,
} from '../types/api';
import { formatClassLabel } from '../utils/academicYear';
import {
  buildWhatsAppDirectUrl,
  formatDisplayDate,
  formatSentTime,
} from '../utils/dateFormat';
import { getApiErrorMessage } from '../utils/errors';
import { formatDateTimeIST, todayIST, YMD_REGEX } from '../utils/format';
import { getTerms } from '../utils/terminology';
import { fetchAllStudentsOptInMap } from '../utils/whatsappOptInLookup';
import { makeNotificationIdempotencyKey } from '../utils/whatsappStatus';

type ResultTemplateKey = 'standard' | 'appreciation' | 'improvement';

const RESULT_TEMPLATES: Record<ResultTemplateKey, { label: string }> = {
  standard: { label: 'Standard' },
  appreciation: { label: 'Appreciation' },
  improvement: { label: 'Needs Improvement' },
};

interface EditableScoreRow extends ExamScoreItem {
  marksInput: string;
  remarksInput: string;
}

function buildExamResultMessage(
  templateKey: ResultTemplateKey,
  exam: { exam_name: string; exam_date: string; max_marks: number },
  row: {
    student_name: string;
    marks_obtained: number | null;
    is_absent: boolean;
    remarks: string | null;
  },
): string {
  const dateLabel = formatDisplayDate(exam.exam_date);
  const remarksSuffix = row.remarks?.trim() ? ` Remarks: ${row.remarks.trim()}.` : '';
  if (row.is_absent) {
    return `Dear Parent, ${row.student_name} was marked Absent for ${exam.exam_name} held on ${dateLabel} (Max Marks: ${exam.max_marks}).${remarksSuffix}`;
  }
  const marks = Number(row.marks_obtained ?? 0);
  const pct = exam.max_marks > 0 ? ((marks / exam.max_marks) * 100).toFixed(1) : '0.0';

  if (templateKey === 'appreciation') {
    return `Great job! ${row.student_name} scored ${marks}/${exam.max_marks} (${pct}%) in ${exam.exam_name} (${dateLabel}). Keep up the wonderful effort!${remarksSuffix}`;
  }
  if (templateKey === 'improvement') {
    return `Dear Parent, ${row.student_name} scored ${marks}/${exam.max_marks} (${pct}%) in ${exam.exam_name} (${dateLabel}). Let us work together for steady improvement in upcoming tests.${remarksSuffix}`;
  }
  return `Dear Parent, test result for ${row.student_name} in ${exam.exam_name} (${dateLabel}): Scored ${marks}/${exam.max_marks} (${pct}%).${remarksSuffix}`;
}

function attendanceBadgeClass(status: AttendanceStatus | null | undefined): string {
  if (status === 'Present') return 'bg-emerald-50 text-emerald-700 border-emerald-200';
  if (status === 'Late') return 'bg-amber-50 text-amber-700 border-amber-200';
  if (status === 'Absent') return 'bg-rose-50 text-rose-700 border-rose-200';
  return 'bg-slate-50 text-slate-600 border-slate-200';
}

export function TestsAndMarksPage() {
  const { user, hasRole } = useAuth();
  const { active: waAutomationActive } = useWhatsAppAutomation();
  const { showToast } = useToast();
  const terms = getTerms(user?.institute_type);

  const canMutate = hasRole('admin', 'operator');
  const canAutoMarks = waAutomationActive && hasRole('admin');

  const [batches, setBatches] = useState<BatchItem[]>([]);
  const [examBatchFilter, setExamBatchFilter] = useState('');
  const [exams, setExams] = useState<ExamItem[]>([]);
  const [examsLoading, setExamsLoading] = useState(true);
  const [examsError, setExamsError] = useState<unknown>(null);
  const [selectedExamId, setSelectedExamId] = useState('');
  const [examMeta, setExamMeta] = useState<{
    id: string;
    batch_id: string;
    batch_name: string;
    batch_academic_year?: string | null;
    exam_name: string;
    exam_date: string;
    max_marks: number;
  } | null>(null);
  const [scoreRows, setScoreRows] = useState<EditableScoreRow[]>([]);
  const [savedScoreRows, setSavedScoreRows] = useState<EditableScoreRow[]>([]);
  const [isUnlocked, setIsUnlocked] = useState(false);
  const [unlockModalOpen, setUnlockModalOpen] = useState(false);
  const [scoresLoading, setScoresLoading] = useState(false);
  const [scoresError, setScoresError] = useState<unknown>(null);
  const [savingScores, setSavingScores] = useState(false);
  const [resultTemplate, setResultTemplate] = useState<ResultTemplateKey>('standard');
  const [sendingAlertStudentId, setSendingAlertStudentId] = useState<string | null>(null);

  // Create Exam Modal
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [newExamBatchId, setNewExamBatchId] = useState('');
  const [newExamName, setNewExamName] = useState('');
  const [newExamDate, setNewExamDate] = useState(todayIST());
  const [newExamMaxMarks, setNewExamMaxMarks] = useState('100');
  const [creatingExam, setCreatingExam] = useState(false);
  const [createExamError, setCreateExamError] = useState<string | null>(null);

  // Admin-only automated marks_secured WhatsApp state (strictly gated on canAutoMarks)
  const [studentOptInMap, setStudentOptInMap] = useState<Map<string, boolean>>(() => new Map());
  const [optInCapHit, setOptInCapHit] = useState(false);
  const [examSummary, setExamSummary] = useState<WhatsAppExamSummaryResponse | null>(null);
  const [notifByStudentId, setNotifByStudentId] = useState<Record<string, NotificationLogListItem>>({});
  const [autoMetaRefreshing, setAutoMetaRefreshing] = useState(false);
  const [autoDisabledNotice, setAutoDisabledNotice] = useState(false);
  const [demotedManualStudentIds, setDemotedManualStudentIds] = useState<Record<string, boolean>>({});
  const [autoSendingStudentIds, setAutoSendingStudentIds] = useState<Record<string, boolean>>({});
  const autoIdemKeysRef = useRef<Record<string, string>>({});
  const [manualConfirmTarget, setManualConfirmTarget] = useState<EditableScoreRow | null>(null);
  const [includeAttendanceAbsent, setIncludeAttendanceAbsent] = useState(false);
  const [batchSending, setBatchSending] = useState(false);
  const [batchResult, setBatchResult] = useState<WhatsAppMarksBatchSendResponse | null>(null);
  const [batchError, setBatchError] = useState<string | null>(null);
  const batchIdemKeyRef = useRef<string | null>(null);

  useEffect(() => {
    batchesApi
      .list({ is_active: true })
      .then((res) => {
        setBatches(res.items);
        if (res.items.length > 0) {
          setNewExamBatchId((prev) => prev || res.items[0].id);
        }
      })
      .catch(() => {});
  }, []);

  // Paginated API-011 opt-in lookup ONCE per page load (ONLY when canAutoMarks)
  useEffect(() => {
    if (!canAutoMarks) {
      setStudentOptInMap(new Map());
      setOptInCapHit(false);
      return;
    }
    let cancelled = false;
    void fetchAllStudentsOptInMap()
      .then(({ optInMap, capHit }) => {
        if (cancelled) return;
        setStudentOptInMap(optInMap);
        setOptInCapHit(capHit);
      })
      .catch(() => {
        // Non-blocking: missing students default to not opted in (manual fallback)
      });
    return () => {
      cancelled = true;
    };
  }, [canAutoMarks]);

  const loadExams = useCallback(async () => {
    setExamsLoading(true);
    setExamsError(null);
    try {
      const res = await examsApi.list({
        batch_id: examBatchFilter || undefined,
        page: 1,
        page_size: 50,
      });
      setExams(res.items);
      if (res.items.length > 0 && !res.items.some((e) => e.id === selectedExamId)) {
        setSelectedExamId(res.items[0].id);
      } else if (res.items.length === 0) {
        setSelectedExamId('');
        setExamMeta(null);
        setScoreRows([]);
        setSavedScoreRows([]);
        setIsUnlocked(false);
        setExamSummary(null);
        setNotifByStudentId({});
      }
    } catch (err) {
      setExamsError(err);
    } finally {
      setExamsLoading(false);
    }
  }, [examBatchFilter, selectedExamId]);

  useEffect(() => {
    void loadExams();
  }, [loadExams]);

  const loadAutoMarksMeta = useCallback(
    async (examId: string) => {
      if (!canAutoMarks || !examId) {
        setExamSummary(null);
        setNotifByStudentId({});
        return;
      }
      setAutoMetaRefreshing(true);
      try {
        const [summaryRes, logsRes] = await Promise.all([
          notificationsApi.getExamSummary(examId).catch(() => null),
          notificationsApi
            .listLogs({
              template_type: 'marks_secured',
              exam_id: examId,
              page: 1,
              page_size: 100,
            })
            .catch(() => null),
        ]);
        if (summaryRes) {
          setExamSummary(summaryRes);
        }
        if (logsRes) {
          const map: Record<string, NotificationLogListItem> = {};
          for (const item of logsRes.items) {
            const existing = map[item.student_id];
            if (!existing || item.created_at > existing.created_at) {
              map[item.student_id] = item;
            }
          }
          setNotifByStudentId(map);
        }
      } finally {
        setAutoMetaRefreshing(false);
      }
    },
    [canAutoMarks],
  );

  const loadExamScores = useCallback(async (examId: string) => {
    if (!examId) return;
    setScoresLoading(true);
    setScoresError(null);
    setIsUnlocked(false);
    setBatchResult(null);
    setBatchError(null);
    setIncludeAttendanceAbsent(false);
    try {
      const res = await examsApi.getScores(examId);
      setExamMeta(res.exam);
      const mapped: EditableScoreRow[] = res.items.map((item) => {
        if (item.id === null) {
          const isAbsentFromAttendance = item.attendance_status === 'Absent';
          return {
            ...item,
            is_absent: isAbsentFromAttendance,
            marksInput: isAbsentFromAttendance ? '0' : '',
            remarksInput: item.remarks ?? '',
          };
        }
        return {
          ...item,
          marksInput: item.marks_obtained !== null ? String(item.marks_obtained) : '',
          remarksInput: item.remarks ?? '',
        };
      });
      setScoreRows(mapped);
      setSavedScoreRows(mapped);
    } catch (err) {
      setScoresError(err);
    } finally {
      setScoresLoading(false);
    }
  }, []);

  useEffect(() => {
    if (selectedExamId) {
      void loadExamScores(selectedExamId);
      if (canAutoMarks) {
        void loadAutoMarksMeta(selectedExamId);
      }
    }
  }, [selectedExamId, loadExamScores, canAutoMarks, loadAutoMarksMeta]);

  const hasSavedScores = useMemo(
    () => scoreRows.some((row) => row.id !== null),
    [scoreRows],
  );
  const isMarksLocked = hasSavedScores && !isUnlocked;

  const handleCreateExam = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanName = newExamName.trim();
    const parsedMax = Number(newExamMaxMarks);

    if (!newExamBatchId) {
      setCreateExamError(`Please select a ${terms.batch.toLowerCase()}.`);
      return;
    }
    if (cleanName.length < 2 || cleanName.length > 150) {
      setCreateExamError('Exam name must be 2 to 150 characters.');
      return;
    }
    if (!YMD_REGEX.test(newExamDate)) {
      setCreateExamError('Exam date must be a valid YYYY-MM-DD date.');
      return;
    }
    if (!Number.isFinite(parsedMax) || parsedMax <= 0 || parsedMax > 10000) {
      setCreateExamError('Max marks must be greater than 0 and at most 10,000.');
      return;
    }

    setCreatingExam(true);
    setCreateExamError(null);
    try {
      const created = await examsApi.create({
        batch_id: newExamBatchId,
        exam_name: cleanName,
        exam_date: newExamDate,
        max_marks: Number(parsedMax.toFixed(2)),
      });
      showToast(`Exam "${created.exam_name}" created.`, 'success');
      setCreateModalOpen(false);
      setNewExamName('');
      setSelectedExamId(created.id);
      await loadExams();
    } catch (err) {
      setCreateExamError(err instanceof ApiError ? err.message : 'Failed to create exam.');
    } finally {
      setCreatingExam(false);
    }
  };

  const updateScoreRow = (studentId: string, patch: Partial<EditableScoreRow>) => {
    setScoreRows((prev) =>
      prev.map((row) => (row.student_id === studentId ? { ...row, ...patch } : row)),
    );
  };

  const handleCancelUnlock = () => {
    setScoreRows(savedScoreRows);
    setIsUnlocked(false);
  };

  const handleSaveAllMarks = async () => {
    if (!examMeta || scoreRows.length === 0 || isMarksLocked) return;

    const payloadScores: Array<{
      student_id: string;
      marks_obtained: number;
      is_absent: boolean;
      remarks?: string;
    }> = [];

    for (const row of scoreRows) {
      if (row.is_absent) {
        payloadScores.push({
          student_id: row.student_id,
          marks_obtained: 0,
          is_absent: true,
          remarks: row.remarksInput.trim() || undefined,
        });
        continue;
      }

      if (row.marksInput.trim() === '') {
        showToast(`Please enter marks or mark Absent for ${row.student_name}.`, 'error');
        return;
      }
      const val = Number(row.marksInput);
      if (!Number.isFinite(val) || val < 0 || val > examMeta.max_marks) {
        showToast(
          `Marks for ${row.student_name} must be between 0 and ${examMeta.max_marks}.`,
          'error',
        );
        return;
      }
      payloadScores.push({
        student_id: row.student_id,
        marks_obtained: Number(val.toFixed(2)),
        is_absent: false,
        remarks: row.remarksInput.trim() || undefined,
      });
    }

    setSavingScores(true);
    try {
      const res = await examsApi.bulkSaveScores(examMeta.id, { scores: payloadScores });
      showToast(`Saved marks for ${res.updated_count} students.`, 'success');
      setIsUnlocked(false);
      await loadExamScores(examMeta.id);
      await loadExams();
      if (canAutoMarks) {
        await loadAutoMarksMeta(examMeta.id);
      }
    } catch (err) {
      showToast(err instanceof ApiError ? err.message : 'Failed to save marks.', 'error');
    } finally {
      setSavingScores(false);
    }
  };

  const handleSendExamWhatsApp = async (row: EditableScoreRow) => {
    if (!examMeta || !row.id) {
      showToast('Please save marks before sending WhatsApp results.', 'error');
      return;
    }
    setSendingAlertStudentId(row.student_id);
    try {
      const alertRes = await examsApi.sendScoreAlert(examMeta.id, row.student_id);
      void messagesApi
        .logSent({
          student_id: row.student_id,
          message_type: 'exam_result',
          context_key: examMeta.id,
        })
        .catch(() => {});

      const customText = buildExamResultMessage(resultTemplate, examMeta, {
        student_name: row.student_name,
        marks_obtained: row.marks_obtained,
        is_absent: row.is_absent,
        remarks: row.remarksInput.trim() || row.remarks,
      });
      const waUrl = buildWhatsAppDirectUrl(row.parent_whatsapp, customText);

      const patchRow = (items: EditableScoreRow[]) =>
        items.map((item) =>
          item.student_id === row.student_id
            ? { ...item, alert_sent: true, alert_sent_at: alertRes.alert_sent_at }
            : item,
        );
      setScoreRows(patchRow);
      setSavedScoreRows(patchRow);

      window.open(waUrl, '_blank', 'noopener,noreferrer');
      showToast(`Opened WhatsApp result for ${row.student_name}.`, 'success');
    } catch (err) {
      showToast(
        err instanceof ApiError ? err.message : 'Failed to send exam result alert.',
        'error',
      );
    } finally {
      setSendingAlertStudentId(null);
    }
  };

  const handleAutoMarksSend = async (
    row: EditableScoreRow,
    options?: { confirmResendManual?: boolean; isRetry?: boolean },
  ) => {
    if (!canAutoMarks || !examMeta) return;
    if (autoSendingStudentIds[row.student_id]) return;

    const keySlot = `${examMeta.id}:${row.student_id}`;
    const idemKey =
      options?.isRetry || !autoIdemKeysRef.current[keySlot]
        ? makeNotificationIdempotencyKey('mrk')
        : autoIdemKeysRef.current[keySlot];
    autoIdemKeysRef.current[keySlot] = idemKey;

    setAutoSendingStudentIds((prev) => ({ ...prev, [row.student_id]: true }));
    try {
      const res = await notificationsApi.sendMarks({
        exam_id: examMeta.id,
        student_id: row.student_id,
        idempotency_key: idemKey,
        include_attendance_absent: includeAttendanceAbsent,
        ...(options?.confirmResendManual ? { confirm_resend_manual: true } : {}),
      });
      delete autoIdemKeysRef.current[keySlot];
      if (res.status === 'sent') {
        showToast(
          `Automated WhatsApp result sent to ${row.student_name} (awaiting delivery).`,
          'success',
        );
      } else {
        showToast(`Automated WhatsApp result failed for ${row.student_name}.`, 'error');
      }
      await loadAutoMarksMeta(examMeta.id);
    } catch (err) {
      if (
        err instanceof ApiError &&
        err.status === 409 &&
        err.errorCode === 'MANUAL_ALERT_ALREADY_SENT'
      ) {
        setManualConfirmTarget(row);
        return;
      }
      if (
        err instanceof ApiError &&
        err.status === 403 &&
        err.errorCode === 'WHATSAPP_AUTOMATION_DISABLED'
      ) {
        setAutoDisabledNotice(true);
        setDemotedManualStudentIds((prev) => ({ ...prev, [row.student_id]: true }));
        showToast(getApiErrorMessage(err, { path: '/api/v1/notifications/whatsapp/marks' }), 'error');
        return;
      }
      if (
        err instanceof ApiError &&
        err.status === 422 &&
        err.errorCode === 'WHATSAPP_OPT_IN_REQUIRED'
      ) {
        setDemotedManualStudentIds((prev) => ({ ...prev, [row.student_id]: true }));
        setStudentOptInMap((prev) => {
          const next = new Map(prev);
          next.set(row.student_id, false);
          return next;
        });
        showToast(getApiErrorMessage(err, { path: '/api/v1/notifications/whatsapp/marks' }), 'error');
        return;
      }
      if (err instanceof ApiError && (err.status === 408 || err.status === 0)) {
        showToast('Request took too long — refresh delivery status before retrying.', 'error');
        return;
      }
      delete autoIdemKeysRef.current[keySlot];
      showToast(
        getApiErrorMessage(err, {
          path: '/api/v1/notifications/whatsapp/marks',
          fallback: 'Failed to send automated exam result.',
        }),
        'error',
      );
    } finally {
      setAutoSendingStudentIds((prev) => {
        const next = { ...prev };
        delete next[row.student_id];
        return next;
      });
    }
  };

  const handleBatchMarksSend = async (options?: {
    confirmResendManual?: boolean;
    retryFailedOnly?: boolean;
  }) => {
    if (!canAutoMarks || !examMeta || batchSending) return;

    const idemKey =
      options?.confirmResendManual || options?.retryFailedOnly || !batchIdemKeyRef.current
        ? makeNotificationIdempotencyKey('mrkb')
        : batchIdemKeyRef.current;
    batchIdemKeyRef.current = idemKey;

    setBatchSending(true);
    setBatchError(null);
    try {
      const res = await notificationsApi.sendMarksBatch({
        exam_id: examMeta.id,
        idempotency_key: idemKey,
        include_attendance_absent: includeAttendanceAbsent,
        ...(options?.confirmResendManual ? { confirm_resend_manual: true } : {}),
        ...(options?.retryFailedOnly ? { retry_failed_only: true } : {}),
      });
      batchIdemKeyRef.current = null;
      setBatchResult(res);
      showToast(
        `Batch complete: ${res.sent_count} sent, ${res.skipped_count} skipped, ${res.failed_count} failed.`,
        res.circuit_breaker_tripped ? 'error' : 'success',
      );
      await loadAutoMarksMeta(examMeta.id);
    } catch (err) {
      if (
        err instanceof ApiError &&
        err.status === 403 &&
        err.errorCode === 'WHATSAPP_AUTOMATION_DISABLED'
      ) {
        setAutoDisabledNotice(true);
      }
      if (err instanceof ApiError && (err.status === 408 || err.status === 0)) {
        setBatchError('Request took too long — refresh delivery status before retrying.');
      } else {
        batchIdemKeyRef.current = null;
        setBatchError(
          getApiErrorMessage(err, {
            path: '/api/v1/notifications/whatsapp/marks/batch',
            fallback: 'Batch exam result send failed.',
          }),
        );
      }
    } finally {
      setBatchSending(false);
    }
  };

  const isExamCompleted = examSummary ? examSummary.is_completed : true;
  const renderRowWhatsAppActions = (row: EditableScoreRow, isMobile: boolean) => {
    const isOptedIn = studentOptInMap.get(row.student_id) === true;
    const notif = notifByStudentId[row.student_id];
    const isSendingAuto = Boolean(autoSendingStudentIds[row.student_id]);
    const isDemoted = Boolean(demotedManualStudentIds[row.student_id]) || autoDisabledNotice;
    const showAutoPrimary = canAutoMarks && isOptedIn && !isDemoted;
    const sentTimeLabel = formatSentTime(row.alert_sent_at);

    if (showAutoPrimary) {
      const autoDisabled = isSendingAuto || !isExamCompleted || !row.id;
      return (
        <div className={isMobile ? 'space-y-1.5' : 'inline-flex flex-col items-end gap-1'}>
          <div className={isMobile ? 'flex items-center gap-2' : 'inline-flex items-center gap-1.5'}>
            <div className={isMobile ? 'flex-1 min-w-0' : undefined}>
              {notif ? (
                <WhatsAppStatusBadge
                  compact={!isMobile}
                  status={notif.status}
                  errorCode={notif.error_code}
                  retrying={isSendingAuto}
                  onRetry={
                    isExamCompleted
                      ? () => void handleAutoMarksSend(row, { isRetry: true })
                      : undefined
                  }
                />
              ) : (
                <button
                  type="button"
                  disabled={autoDisabled}
                  title={
                    !isExamCompleted
                      ? 'Complete pending scores before sending automated WhatsApp results.'
                      : !row.id
                        ? 'Save marks first.'
                        : 'Send automated WhatsApp result'
                  }
                  onClick={() => void handleAutoMarksSend(row)}
                  className={
                    isMobile
                      ? 'w-full inline-flex items-center justify-center gap-1.5 rounded-xl bg-indigo-600 px-3 min-h-[44px] text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50'
                      : 'inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3 min-h-[38px] text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50'
                  }
                >
                  <Send className={isMobile ? 'h-4 w-4' : 'h-3.5 w-3.5'} />
                  {isSendingAuto ? 'Sending...' : 'Send Marks WA'}
                </button>
              )}
            </div>
            <RowActionsMenu
              label="Send manually"
              disabled={!row.id || sendingAlertStudentId === row.student_id}
              ariaLabel={`More actions for ${row.student_name}`}
              onSelect={() => void handleSendExamWhatsApp(row)}
            />
          </div>
          {/* Hide manual label while automated logs load or when an automated record exists for this exam. */}
          {row.alert_sent && sentTimeLabel && !notif && !autoMetaRefreshing && (
            <span className="text-[11px] font-medium text-emerald-700">
              Manual sent at {sentTimeLabel}
            </span>
          )}
        </div>
      );
    }

    return (
      <div className={isMobile ? 'space-y-1' : 'inline-flex flex-col items-end gap-1'}>
        {canMutate && (
          <button
            type="button"
            disabled={!row.id || sendingAlertStudentId === row.student_id}
            onClick={() => void handleSendExamWhatsApp(row)}
            className={
              isMobile
                ? `w-full inline-flex items-center justify-center gap-1.5 rounded-xl px-3 min-h-[44px] text-xs font-semibold disabled:opacity-50 ${
                    row.alert_sent
                      ? 'border border-emerald-200 bg-emerald-50 text-emerald-700 hover:bg-emerald-100'
                      : 'bg-emerald-600 text-white hover:bg-emerald-700'
                  }`
                : `inline-flex items-center gap-1 rounded-lg px-3 min-h-[38px] text-xs font-semibold disabled:opacity-50 ${
                    row.alert_sent
                      ? 'border border-emerald-200 bg-emerald-50 text-emerald-700 hover:bg-emerald-100'
                      : 'bg-emerald-600 text-white hover:bg-emerald-700'
                  }`
            }
          >
            <MessageCircle className={isMobile ? 'h-4 w-4' : 'h-3.5 w-3.5'} />
            {row.alert_sent ? 'Re-send' : 'Send on WhatsApp'}
          </button>
        )}
        {canAutoMarks && !isOptedIn && !isDemoted && (
          <span className="text-[11px] text-slate-500">
            No WhatsApp consent, manual only
          </span>
        )}
        {sentTimeLabel && (
          <span className="text-[11px] font-medium text-emerald-700">
            Sent at {sentTimeLabel}
          </span>
        )}
      </div>
    );
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Tests &amp; Marks</h1>
          <p className="text-sm text-slate-600 mt-0.5">
            Create exams, record student scores, and share test results on WhatsApp
          </p>
        </div>

        {canMutate && (
          <button
            type="button"
            onClick={() => {
              setCreateExamError(null);
              setCreateModalOpen(true);
            }}
            className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-brand-600 px-4 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 self-start sm:self-auto"
          >
            <Plus className="h-4 w-4" />
            Create Exam
          </button>
        )}
      </div>

      {/* Filters */}
      <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div>
          <label htmlFor="exam-batch-filter" className="block text-xs font-medium text-slate-600 mb-1">
            Filter by {terms.batch}
          </label>
          <select
            id="exam-batch-filter"
            value={examBatchFilter}
            onChange={(e) => setExamBatchFilter(e.target.value)}
            className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm"
          >
            <option value="">All {terms.batches}</option>
            {batches.map((b) => (
              <option key={b.id} value={b.id}>
                {formatClassLabel(b.batch_name, b.batch_academic_year ?? b.academic_year)}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label htmlFor="exam-select" className="block text-xs font-medium text-slate-600 mb-1">
            Select Exam
          </label>
          <select
            id="exam-select"
            value={selectedExamId}
            onChange={(e) => setSelectedExamId(e.target.value)}
            disabled={exams.length === 0}
            className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm disabled:bg-slate-50"
          >
            {exams.length === 0 ? (
              <option value="">No exams available</option>
            ) : (
              exams.map((ex) => (
                <option key={ex.id} value={ex.id}>
                  {ex.exam_name} ({formatClassLabel(ex.batch_name, ex.batch_academic_year)} •{' '}
                  {formatDisplayDate(ex.exam_date)})
                </option>
              ))
            )}
          </select>
        </div>
      </div>

      {examsLoading && <LoadingSkeleton rows={5} cards={0} />}
      {!examsLoading && examsError != null && (
        <ErrorBanner error={examsError} title="Unable to load exams" onRetry={loadExams} />
      )}

      {!examsLoading && !examsError && exams.length === 0 && (
        <EmptyState
          icon={Award}
          title="No exams created yet"
          description={`Create a test or exam for a ${terms.batch.toLowerCase()} to enter marks and share results on WhatsApp.`}
          actionLabel={canMutate ? 'Create First Exam' : undefined}
          onAction={canMutate ? () => setCreateModalOpen(true) : undefined}
        />
      )}

      {!examsLoading && !examsError && selectedExamId && (
        <>
          {scoresLoading && <LoadingSkeleton rows={6} cards={0} />}
          {!scoresLoading && scoresError != null && (
            <ErrorBanner
              error={scoresError}
              title="Unable to load exam scores"
              onRetry={() => loadExamScores(selectedExamId)}
            />
          )}

          {!scoresLoading && !scoresError && examMeta && (
            <div className="rounded-2xl border border-slate-200 bg-white p-4 sm:p-5 shadow-sm space-y-4">
              <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3 border-b border-slate-200 pb-4">
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-lg font-bold text-slate-900">{examMeta.exam_name}</h2>
                    {isMarksLocked && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 border border-slate-300 px-2.5 py-0.5 text-xs font-semibold text-slate-700">
                        <Lock className="h-3 w-3" />
                        Marks Locked
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-slate-500">
                    {formatClassLabel(examMeta.batch_name, examMeta.batch_academic_year)} • Date:{' '}
                    {formatDisplayDate(examMeta.exam_date)} • Max Marks: {examMeta.max_marks}
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs font-medium text-slate-600">WhatsApp Template:</span>
                  {(Object.keys(RESULT_TEMPLATES) as ResultTemplateKey[]).map((key) => (
                    <button
                      key={key}
                      type="button"
                      onClick={() => setResultTemplate(key)}
                      className={`rounded-lg px-3 min-h-[36px] text-xs font-semibold border ${
                        resultTemplate === key
                          ? 'bg-emerald-600 text-white border-emerald-600'
                          : 'bg-slate-50 text-slate-700 border-slate-200 hover:bg-slate-100'
                      }`}
                    >
                      {RESULT_TEMPLATES[key].label}
                    </button>
                  ))}

                  {canMutate && scoreRows.length > 0 && (
                    <>
                      {/* Show Unlock to Edit whenever marks are locked for admin/operator. */}
                      {isMarksLocked && (
                        <button
                          type="button"
                          onClick={() => setUnlockModalOpen(true)}
                          className="inline-flex items-center gap-1.5 rounded-xl border border-amber-300 bg-amber-50 px-3.5 min-h-[44px] text-xs sm:text-sm font-semibold text-amber-900 hover:bg-amber-100"
                        >
                          <Unlock className="h-4 w-4" />
                          Unlock to Edit
                        </button>
                      )}

                      {hasSavedScores && isUnlocked && (
                        <button
                          type="button"
                          disabled={savingScores}
                          onClick={handleCancelUnlock}
                          className="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-xs sm:text-sm font-semibold text-slate-700 hover:bg-slate-50"
                        >
                          <X className="h-4 w-4" />
                          Cancel
                        </button>
                      )}

                      <button
                        type="button"
                        // Enable Save Changes once explicitly unlocked, even when all rows have alert_sent.
                        disabled={savingScores || isMarksLocked}
                        onClick={() => void handleSaveAllMarks()}
                        className="inline-flex items-center gap-1.5 rounded-xl bg-brand-600 px-4 min-h-[44px] text-xs sm:text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-50 disabled:cursor-not-allowed"
                      >
                        <Save className="h-4 w-4" />
                        {savingScores
                          ? 'Saving...'
                          : isUnlocked
                            ? 'Save Changes'
                            : 'Save Marks'}
                      </button>
                    </>
                  )}
                </div>
              </div>

              {/* Admin-only Automated marks_secured Controls (flag + role gated) */}
              {canAutoMarks && (
                <div className="rounded-xl border border-indigo-200 bg-indigo-50/40 p-3.5 space-y-3">
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                    <div className="space-y-0.5">
                      <p className="text-xs sm:text-sm font-semibold text-indigo-950">
                        Automated WhatsApp Results (marks_secured)
                      </p>
                      {examSummary ? (
                        <p className="text-xs text-slate-600">
                          Sent <strong>{examSummary.sent_count}</strong> of{' '}
                          <strong>{examSummary.total_students}</strong>
                          {examSummary.failed_count > 0 && (
                            <> • Failed: <strong className="text-rose-700">{examSummary.failed_count}</strong></>
                          )}
                          {examSummary.skipped_count > 0 && (
                            <> • Skipped: <strong>{examSummary.skipped_count}</strong></>
                          )}
                          {examSummary.last_sent_at && (
                            <> • Last sent {formatDateTimeIST(examSummary.last_sent_at)}</>
                          )}
                        </p>
                      ) : (
                        <p className="text-xs text-slate-500">
                          Delivery summary unavailable — click Refresh to check.
                        </p>
                      )}
                      <p className="text-[11px] text-slate-500">
                        Resending notifies only students whose score or result changed since their last sent alert.
                      </p>
                    </div>

                    <div className="flex flex-wrap items-center gap-2 shrink-0">
                      <button
                        type="button"
                        disabled={autoMetaRefreshing}
                        onClick={() => void loadAutoMarksMeta(examMeta.id)}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 min-h-[40px] text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-60"
                      >
                        <RefreshCw
                          className={`h-3.5 w-3.5 ${autoMetaRefreshing ? 'animate-spin' : ''}`}
                        />
                        Refresh
                      </button>
                      {(examSummary?.failed_count ?? 0) > 0 && (
                        <button
                          type="button"
                          disabled={batchSending || !isExamCompleted}
                          onClick={() => void handleBatchMarksSend({ retryFailedOnly: true })}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-rose-300 bg-white px-3 min-h-[40px] text-xs font-semibold text-rose-700 hover:bg-rose-50 disabled:opacity-50"
                        >
                          Retry Failed
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={batchSending || !isExamCompleted}
                        onClick={() => void handleBatchMarksSend({ retryFailedOnly: false })}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 min-h-[40px] text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                      >
                        <Send className="h-3.5 w-3.5" />
                        {batchSending ? 'Sending Batch...' : 'Send Marks WhatsApp (next 50)'}
                      </button>
                    </div>
                  </div>

                  <label className="inline-flex items-center gap-2 text-xs text-slate-700 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={includeAttendanceAbsent}
                      onChange={(e) => setIncludeAttendanceAbsent(e.target.checked)}
                      className="h-4 w-4 rounded border-slate-300 text-indigo-600"
                    />
                    <span>Include students marked absent in daily attendance</span>
                  </label>

                  {optInCapHit && (
                    <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-1.5 text-xs text-amber-800">
                      Opt-in status loaded for the first 2,000 students only; remaining students default to manual WhatsApp.
                    </p>
                  )}

                  {autoDisabledNotice && (
                    <p className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-600">
                      Automated WhatsApp is disabled for this institute. Manual WhatsApp links remain available.
                    </p>
                  )}

                  {examSummary && !examSummary.is_completed && (
                    <div
                      role="status"
                      className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900"
                    >
                      <strong>Exam not complete:</strong> {examSummary.pending_score_count} pending
                      student{examSummary.pending_score_count === 1 ? '' : 's'}. Enter a score or
                      mark the student absent for each pending student and save before sending
                      automated results.
                    </div>
                  )}

                  {batchError && (
                    <div
                      role="alert"
                      className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800"
                    >
                      {batchError}
                    </div>
                  )}

                  {batchResult && (() => {
                    const countReason = (code: string) =>
                      batchResult.results.filter((r) => r.reason === code).length;
                    const manualSkipped = countReason('MANUAL_ALERT_ALREADY_SENT');
                    const inProgressCount =
                      countReason('IN_PROGRESS') + countReason('NOTIFICATION_IN_PROGRESS');
                    const staleQueuedCount = countReason('STALE_QUEUED');
                    const excludedAbsentCount = countReason('STUDENT_ATTENDANCE_ABSENT');
                    const internalErrorCount = countReason('INTERNAL_ERROR');

                    return (
                      <div
                        className={`rounded-lg border px-3 py-2.5 text-xs space-y-1.5 ${
                          batchResult.circuit_breaker_tripped
                            ? 'border-amber-300 bg-amber-50 text-amber-900'
                            : 'border-indigo-200 bg-white text-slate-800'
                        }`}
                      >
                        <p>
                          <strong>Batch summary:</strong> {batchResult.sent_count} sent •{' '}
                          {batchResult.skipped_count} skipped • {batchResult.failed_count} failed •{' '}
                          {batchResult.remaining_count} remaining
                        </p>
                        {(inProgressCount > 0 ||
                          staleQueuedCount > 0 ||
                          excludedAbsentCount > 0 ||
                          internalErrorCount > 0) && (
                          <p className="text-[11px] text-slate-600">
                            {inProgressCount > 0 && `In progress: ${inProgressCount} `}
                            {staleQueuedCount > 0 && `• Timed out (safe to retry): ${staleQueuedCount} `}
                            {excludedAbsentCount > 0 && `• Attendance absent (excluded): ${excludedAbsentCount} `}
                            {internalErrorCount > 0 && `• Internal errors: ${internalErrorCount}`}
                          </p>
                        )}
                        {batchResult.circuit_breaker_tripped && (
                          <p className="font-semibold text-amber-900">
                            Batch paused early (circuit breaker tripped on HTTP/network errors). Refresh delivery status before retrying.
                          </p>
                        )}
                        {manualSkipped > 0 && (
                          <div className="flex flex-wrap items-center gap-2 pt-0.5">
                            <span>
                              {manualSkipped} student(s) already alerted manually — include them?
                            </span>
                            <button
                              type="button"
                              disabled={batchSending || !isExamCompleted}
                              onClick={() =>
                                void handleBatchMarksSend({ confirmResendManual: true })
                              }
                              className="rounded-lg border border-indigo-300 bg-indigo-50 px-2.5 py-1 text-[11px] font-semibold text-indigo-800 hover:bg-indigo-100 disabled:opacity-50"
                            >
                              Include &amp; Send
                            </button>
                          </div>
                        )}
                        {batchResult.remaining_count > 0 && (
                          <p className="text-[11px] text-slate-600">
                            Click &ldquo;Send Marks WhatsApp (next 50)&rdquo; again to process the remaining students.
                          </p>
                        )}
                      </div>
                    );
                  })()}
                </div>
              )}

              {scoreRows.length === 0 ? (
                <EmptyState
                  icon={Users}
                  title={`No active students in this ${terms.batch.toLowerCase()}`}
                  description={`Enroll active students in this ${terms.batch.toLowerCase()} to record test marks.`}
                />
              ) : (
                <>
                  {/* Desktop Bulk Marks Grid */}
                  <div className="hidden lg:block overflow-x-auto">
                    <table className="w-full text-left text-sm">
                      <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                        <tr>
                          <th className="py-2.5 pr-3">Student</th>
                          <th className="py-2.5 px-3 w-32">Marks (/ {examMeta.max_marks})</th>
                          <th className="py-2.5 px-3 w-24">Absent</th>
                          <th className="py-2.5 px-3 w-24">Live %</th>
                          <th className="py-2.5 px-3">Remarks</th>
                          <th className="py-2.5 pl-3 text-right">WhatsApp</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {scoreRows.map((row) => {
                          // Allow editing sent rows once explicitly unlocked by admin/operator.
                          const rowLocked = !canMutate || isMarksLocked;
                          const numMarks = Number(row.marksInput);
                          const livePct = row.is_absent
                            ? 'Absent'
                            : row.marksInput.trim() !== '' &&
                                Number.isFinite(numMarks) &&
                                examMeta.max_marks > 0
                              ? `${((numMarks / examMeta.max_marks) * 100).toFixed(1)}%`
                              : '—';

                          return (
                            <tr key={row.student_id}>
                              <td className="py-3 pr-3">
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <p className="font-medium text-slate-900">{row.student_name}</p>
                                  {row.attendance_status && (
                                    <span
                                      className={`inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-semibold border ${attendanceBadgeClass(
                                        row.attendance_status,
                                      )}`}
                                    >
                                      {row.attendance_status}
                                    </span>
                                  )}
                                  {row.alert_sent && (
                                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-slate-100 text-slate-600 border border-slate-200">
                                      <Lock className="h-2.5 w-2.5" />
                                      Locked
                                    </span>
                                  )}
                                </div>
                                <p className="text-xs text-slate-500">{row.student_code}</p>
                              </td>
                              <td className="py-3 px-3">
                                <input
                                  type="number"
                                  step="0.01"
                                  min={0}
                                  max={examMeta.max_marks}
                                  disabled={rowLocked || row.is_absent}
                                  value={row.is_absent ? '0' : row.marksInput}
                                  onChange={(e) =>
                                    updateScoreRow(row.student_id, { marksInput: e.target.value })
                                  }
                                  className="w-full rounded-lg border border-slate-300 px-2.5 min-h-[38px] text-sm disabled:bg-slate-100 disabled:text-slate-500"
                                />
                              </td>
                              <td className="py-3 px-3">
                                <label className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-700 cursor-pointer">
                                  <input
                                    type="checkbox"
                                    disabled={rowLocked}
                                    checked={row.is_absent}
                                    onChange={(e) =>
                                      updateScoreRow(row.student_id, {
                                        is_absent: e.target.checked,
                                        marksInput: e.target.checked
                                          ? '0'
                                          : row.marksInput === '0'
                                            ? ''
                                            : row.marksInput,
                                      })
                                    }
                                    className="h-4 w-4 rounded border-slate-300 text-rose-600 disabled:opacity-60"
                                  />
                                  Absent
                                </label>
                              </td>
                              <td className="py-3 px-3 font-semibold text-slate-800">{livePct}</td>
                              <td className="py-3 px-3">
                                <input
                                  type="text"
                                  maxLength={255}
                                  disabled={rowLocked}
                                  value={row.remarksInput}
                                  onChange={(e) =>
                                    updateScoreRow(row.student_id, { remarksInput: e.target.value })
                                  }
                                  placeholder="Optional remarks..."
                                  className="w-full rounded-lg border border-slate-300 px-2.5 min-h-[38px] text-xs disabled:bg-slate-100 disabled:text-slate-500"
                                />
                              </td>
                              <td className="py-3 pl-3 text-right">
                                {renderRowWhatsAppActions(row, false)}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>

                  {/* Mobile Cards */}
                  <div className="lg:hidden space-y-3">
                    {scoreRows.map((row) => {
                      // Allow editing sent rows once explicitly unlocked by admin/operator.
                      const rowLocked = !canMutate || isMarksLocked;
                      const numMarks = Number(row.marksInput);
                      const livePct = row.is_absent
                        ? 'Absent'
                        : row.marksInput.trim() !== '' &&
                            Number.isFinite(numMarks) &&
                            examMeta.max_marks > 0
                          ? `${((numMarks / examMeta.max_marks) * 100).toFixed(1)}%`
                          : '—';

                      return (
                        <div
                          key={row.student_id}
                          className="rounded-xl border border-slate-200 p-3.5 space-y-2.5"
                        >
                          <div className="flex items-start justify-between gap-2">
                            <div className="min-w-0">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <p className="font-semibold text-slate-900">{row.student_name}</p>
                                {row.attendance_status && (
                                  <span
                                    className={`inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-semibold border ${attendanceBadgeClass(
                                      row.attendance_status,
                                    )}`}
                                  >
                                    {row.attendance_status}
                                  </span>
                                )}
                              </div>
                              <p className="text-xs text-slate-500">{row.student_code}</p>
                            </div>
                            <span className="text-xs font-bold px-2.5 py-1 rounded-full bg-slate-100 text-slate-800 shrink-0">
                              {livePct}
                            </span>
                          </div>

                          <div className="grid grid-cols-2 gap-2 items-center">
                            <div>
                              <label className="block text-[11px] text-slate-500 mb-1">
                                Marks (/ {examMeta.max_marks})
                              </label>
                              <input
                                type="number"
                                step="0.01"
                                min={0}
                                max={examMeta.max_marks}
                                disabled={rowLocked || row.is_absent}
                                value={row.is_absent ? '0' : row.marksInput}
                                onChange={(e) =>
                                  updateScoreRow(row.student_id, { marksInput: e.target.value })
                                }
                                className="w-full rounded-xl border border-slate-300 px-3 min-h-[44px] text-sm disabled:bg-slate-100 disabled:text-slate-500"
                              />
                            </div>
                            <label className="inline-flex items-center gap-2 text-sm font-medium text-slate-700 pt-5">
                              <input
                                type="checkbox"
                                disabled={rowLocked}
                                checked={row.is_absent}
                                onChange={(e) =>
                                  updateScoreRow(row.student_id, {
                                    is_absent: e.target.checked,
                                    marksInput: e.target.checked
                                      ? '0'
                                      : row.marksInput === '0'
                                        ? ''
                                        : row.marksInput,
                                  })
                                }
                                className="h-5 w-5 rounded border-slate-300 text-rose-600 disabled:opacity-60"
                              />
                              Absent
                            </label>
                          </div>

                          <input
                            type="text"
                            maxLength={255}
                            disabled={rowLocked}
                            value={row.remarksInput}
                            onChange={(e) =>
                              updateScoreRow(row.student_id, { remarksInput: e.target.value })
                            }
                            placeholder="Remarks (optional)"
                            className="w-full rounded-xl border border-slate-300 px-3 min-h-[44px] text-xs disabled:bg-slate-100 disabled:text-slate-500"
                          />

                          {renderRowWhatsAppActions(row, true)}
                        </div>
                      );
                    })}
                  </div>
                </>
              )}
            </div>
          )}
        </>
      )}

      {/* Unlock Marks Confirmation Modal */}
      <Modal
        isOpen={unlockModalOpen}
        onClose={() => setUnlockModalOpen(false)}
        title="Unlock Saved Marks?"
        subtitle={
          examMeta
            ? `${examMeta.exam_name} • ${formatClassLabel(examMeta.batch_name, examMeta.batch_academic_year)}`
            : undefined
        }
      >
        <div className="space-y-4">
          <p className="text-sm text-slate-600">
            Saved marks are locked to prevent accidental edits. Unlocking allows you to update
            scores or absent status (for example, after a makeup or retest), including rows where a
            WhatsApp result was already sent.
          </p>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setUnlockModalOpen(false)}
              className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-semibold text-slate-700 hover:bg-slate-50"
            >
              Keep Locked
            </button>
            <button
              type="button"
              onClick={() => {
                setIsUnlocked(true);
                setUnlockModalOpen(false);
              }}
              className="inline-flex items-center gap-1.5 rounded-xl bg-amber-600 px-4 min-h-[44px] text-sm font-semibold text-white hover:bg-amber-700"
            >
              <Unlock className="h-4 w-4" />
              Unlock to Edit
            </button>
          </div>
        </div>
      </Modal>

      {/* Confirm Resend after MANUAL_ALERT_ALREADY_SENT (API-073) */}
      <Modal
        isOpen={Boolean(manualConfirmTarget)}
        onClose={() => setManualConfirmTarget(null)}
        title="Manual Alert Already Sent"
        subtitle={manualConfirmTarget?.student_name}
      >
        {manualConfirmTarget && (
          <div className="space-y-4">
            <p className="text-sm text-slate-700">
              A manual WhatsApp result alert was already sent for{' '}
              <strong>{manualConfirmTarget.student_name}</strong>. Send an automated WhatsApp
              message anyway?
            </p>
            <div className="flex flex-col-reverse sm:flex-row sm:justify-end gap-2">
              <button
                type="button"
                onClick={() => setManualConfirmTarget(null)}
                className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => {
                  const row = manualConfirmTarget;
                  setManualConfirmTarget(null);
                  void handleAutoMarksSend(row, {
                    confirmResendManual: true,
                    isRetry: true,
                  });
                }}
                className="rounded-xl bg-indigo-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-indigo-700"
              >
                Send Automatically
              </button>
            </div>
          </div>
        )}
      </Modal>

      {/* Create Exam Modal */}
      <Modal
        isOpen={createModalOpen}
        onClose={() => setCreateModalOpen(false)}
        title="Create Exam / Test"
        subtitle={`Set up a test for a ${terms.batch.toLowerCase()} to record student marks`}
      >
        <form onSubmit={handleCreateExam} className="space-y-4">
          {createExamError && (
            <div
              role="alert"
              className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800"
            >
              {createExamError}
            </div>
          )}

          <div>
            <label htmlFor="new-exam-batch" className="block text-sm font-medium text-slate-700 mb-1">
              {terms.batch} <span className="text-rose-600">*</span>
            </label>
            <select
              id="new-exam-batch"
              required
              value={newExamBatchId}
              onChange={(e) => setNewExamBatchId(e.target.value)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
            >
              {batches.map((b) => (
                <option key={b.id} value={b.id}>
                  {formatClassLabel(b.batch_name, b.batch_academic_year ?? b.academic_year)}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="new-exam-name" className="block text-sm font-medium text-slate-700 mb-1">
              Exam / Test Name <span className="text-rose-600">*</span>
            </label>
            <input
              id="new-exam-name"
              type="text"
              required
              minLength={2}
              maxLength={150}
              placeholder="e.g. Unit Test 1 - Physics"
              value={newExamName}
              onChange={(e) => setNewExamName(e.target.value)}
              className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label htmlFor="new-exam-date" className="block text-sm font-medium text-slate-700 mb-1">
                Exam Date <span className="text-rose-600">*</span>
              </label>
              <input
                id="new-exam-date"
                type="date"
                required
                value={newExamDate}
                onChange={(e) => setNewExamDate(e.target.value)}
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
              />
            </div>

            <div>
              <label htmlFor="new-exam-max" className="block text-sm font-medium text-slate-700 mb-1">
                Max Marks <span className="text-rose-600">*</span>
              </label>
              <input
                id="new-exam-max"
                type="number"
                step="0.01"
                min="1"
                max="10000"
                required
                value={newExamMaxMarks}
                onChange={(e) => setNewExamMaxMarks(e.target.value)}
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
              />
            </div>
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setCreateModalOpen(false)}
              className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-semibold text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={creatingExam}
              className="rounded-xl bg-brand-600 px-4 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
            >
              {creatingExam ? 'Creating...' : 'Create Exam'}
            </button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
