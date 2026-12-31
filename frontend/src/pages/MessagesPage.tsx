import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, Navigate, useSearchParams } from 'react-router-dom';
import { Cake, Check, Copy, Send, Users } from 'lucide-react';
import { batchesApi, messagesApi, studentsApi } from '../api/endpoints';
import { useToast } from '../components/Toast';
import { EmptyState, ErrorBanner, LoadingSkeleton } from '../components/ViewStates';
import type {
  BatchItem,
  MessageRecipientItem,
  StudentBirthdayItem,
} from '../types/api';
import { formatClassLabel } from '../utils/academicYear';
import { buildWhatsAppDirectUrl, formatDisplayDate, formatSentTime } from '../utils/dateFormat';
import { formatWhatsAppDisplay, todayIST } from '../utils/format';

type PresetKey = 'holiday' | 'birthday' | 'timing' | 'general';
type AudienceMode = 'all' | 'batch' | 'birthdays';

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

function personalizeMessage(
  template: string,
  params: { student: string; parent: string; batch: string },
): string {
  return template
    .replace(/\{student\}/gi, params.student)
    .replace(/\{parent\}/gi, params.parent)
    .replace(/\{batch\}/gi, params.batch);
}

export function MessagesPage() {
  const { showToast } = useToast();
  const [searchParams] = useSearchParams();
  const requestedTab = searchParams.get('tab');

  const [batches, setBatches] = useState<BatchItem[]>([]);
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

  const broadcastContextKey = todayIST();

  useEffect(() => {
    batchesApi
      .list({ is_active: true })
      .then((res) => setBatches(res.items))
      .catch(() => {});
  }, []);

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
    void loadBroadcastRecipients();
  }, [loadBroadcastRecipients]);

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

  // Redirect legacy ?tab=exams|exam|marks|tests links to the standalone Tests & Marks page.
  if (
    requestedTab === 'exams' ||
    requestedTab === 'exam' ||
    requestedTab === 'marks' ||
    requestedTab === 'tests'
  ) {
    return <Navigate to="/tests-and-marks" replace />;
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Messages</h1>
          <p className="text-sm text-slate-600 mt-0.5">
            WhatsApp parent broadcasts and birthday wishes. Looking for exam scores? Visit{' '}
            <Link to="/tests-and-marks" className="font-semibold text-brand-600 hover:underline">
              Tests &amp; Marks
            </Link>
            .
          </p>
        </div>
      </div>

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
    </div>
  );
}
