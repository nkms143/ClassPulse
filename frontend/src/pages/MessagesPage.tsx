import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Award,
  BookOpenCheck,
  Cake,
  Check,
  Copy,
  Lock,
  MessageCircle,
  Plus,
  Save,
  Send,
  Unlock,
  Users,
  X,
} from 'lucide-react';
import { ApiError } from '../api/client';
import { batchesApi, examsApi, messagesApi, studentsApi } from '../api/endpoints';
import { Modal } from '../components/Modal';
import { useToast } from '../components/Toast';
import { EmptyState, ErrorBanner, LoadingSkeleton } from '../components/ViewStates';
import { useAuth } from '../context/AuthContext';
import type {
  AttendanceStatus,
  BatchItem,
  ExamItem,
  ExamScoreItem,
  MessageRecipientItem,
  StudentBirthdayItem,
} from '../types/api';
import { formatClassLabel } from '../utils/academicYear';
import { buildWhatsAppDirectUrl, formatDisplayDate, formatSentTime } from '../utils/dateFormat';
import { formatWhatsAppDisplay, todayIST, YMD_REGEX } from '../utils/format';

type PresetKey = 'holiday' | 'birthday' | 'timing' | 'general';
type AudienceMode = 'all' | 'batch' | 'birthdays';
type ResultTemplateKey = 'standard' | 'appreciation' | 'improvement';

const MESSAGE_PRESETS: Record<PresetKey, { label: string; text: string }> = {
  holiday: {
    label: 'Holiday',
    text: 'Dear {parent}, please note that classes will remain closed tomorrow on account of a scheduled holiday. Regular classes will resume the following day.',
  },
  birthday: {
    label: 'Birthday',
    text: 'Happy Birthday {student}! Wishing you a joyful year ahead filled with learning and success. Warm wishes from all of us!',
  },
  timing: {
    label: 'Timing Change',
    text: 'Dear {parent}, please note a timing update for {batch}: classes will follow the revised schedule starting tomorrow. Kindly plan accordingly.',
  },
  general: {
    label: 'General',
    text: 'Dear {parent}, this is an update regarding {student} ({batch}). Please reach out to the institute office if you have any questions.',
  },
};

const RESULT_TEMPLATES: Record<ResultTemplateKey, { label: string }> = {
  standard: { label: 'Standard' },
  appreciation: { label: 'Appreciation' },
  improvement: { label: 'Needs Improvement' },
};

interface EditableScoreRow extends ExamScoreItem {
  marksInput: string;
  remarksInput: string;
}

function personalizeMessage(
  template: string,
  params: { student: string; parent: string; batch: string },
): string {
  return template
    .replace(/\{student\}/gi, params.student)
    .replace(/\{parent\}/gi, params.parent)
    .replace(/\{batch\}/gi, params.batch);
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

export function MessagesPage() {
  const { hasRole } = useAuth();
  const { showToast } = useToast();
  const canMutate = hasRole('admin', 'operator');

  const [activeTab, setActiveTab] = useState<'broadcasts' | 'exams'>('broadcasts');
  const [batches, setBatches] = useState<BatchItem[]>([]);

  // Broadcasts state
  const [preset, setPreset] = useState<PresetKey>('holiday');
  const [messageText, setMessageText] = useState(MESSAGE_PRESETS.holiday.text);
  const [audienceMode, setAudienceMode] = useState<AudienceMode>('all');
  const [selectedBatchId, setSelectedBatchId] = useState('');
  const [birthdayDaysAhead, setBirthdayDaysAhead] = useState(0);
  const [recipients, setRecipients] = useState<MessageRecipientItem[]>([]);
  const [birthdayRecipients, setBirthdayRecipients] = useState<StudentBirthdayItem[]>([]);
  const [recipientsLoading, setRecipientsLoading] = useState(true);
  const [recipientsError, setRecipientsError] = useState<unknown>(null);
  const [copied, setCopied] = useState(false);

  // Test Marks / Exams state
  const [examBatchFilter, setExamBatchFilter] = useState('');
  const [exams, setExams] = useState<ExamItem[]>([]);
  const [examsLoading, setExamsLoading] = useState(false);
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

  const broadcastContextKey = todayIST();

  const loadBroadcastRecipients = useCallback(async () => {
    setRecipientsLoading(true);
    setRecipientsError(null);
    try {
      if (audienceMode === 'birthdays') {
        const res = await studentsApi.getBirthdays({ days_ahead: birthdayDaysAhead });
        setBirthdayRecipients(res.items);
        setRecipients([]);
      } else {
        const res = await messagesApi.listRecipients({
          batch_id: audienceMode === 'batch' && selectedBatchId ? selectedBatchId : undefined,
          message_type: preset,
          context_key: broadcastContextKey,
        });
        setRecipients(res.items.filter((item) => item.status === 'Active'));
        setBirthdayRecipients([]);
      }
    } catch (err) {
      setRecipientsError(err);
    } finally {
      setRecipientsLoading(false);
    }
  }, [audienceMode, selectedBatchId, birthdayDaysAhead, preset, broadcastContextKey]);

  useEffect(() => {
    if (activeTab === 'broadcasts') {
      void loadBroadcastRecipients();
    }
  }, [activeTab, loadBroadcastRecipients]);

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
      }
    } catch (err) {
      setExamsError(err);
    } finally {
      setExamsLoading(false);
    }
  }, [examBatchFilter, selectedExamId]);

  useEffect(() => {
    if (activeTab === 'exams') {
      void loadExams();
    }
  }, [activeTab, loadExams]);

  const loadExamScores = useCallback(async (examId: string) => {
    if (!examId) return;
    setScoresLoading(true);
    setScoresError(null);
    setIsUnlocked(false);
    try {
      const res = await examsApi.getScores(examId);
      setExamMeta(res.exam);
      const mapped: EditableScoreRow[] = res.items.map((item) => {
        // Apply attendance_status defaults only on rows without saved overrides (item.id === null)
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
    if (activeTab === 'exams' && selectedExamId) {
      void loadExamScores(selectedExamId);
    }
  }, [activeTab, selectedExamId, loadExamScores]);

  const hasSavedScores = useMemo(
    () => scoreRows.some((row) => row.id !== null),
    [scoreRows],
  );
  const isMarksLocked = hasSavedScores && !isUnlocked;
  const allRowsAlertSent = useMemo(
    () => scoreRows.length > 0 && scoreRows.every((row) => row.alert_sent),
    [scoreRows],
  );

  const handleSelectPreset = (key: PresetKey) => {
    setPreset(key);
    setMessageText(MESSAGE_PRESETS[key].text);
    if (key === 'birthday') {
      setAudienceMode('birthdays');
    }
  };

  const handleCopyMessage = async () => {
    if (!messageText.trim()) return;
    try {
      await navigator.clipboard.writeText(messageText);
      setCopied(true);
      showToast('Message copied to clipboard.', 'success');
      setTimeout(() => setCopied(false), 2000);
    } catch {
      showToast('Unable to copy message.', 'error');
    }
  };

  const queueItems = useMemo(() => {
    if (audienceMode === 'birthdays') {
      return birthdayRecipients.map((b) => ({
        student_id: b.student_id,
        student_code: b.student_code,
        full_name: b.full_name,
        parent_name: b.parent_name,
        parent_whatsapp: b.parent_whatsapp,
        batch_name: b.batch_name,
        last_sent_at: b.last_sent_at ?? null,
        birthday_date: b.birthday_date,
        extra:
          b.turns_age > 0
            ? `Turns ${b.turns_age} (${formatDisplayDate(b.birthday_date)})`
            : formatDisplayDate(b.birthday_date),
      }));
    }
    return recipients.map((r) => ({
      student_id: r.student_id,
      student_code: r.student_code,
      full_name: r.full_name,
      parent_name: r.parent_name,
      parent_whatsapp: r.parent_whatsapp,
      batch_name: r.batch_name,
      last_sent_at: r.last_sent_at ?? null,
      birthday_date: null as string | null,
      extra: null as string | null,
    }));
  }, [audienceMode, birthdayRecipients, recipients]);

  const handleBroadcastSendClick = (item: (typeof queueItems)[number]) => {
    const messageType = audienceMode === 'birthdays' ? 'birthday' : preset;
    const contextKey =
      audienceMode === 'birthdays' && item.birthday_date
        ? item.birthday_date.slice(0, 4)
        : broadcastContextKey;

    void messagesApi
      .logSent({
        student_id: item.student_id,
        message_type: messageType,
        context_key: contextKey,
      })
      .then((res) => {
        if (audienceMode === 'birthdays') {
          setBirthdayRecipients((prev) =>
            prev.map((b) =>
              b.student_id === item.student_id ? { ...b, last_sent_at: res.sent_at } : b,
            ),
          );
        } else {
          setRecipients((prev) =>
            prev.map((r) =>
              r.student_id === item.student_id ? { ...r, last_sent_at: res.sent_at } : r,
            ),
          );
        }
      })
      .catch(() => {});
  };

  const handleCreateExam = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanName = newExamName.trim();
    const parsedMax = Number(newExamMaxMarks);

    if (!newExamBatchId) {
      setCreateExamError('Please select a batch.');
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

  return (
    <div className="space-y-6">
      {/* Header & Tabs */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Messages &amp; Test Marks</h1>
          <p className="text-sm text-slate-600 mt-0.5">
            WhatsApp parent broadcasts, birthday wishes, and exam score alerts
          </p>
        </div>

        <div className="flex rounded-xl bg-slate-200/70 p-1 self-start sm:self-auto">
          <button
            type="button"
            onClick={() => setActiveTab('broadcasts')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-4 min-h-[44px] text-sm font-semibold transition-colors ${
              activeTab === 'broadcasts'
                ? 'bg-white text-slate-900 shadow-sm'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            <MessageCircle className="h-4 w-4" />
            Broadcasts
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('exams')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-4 min-h-[44px] text-sm font-semibold transition-colors ${
              activeTab === 'exams'
                ? 'bg-white text-slate-900 shadow-sm'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            <BookOpenCheck className="h-4 w-4" />
            Test Marks
          </button>
        </div>
      </div>

      {/* TAB 1: WHATSAPP BROADCASTS */}
      {activeTab === 'broadcasts' && (
        <div className="grid grid-cols-1 xl:grid-cols-5 gap-6">
          {/* Composer */}
          <div className="xl:col-span-2 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm space-y-4 self-start">
            <div>
              <h2 className="text-base font-semibold text-slate-900">Message Composer</h2>
              <p className="text-xs text-slate-500 mt-0.5">
                Use placeholders {'{student}'}, {'{parent}'}, or {'{batch}'} to personalize each message.
              </p>
            </div>

            <div>
              <p className="text-xs font-medium text-slate-600 mb-1.5">Quick Presets</p>
              <div className="flex flex-wrap gap-2">
                {(Object.keys(MESSAGE_PRESETS) as PresetKey[]).map((key) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => handleSelectPreset(key)}
                    className={`rounded-xl px-3 min-h-[40px] text-xs font-semibold border transition-colors ${
                      preset === key
                        ? 'bg-brand-600 text-white border-brand-600'
                        : 'bg-slate-50 text-slate-700 border-slate-200 hover:bg-slate-100'
                    }`}
                  >
                    {MESSAGE_PRESETS[key].label}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <label htmlFor="broadcast-msg" className="block text-xs font-medium text-slate-600 mb-1">
                Message Text
              </label>
              <textarea
                id="broadcast-msg"
                rows={5}
                value={messageText}
                onChange={(e) => setMessageText(e.target.value)}
                placeholder="Type your WhatsApp message..."
                className="w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
              />
            </div>

            <div className="flex items-center justify-between gap-2">
              <span className="text-xs text-slate-500">{messageText.length} characters</span>
              <button
                type="button"
                onClick={() => void handleCopyMessage()}
                disabled={!messageText.trim()}
                className="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                {copied ? <Check className="h-4 w-4 text-emerald-600" /> : <Copy className="h-4 w-4" />}
                {copied ? 'Copied!' : 'Copy Message'}
              </button>
            </div>
          </div>

          {/* Audience & Queue */}
          <div className="xl:col-span-3 space-y-4">
            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-base font-semibold text-slate-900">
                  Audience &amp; WhatsApp Queue ({queueItems.length})
                </h2>
                <div className="flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    onClick={() => setAudienceMode('all')}
                    className={`inline-flex items-center gap-1 rounded-lg px-3 min-h-[38px] text-xs font-semibold border ${
                      audienceMode === 'all'
                        ? 'bg-slate-900 text-white border-slate-900'
                        : 'bg-white text-slate-700 border-slate-300'
                    }`}
                  >
                    <Users className="h-3.5 w-3.5" />
                    All Active
                  </button>
                  <button
                    type="button"
                    onClick={() => setAudienceMode('batch')}
                    className={`inline-flex items-center gap-1 rounded-lg px-3 min-h-[38px] text-xs font-semibold border ${
                      audienceMode === 'batch'
                        ? 'bg-slate-900 text-white border-slate-900'
                        : 'bg-white text-slate-700 border-slate-300'
                    }`}
                  >
                    Batch
                  </button>
                  <button
                    type="button"
                    onClick={() => setAudienceMode('birthdays')}
                    className={`inline-flex items-center gap-1 rounded-lg px-3 min-h-[38px] text-xs font-semibold border ${
                      audienceMode === 'birthdays'
                        ? 'bg-pink-600 text-white border-pink-600'
                        : 'bg-white text-slate-700 border-slate-300'
                    }`}
                  >
                    <Cake className="h-3.5 w-3.5" />
                    Birthdays
                  </button>
                </div>
              </div>

              {audienceMode === 'batch' && (
                <div>
                  <label htmlFor="msg-batch" className="block text-xs font-medium text-slate-600 mb-1">
                    Select Batch
                  </label>
                  <select
                    id="msg-batch"
                    value={selectedBatchId}
                    onChange={(e) => setSelectedBatchId(e.target.value)}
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
              )}

              {audienceMode === 'birthdays' && (
                <div>
                  <label htmlFor="msg-bday-window" className="block text-xs font-medium text-slate-600 mb-1">
                    Birthday Window
                  </label>
                  <select
                    id="msg-bday-window"
                    value={birthdayDaysAhead}
                    onChange={(e) => setBirthdayDaysAhead(Number(e.target.value))}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm"
                  >
                    <option value={0}>Today Only</option>
                    <option value={7}>Next 7 Days</option>
                    <option value={30}>Next 30 Days</option>
                  </select>
                </div>
              )}
            </div>

            {recipientsLoading && <LoadingSkeleton rows={5} cards={0} />}
            {!recipientsLoading && recipientsError != null && (
              <ErrorBanner
                error={recipientsError}
                title="Unable to load recipients"
                onRetry={loadBroadcastRecipients}
              />
            )}
            {!recipientsLoading && !recipientsError && queueItems.length === 0 && (
              <EmptyState
                icon={audienceMode === 'birthdays' ? Cake : Users}
                title={
                  audienceMode === 'birthdays'
                    ? 'No birthdays in this window'
                    : 'No recipients found'
                }
                description={
                  audienceMode === 'birthdays'
                    ? 'Try expanding the birthday window or add Date of Birth on student profiles.'
                    : 'No active students matched your audience filter.'
                }
              />
            )}
            {!recipientsLoading && !recipientsError && queueItems.length > 0 && (
              <div className="rounded-2xl border border-slate-200 bg-white divide-y divide-slate-100 shadow-sm">
                {queueItems.map((item) => {
                  const personalized = personalizeMessage(messageText, {
                    student: item.full_name,
                    parent: item.parent_name,
                    batch: item.batch_name,
                  });
                  const waUrl = buildWhatsAppDirectUrl(item.parent_whatsapp, personalized);
                  const sentTimeLabel = formatSentTime(item.last_sent_at);

                  return (
                    <div
                      key={item.student_id}
                      className="p-3.5 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2.5"
                    >
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <p className="text-sm font-semibold text-slate-900 truncate">
                            {item.full_name}
                          </p>
                          <span className="text-xs font-mono text-slate-500">
                            {item.student_code}
                          </span>
                          {item.extra && (
                            <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold bg-pink-50 text-pink-700 border border-pink-200">
                              {item.extra}
                            </span>
                          )}
                          {sentTimeLabel && (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200">
                              <Check className="h-3 w-3" />
                              Sent at {sentTimeLabel}
                            </span>
                          )}
                        </div>
                        <p className="text-xs text-slate-500 mt-0.5">
                          {item.batch_name} • Parent: {item.parent_name} (
                          {formatWhatsAppDisplay(item.parent_whatsapp)})
                        </p>
                      </div>

                      <a
                        href={waUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        onClick={() => handleBroadcastSendClick(item)}
                        className={`inline-flex items-center justify-center gap-1.5 rounded-xl px-3.5 min-h-[44px] text-xs font-semibold shrink-0 transition-colors ${
                          sentTimeLabel
                            ? 'bg-emerald-50 text-emerald-700 border border-emerald-200 hover:bg-emerald-100'
                            : 'bg-emerald-600 text-white hover:bg-emerald-700'
                        }`}
                      >
                        <Send className="h-4 w-4" />
                        {sentTimeLabel ? 'Re-send' : 'Send on WhatsApp'}
                      </a>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 2: TEST MARKS & EXAMS */}
      {activeTab === 'exams' && (
        <div className="space-y-4">
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm flex flex-col md:flex-row md:items-end justify-between gap-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 flex-1">
              <div>
                <label htmlFor="exam-batch-filter" className="block text-xs font-medium text-slate-600 mb-1">
                  Filter by Batch
                </label>
                <select
                  id="exam-batch-filter"
                  value={examBatchFilter}
                  onChange={(e) => setExamBatchFilter(e.target.value)}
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
                        {ex.exam_name} ({formatClassLabel(ex.batch_name, ex.batch_academic_year)} • {formatDisplayDate(ex.exam_date)})
                      </option>
                    ))
                  )}
                </select>
              </div>
            </div>

            {canMutate && (
              <button
                type="button"
                onClick={() => {
                  setCreateExamError(null);
                  setCreateModalOpen(true);
                }}
                className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-brand-600 px-4 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 shrink-0"
              >
                <Plus className="h-4 w-4" />
                Create Exam
              </button>
            )}
          </div>

          {examsLoading && <LoadingSkeleton rows={5} cards={0} />}
          {!examsLoading && examsError != null && (
            <ErrorBanner error={examsError} title="Unable to load exams" onRetry={loadExams} />
          )}

          {!examsLoading && !examsError && exams.length === 0 && (
            <EmptyState
              icon={Award}
              title="No exams created yet"
              description="Create a test or exam for a batch to enter marks and share results on WhatsApp."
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
                        {formatClassLabel(examMeta.batch_name, examMeta.batch_academic_year)} • Date: {formatDisplayDate(examMeta.exam_date)} • Max
                        Marks: {examMeta.max_marks}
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
                          {isMarksLocked && !allRowsAlertSent && (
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
                            disabled={savingScores || isMarksLocked || allRowsAlertSent}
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

                  {scoreRows.length === 0 ? (
                    <EmptyState
                      icon={Users}
                      title="No active students in this batch"
                      description="Enroll active students in this batch to record test marks."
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
                              const rowLocked = !canMutate || isMarksLocked || row.alert_sent;
                              const numMarks = Number(row.marksInput);
                              const livePct =
                                row.is_absent
                                  ? 'Absent'
                                  : row.marksInput.trim() !== '' &&
                                      Number.isFinite(numMarks) &&
                                      examMeta.max_marks > 0
                                    ? `${((numMarks / examMeta.max_marks) * 100).toFixed(1)}%`
                                    : '—';
                              const sentTimeLabel = formatSentTime(row.alert_sent_at);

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
                                        updateScoreRow(row.student_id, {
                                          marksInput: e.target.value,
                                        })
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
                                  <td className="py-3 px-3 font-semibold text-slate-800">
                                    {livePct}
                                  </td>
                                  <td className="py-3 px-3">
                                    <input
                                      type="text"
                                      maxLength={255}
                                      disabled={rowLocked}
                                      value={row.remarksInput}
                                      onChange={(e) =>
                                        updateScoreRow(row.student_id, {
                                          remarksInput: e.target.value,
                                        })
                                      }
                                      placeholder="Optional remarks..."
                                      className="w-full rounded-lg border border-slate-300 px-2.5 min-h-[38px] text-xs disabled:bg-slate-100 disabled:text-slate-500"
                                    />
                                  </td>
                                  <td className="py-3 pl-3 text-right">
                                    <div className="inline-flex flex-col items-end gap-1">
                                      {canMutate && (
                                        <button
                                          type="button"
                                          disabled={
                                            !row.id || sendingAlertStudentId === row.student_id
                                          }
                                          onClick={() => void handleSendExamWhatsApp(row)}
                                          className={`inline-flex items-center gap-1 rounded-lg px-3 min-h-[38px] text-xs font-semibold disabled:opacity-50 ${
                                            row.alert_sent
                                              ? 'border border-emerald-200 bg-emerald-50 text-emerald-700 hover:bg-emerald-100'
                                              : 'bg-emerald-600 text-white hover:bg-emerald-700'
                                          }`}
                                        >
                                          <MessageCircle className="h-3.5 w-3.5" />
                                          {row.alert_sent ? 'Re-send' : 'Send on WhatsApp'}
                                        </button>
                                      )}
                                      {sentTimeLabel && (
                                        <span className="text-[11px] font-medium text-emerald-700">
                                          Sent at {sentTimeLabel}
                                        </span>
                                      )}
                                    </div>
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
                          const rowLocked = !canMutate || isMarksLocked || row.alert_sent;
                          const numMarks = Number(row.marksInput);
                          const livePct =
                            row.is_absent
                              ? 'Absent'
                              : row.marksInput.trim() !== '' &&
                                  Number.isFinite(numMarks) &&
                                  examMeta.max_marks > 0
                                ? `${((numMarks / examMeta.max_marks) * 100).toFixed(1)}%`
                                : '—';
                          const sentTimeLabel = formatSentTime(row.alert_sent_at);

                          return (
                            <div
                              key={row.student_id}
                              className="rounded-xl border border-slate-200 p-3.5 space-y-2.5"
                            >
                              <div className="flex items-start justify-between gap-2">
                                <div>
                                  <div className="flex flex-wrap items-center gap-1.5">
                                    <p className="font-semibold text-slate-900">
                                      {row.student_name}
                                    </p>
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
                                <span className="text-xs font-bold px-2.5 py-1 rounded-full bg-slate-100 text-slate-800">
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
                                      updateScoreRow(row.student_id, {
                                        marksInput: e.target.value,
                                      })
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
                                  updateScoreRow(row.student_id, {
                                    remarksInput: e.target.value,
                                  })
                                }
                                placeholder="Remarks (optional)"
                                className="w-full rounded-xl border border-slate-300 px-3 min-h-[44px] text-xs disabled:bg-slate-100 disabled:text-slate-500"
                              />

                              {sentTimeLabel && (
                                <p className="text-[11px] font-medium text-emerald-700">
                                  Sent at {sentTimeLabel}
                                </p>
                              )}

                              {canMutate && (
                                <button
                                  type="button"
                                  disabled={!row.id || sendingAlertStudentId === row.student_id}
                                  onClick={() => void handleSendExamWhatsApp(row)}
                                  className={`w-full inline-flex items-center justify-center gap-1.5 rounded-xl px-3 min-h-[44px] text-xs font-semibold disabled:opacity-50 ${
                                    row.alert_sent
                                      ? 'border border-emerald-200 bg-emerald-50 text-emerald-700 hover:bg-emerald-100'
                                      : 'bg-emerald-600 text-white hover:bg-emerald-700'
                                  }`}
                                >
                                  <MessageCircle className="h-4 w-4" />
                                  {row.alert_sent ? 'Re-send' : 'Send on WhatsApp'}
                                </button>
                              )}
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
        </div>
      )}

      {/* Unlock Marks Confirmation Modal */}
      <Modal
        isOpen={unlockModalOpen}
        onClose={() => setUnlockModalOpen(false)}
        title="Unlock Saved Marks?"
        subtitle={
          examMeta ? `${examMeta.exam_name} • ${formatClassLabel(examMeta.batch_name, examMeta.batch_academic_year)}` : undefined
        }
      >
        <div className="space-y-4">
          <p className="text-sm text-slate-600">
            Saved marks are locked to prevent accidental edits. Unlocking allows you to update
            scores or absent status (for example, after a makeup or retest). Rows where a WhatsApp
            result has already been sent remain locked.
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

      {/* Create Exam Modal */}
      <Modal
        isOpen={createModalOpen}
        onClose={() => setCreateModalOpen(false)}
        title="Create Exam / Test"
        subtitle="Set up a test for a batch to record student marks"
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
              Batch <span className="text-rose-600">*</span>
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
