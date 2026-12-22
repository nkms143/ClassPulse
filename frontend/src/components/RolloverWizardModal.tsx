import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  Eye,
  HelpCircle,
  Play,
  RefreshCw,
  X,
} from 'lucide-react';
import { ApiError } from '../api/client';
import { rolloverApi, studentsApi } from '../api/endpoints';
import type {
  BatchItem,
  RolloverBatchMappingInput,
  RolloverPreviewResponse,
  RolloverStudentActionInput,
  RolloverStudentActionType,
  StudentItem,
} from '../types/api';
import { formatClassLabel } from '../utils/academicYear';
import { formatFeeMonth } from '../utils/dateFormat';
import { FEE_MONTH_REGEX, formatINR } from '../utils/format';
import { Modal } from './Modal';
import { useToast } from './Toast';
import { LoadingSkeleton } from './ViewStates';

const ACADEMIC_YEAR_RE = /^[0-9]{4}-[0-9]{2}$/;

interface BatchMappingRow {
  included: boolean;
  from_batch_id: string;
  from_batch_name: string;
  from_batch_academic_year: string | null;
  from_fee: number;
  mode: 'new' | 'existing';
  to_batch_id: string;
  new_batch_name: string;
  new_default_monthly_fee: string;
  archive_source_batch: boolean;
}

interface StudentActionRow {
  student_id: string;
  student_code: string;
  full_name: string;
  batch_id: string;
  batch_name: string;
  current_fee: number;
  action: RolloverStudentActionType;
  new_monthly_fee_amount: string;
  reason: string;
}

function generateIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `rollover-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export function RolloverWizardModal({
  isOpen,
  onClose,
  batches,
  onSuccess,
}: {
  isOpen: boolean;
  onClose: () => void;
  batches: BatchItem[];
  onSuccess: () => void;
}) {
  const { showToast } = useToast();

  const [step, setStep] = useState<1 | 2 | 3 | 4>(1);
  const [idempotencyKey, setIdempotencyKey] = useState('');
  const [showTip, setShowTip] = useState(true);

  // Step 1
  const [fromAcademicYear, setFromAcademicYear] = useState('2026-27');
  const [toAcademicYear, setToAcademicYear] = useState('2027-28');
  const [firstBillableMonth, setFirstBillableMonth] = useState('');
  const [proRataAmount, setProRataAmount] = useState('');
  const [copyTeachers, setCopyTeachers] = useState(false);

  // Step 2
  const [batchMappings, setBatchMappings] = useState<BatchMappingRow[]>([]);

  // Step 3
  const [studentsLoading, setStudentsLoading] = useState(false);
  const [studentActions, setStudentActions] = useState<StudentActionRow[]>([]);

  // Step 4
  const [previewing, setPreviewing] = useState(false);
  const [previewData, setPreviewData] = useState<RolloverPreviewResponse | null>(null);
  const [executing, setExecuting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const activeBatches = useMemo(() => batches.filter((b) => b.is_active), [batches]);

  useEffect(() => {
    if (!isOpen) return;
    setStep(1);
    setIdempotencyKey(generateIdempotencyKey());
    setFromAcademicYear('2026-27');
    setToAcademicYear('2027-28');
    setFirstBillableMonth('');
    setProRataAmount('');
    setCopyTeachers(false);
    setPreviewData(null);
    setErrorMsg(null);

    const initialMappings: BatchMappingRow[] = activeBatches.map((b) => ({
      included: false,
      from_batch_id: b.id,
      from_batch_name: b.batch_name,
      from_batch_academic_year: b.batch_academic_year ?? b.academic_year ?? null,
      from_fee: b.default_monthly_fee ?? 0,
      mode: 'new',
      to_batch_id: '',
      new_batch_name: b.batch_name,
      new_default_monthly_fee: String(b.default_monthly_fee ?? 0),
      archive_source_batch: false,
    }));
    setBatchMappings(initialMappings);

    setStudentsLoading(true);
    studentsApi
      .list({ status: 'Active', page: 1, page_size: 100 })
      .then(async (firstPage) => {
        let all: StudentItem[] = firstPage.items;
        const totalPages = Math.ceil(firstPage.total / 100);
        if (totalPages > 1) {
          const rest = await Promise.all(
            Array.from({ length: totalPages - 1 }, (_, i) =>
              studentsApi.list({ status: 'Active', page: i + 2, page_size: 100 }),
            ),
          );
          for (const pageRes of rest) {
            all = all.concat(pageRes.items);
          }
        }
        setStudentActions(
          all.map((s) => ({
            student_id: s.id,
            student_code: s.student_code,
            full_name: s.full_name,
            batch_id: s.batch_id,
            batch_name: s.batch_name,
            current_fee: s.monthly_fee_amount,
            action: 'promote',
            new_monthly_fee_amount: String(s.monthly_fee_amount),
            reason: '',
          })),
        );
      })
      .catch(() => {
        setErrorMsg('Unable to load active students for rollover.');
      })
      .finally(() => setStudentsLoading(false));
  }, [isOpen, activeBatches]);

  const updateBatchMapping = (batchId: string, patch: Partial<BatchMappingRow>) => {
    setBatchMappings((prev) =>
      prev.map((m) => (m.from_batch_id === batchId ? { ...m, ...patch } : m)),
    );
    setPreviewData(null);
  };

  const updateStudentAction = (studentId: string, patch: Partial<StudentActionRow>) => {
    setStudentActions((prev) =>
      prev.map((s) => (s.student_id === studentId ? { ...s, ...patch } : s)),
    );
    setPreviewData(null);
  };

  const buildPayload = (): {
    from_academic_year: string;
    to_academic_year: string;
    first_billable_month: string;
    pro_rata_amount?: number;
    batch_mappings: RolloverBatchMappingInput[];
    student_actions: RolloverStudentActionInput[];
  } | null => {
    const fromYr = fromAcademicYear.trim();
    const toYr = toAcademicYear.trim();
    if (!ACADEMIC_YEAR_RE.test(fromYr) || !ACADEMIC_YEAR_RE.test(toYr)) {
      setErrorMsg('Academic years must follow YYYY-YY format (e.g. 2026-27).');
      return null;
    }
    if (fromYr === toYr) {
      setErrorMsg('Target academic year must differ from source academic year.');
      return null;
    }
    if (!FEE_MONTH_REGEX.test(firstBillableMonth)) {
      setErrorMsg('Please select the First Billable Month (YYYY-MM).');
      return null;
    }
    let parsedProRata: number | undefined;
    if (proRataAmount.trim() !== '') {
      const n = Number(proRataAmount);
      if (!Number.isFinite(n) || n < 0 || n > 1000000) {
        setErrorMsg('Pro-rata amount must be between ₹0 and ₹10,00,000.');
        return null;
      }
      parsedProRata = Number(n.toFixed(2));
    }

    const selectedMappings = batchMappings.filter((m) => m.included);
    if (selectedMappings.length === 0) {
      setErrorMsg('Please select at least one batch to include in the rollover.');
      return null;
    }
    const includedBatchIds = new Set(selectedMappings.map((m) => m.from_batch_id));

    const mappedBatches: RolloverBatchMappingInput[] = [];
    for (const m of selectedMappings) {
      if (m.mode === 'existing') {
        if (!m.to_batch_id) {
          setErrorMsg(`Select an existing target batch for "${m.from_batch_name}".`);
          return null;
        }
        mappedBatches.push({
          from_batch_id: m.from_batch_id,
          to_batch_id: m.to_batch_id,
          archive_source_batch: m.archive_source_batch,
        });
      } else {
        const cleanName = m.new_batch_name.trim();
        const feeNum = Number(m.new_default_monthly_fee);
        if (!cleanName || cleanName.length > 120) {
          setErrorMsg(`Enter a valid new batch name (1–120 chars) for "${m.from_batch_name}".`);
          return null;
        }
        if (!Number.isFinite(feeNum) || feeNum <= 0 || feeNum > 1000000) {
          setErrorMsg(`Enter a valid default monthly fee (> 0) for "${cleanName}".`);
          return null;
        }
        mappedBatches.push({
          from_batch_id: m.from_batch_id,
          to_batch_id: null,
          new_batch_name: cleanName,
          new_default_monthly_fee: Number(feeNum.toFixed(2)),
          archive_source_batch: m.archive_source_batch,
        });
      }
    }

    const mappedStudents: RolloverStudentActionInput[] = [];
    for (const s of studentActions.filter((st) => includedBatchIds.has(st.batch_id))) {
      const item: RolloverStudentActionInput = {
        student_id: s.student_id,
        action: s.action,
        ...(s.reason.trim() ? { reason: s.reason.trim() } : {}),
      };
      if (s.action === 'promote' || s.action === 'retain') {
        const feeVal = Number(s.new_monthly_fee_amount);
        if (!Number.isFinite(feeVal) || feeVal <= 0 || feeVal > 1000000) {
          setErrorMsg(`Enter a valid monthly fee (> 0) for ${s.full_name}.`);
          return null;
        }
        item.new_monthly_fee_amount = Number(feeVal.toFixed(2));
        if (s.action === 'retain') {
          item.to_batch_id = s.batch_id;
        }
      }
      mappedStudents.push(item);
    }

    return {
      from_academic_year: fromYr,
      to_academic_year: toYr,
      first_billable_month: firstBillableMonth,
      ...(parsedProRata !== undefined ? { pro_rata_amount: parsedProRata } : {}),
      batch_mappings: mappedBatches,
      student_actions: mappedStudents,
    };
  };

  const handleRunPreview = async () => {
    setErrorMsg(null);
    const payload = buildPayload();
    if (!payload) return;

    setPreviewing(true);
    try {
      const res = await rolloverApi.preview(payload);
      setPreviewData(res);
      setStep(4);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : 'Unable to generate rollover preview.');
    } finally {
      setPreviewing(false);
    }
  };

  const handleExecute = async () => {
    setErrorMsg(null);
    const payload = buildPayload();
    if (!payload) return;

    setExecuting(true);
    try {
      const res = await rolloverApi.execute({
        ...payload,
        idempotency_key: idempotencyKey,
        copy_teachers: copyTeachers,
      });
      showToast(
        `Academic year rollover completed (${res.promotion_summary.total_processed} students processed).`,
        'success',
      );
      onSuccess();
      onClose();
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : 'Rollover execution failed.');
    } finally {
      setExecuting(false);
    }
  };

  const validateStep1AndNext = () => {
    setErrorMsg(null);
    if (!ACADEMIC_YEAR_RE.test(fromAcademicYear.trim()) || !ACADEMIC_YEAR_RE.test(toAcademicYear.trim())) {
      setErrorMsg('Academic years must follow YYYY-YY format (e.g. 2026-27).');
      return;
    }
    if (fromAcademicYear.trim() === toAcademicYear.trim()) {
      setErrorMsg('Target academic year must differ from source academic year.');
      return;
    }
    if (!FEE_MONTH_REGEX.test(firstBillableMonth)) {
      setErrorMsg('Please select First Billable Month before continuing.');
      return;
    }
    setStep(2);
  };

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title="Year-End Rollover / Promote Wizard"
      subtitle="Safely promote students, map batches, preview carried dues, and execute idempotently"
      maxWidthClass="max-w-4xl"
    >
      <div className="space-y-5">
        {showTip && (
          <div className="rounded-xl border border-brand-200 bg-brand-50/70 px-3.5 py-2 text-xs text-brand-900 flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 min-w-0">
              <HelpCircle className="h-4 w-4 text-brand-600 shrink-0" />
              <p className="truncate sm:whitespace-normal">
                Select batches to roll over, choose Promote/Retain/Graduate/Dropout, and preview before executing.{' '}
                <Link to="/help" onClick={onClose} className="font-semibold underline hover:text-brand-700">
                  Help Guide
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

        {/* Stepper */}
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs font-semibold">
          {[
            { num: 1, label: '1. Academic Year' },
            { num: 2, label: '2. Batch Mapping' },
            { num: 3, label: '3. Student Actions' },
            { num: 4, label: '4. Preview & Execute' },
          ].map((item) => (
            <button
              key={item.num}
              type="button"
              onClick={() => {
                if (item.num < step || (item.num === 4 && previewData)) {
                  setStep(item.num as 1 | 2 | 3 | 4);
                }
              }}
              className={`rounded-xl px-3 py-2 text-center border transition-colors ${
                step === item.num
                  ? 'bg-brand-600 text-white border-brand-600'
                  : step > item.num
                    ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                    : 'bg-slate-50 text-slate-500 border-slate-200'
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>

        {errorMsg && (
          <div
            role="alert"
            className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800 flex items-start gap-2"
          >
            <AlertCircle className="h-4 w-4 shrink-0 mt-0.5 text-rose-600" />
            <span>{errorMsg}</span>
          </div>
        )}

        {/* STEP 1 */}
        {step === 1 && (
          <div className="space-y-4">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div>
                <label htmlFor="ro-from-yr" className="block text-sm font-medium text-slate-700 mb-1">
                  From Academic Year <span className="text-rose-600">*</span>
                </label>
                <input
                  id="ro-from-yr"
                  type="text"
                  placeholder="2026-27"
                  maxLength={7}
                  value={fromAcademicYear}
                  onChange={(e) => setFromAcademicYear(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
                />
              </div>

              <div>
                <label htmlFor="ro-to-yr" className="block text-sm font-medium text-slate-700 mb-1">
                  To Academic Year <span className="text-rose-600">*</span>
                </label>
                <input
                  id="ro-to-yr"
                  type="text"
                  placeholder="2027-28"
                  maxLength={7}
                  value={toAcademicYear}
                  onChange={(e) => setToAcademicYear(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
                />
              </div>

              <div>
                <label htmlFor="ro-first-month" className="block text-sm font-medium text-slate-700 mb-1">
                  First Billable Month <span className="text-rose-600">*</span>
                </label>
                <input
                  id="ro-first-month"
                  type="month"
                  required
                  value={firstBillableMonth}
                  onChange={(e) => setFirstBillableMonth(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
                />
                <p className="text-xs text-slate-500 mt-1">
                  Explicitly choose the first month of the new academic year to bill.
                </p>
              </div>

              <div>
                <label htmlFor="ro-prorata" className="block text-sm font-medium text-slate-700 mb-1">
                  Optional Pro-Rata Amount (₹)
                </label>
                <input
                  id="ro-prorata"
                  type="number"
                  step="0.01"
                  min="0"
                  max="1000000"
                  placeholder="Leave blank if full month"
                  value={proRataAmount}
                  onChange={(e) => setProRataAmount(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
                />
              </div>
            </div>

            <label className="flex items-center gap-2.5 text-sm text-slate-700 cursor-pointer min-h-[44px]">
              <input
                type="checkbox"
                checked={copyTeachers}
                onChange={(e) => setCopyTeachers(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 text-brand-600"
              />
              <span>Copy teacher class assignments to new target batches</span>
            </label>

            <div className="flex justify-end">
              <button
                type="button"
                onClick={validateStep1AndNext}
                className="inline-flex items-center gap-1.5 rounded-xl bg-brand-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700"
              >
                Next: Batch Mapping
                <ArrowRight className="h-4 w-4" />
              </button>
            </div>
          </div>
        )}

        {/* STEP 2 */}
        {step === 2 && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-xs text-slate-600">
                Select which batches to include in this rollover and map each to a target batch for{' '}
                <strong>{toAcademicYear}</strong>.
              </p>
              {batchMappings.length > 0 && (
                <div className="flex items-center gap-2 text-xs">
                  <button
                    type="button"
                    onClick={() => {
                      setBatchMappings((prev) => prev.map((m) => ({ ...m, included: true })));
                      setPreviewData(null);
                    }}
                    className="font-semibold text-brand-600 hover:underline"
                  >
                    Select All
                  </button>
                  <span className="text-slate-300">|</span>
                  <button
                    type="button"
                    onClick={() => {
                      setBatchMappings((prev) => prev.map((m) => ({ ...m, included: false })));
                      setPreviewData(null);
                    }}
                    className="font-semibold text-slate-600 hover:underline"
                  >
                    Clear
                  </button>
                </div>
              )}
            </div>

            {batchMappings.length === 0 ? (
              <p className="text-sm text-slate-500 py-4 text-center">
                No active batches available to roll over.
              </p>
            ) : (
              <div className="space-y-3 max-h-[50vh] overflow-y-auto pr-1">
                {batchMappings.map((m) => (
                  <div
                    key={m.from_batch_id}
                    className={`rounded-xl border p-3.5 space-y-3 transition-colors ${
                      m.included
                        ? 'border-brand-300 bg-brand-50/20'
                        : 'border-slate-200 bg-slate-50/70 opacity-80'
                    }`}
                  >
                    <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
                      <label className="inline-flex items-start gap-2.5 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={m.included}
                          onChange={(e) =>
                            updateBatchMapping(m.from_batch_id, { included: e.target.checked })
                          }
                          className="mt-0.5 h-4 w-4 rounded border-slate-300 text-brand-600"
                        />
                        <div>
                          <p className="text-sm font-semibold text-slate-900">
                            {formatClassLabel(m.from_batch_name, m.from_batch_academic_year)}
                          </p>
                          <p className="text-xs text-slate-500">
                            Include in Rollover • Current default: {formatINR(m.from_fee)}/mo
                          </p>
                        </div>
                      </label>

                      {m.included && (
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => updateBatchMapping(m.from_batch_id, { mode: 'new' })}
                            className={`rounded-lg px-3 min-h-[36px] text-xs font-semibold border ${
                              m.mode === 'new'
                                ? 'bg-brand-600 text-white border-brand-600'
                                : 'bg-white text-slate-700 border-slate-300'
                            }`}
                          >
                            Create New Batch
                          </button>
                          <button
                            type="button"
                            onClick={() => updateBatchMapping(m.from_batch_id, { mode: 'existing' })}
                            className={`rounded-lg px-3 min-h-[36px] text-xs font-semibold border ${
                              m.mode === 'existing'
                                ? 'bg-brand-600 text-white border-brand-600'
                                : 'bg-white text-slate-700 border-slate-300'
                            }`}
                          >
                            Use Existing
                          </button>
                        </div>
                      )}
                    </div>

                    {m.included && (
                      <>
                        {m.mode === 'new' ? (
                          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                            <input
                              type="text"
                              maxLength={120}
                              value={m.new_batch_name}
                              onChange={(e) =>
                                updateBatchMapping(m.from_batch_id, {
                                  new_batch_name: e.target.value,
                                })
                              }
                              placeholder="New Batch Name"
                              className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[42px] text-sm"
                            />
                            <input
                              type="number"
                              step="0.01"
                              min="0.01"
                              max="1000000"
                              value={m.new_default_monthly_fee}
                              onChange={(e) =>
                                updateBatchMapping(m.from_batch_id, {
                                  new_default_monthly_fee: e.target.value,
                                })
                              }
                              placeholder="Default Monthly Fee (₹)"
                              className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[42px] text-sm"
                            />
                          </div>
                        ) : (
                          <select
                            value={m.to_batch_id}
                            onChange={(e) =>
                              updateBatchMapping(m.from_batch_id, { to_batch_id: e.target.value })
                            }
                            className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[42px] text-sm"
                          >
                            <option value="">Select target batch...</option>
                            {batches.map((b) => (
                              <option key={b.id} value={b.id}>
                                {formatClassLabel(b.batch_name, b.batch_academic_year ?? b.academic_year)} ({formatINR(b.default_monthly_fee)}/mo)
                              </option>
                            ))}
                          </select>
                        )}

                        <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={m.archive_source_batch}
                            onChange={(e) =>
                              updateBatchMapping(m.from_batch_id, {
                                archive_source_batch: e.target.checked,
                              })
                            }
                            className="h-4 w-4 rounded border-slate-300 text-brand-600"
                          />
                          Archive source batch ({m.from_batch_name}) after rollover
                        </label>
                      </>
                    )}
                  </div>
                ))}
              </div>
            )}

            <div className="flex justify-between gap-2">
              <button
                type="button"
                onClick={() => setStep(1)}
                className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-semibold text-slate-700"
              >
                Back
              </button>
              <button
                type="button"
                onClick={() => {
                  if (!batchMappings.some((m) => m.included)) {
                    setErrorMsg('Please select at least one batch to include in the rollover.');
                    return;
                  }
                  setErrorMsg(null);
                  setStep(3);
                }}
                className="inline-flex items-center gap-1.5 rounded-xl bg-brand-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700"
              >
                Next: Student Actions
                <ArrowRight className="h-4 w-4" />
              </button>
            </div>
          </div>
        )}

        {/* STEP 3 */}
        {step === 3 && (() => {
          const includedIds = new Set(
            batchMappings.filter((m) => m.included).map((m) => m.from_batch_id),
          );
          const visibleStudents = studentActions.filter((s) => includedIds.has(s.batch_id));
          return (
          <div className="space-y-4">
            {studentsLoading ? (
              <LoadingSkeleton rows={5} cards={0} />
            ) : visibleStudents.length === 0 ? (
              <p className="text-sm text-slate-500 py-4 text-center">
                No active students found in the selected batch(es).
              </p>
            ) : (
              <div className="max-h-[50vh] overflow-y-auto space-y-2.5 pr-1">
                {visibleStudents.map((s) => {
                  const isExiting = s.action === 'graduate' || s.action === 'dropout';
                  return (
                    <div
                      key={s.student_id}
                      className="rounded-xl border border-slate-200 bg-white p-3 grid grid-cols-1 md:grid-cols-12 gap-2.5 items-center"
                    >
                      <div className="md:col-span-4 min-w-0">
                        <p className="text-sm font-semibold text-slate-900 truncate">
                          {s.full_name}
                        </p>
                        <p className="text-xs text-slate-500 truncate">
                          {s.student_code} • {s.batch_name} ({formatINR(s.current_fee)})
                        </p>
                      </div>

                      <div className="md:col-span-3">
                        <select
                          aria-label={`Action for ${s.full_name}`}
                          value={s.action}
                          onChange={(e) =>
                            updateStudentAction(s.student_id, {
                              action: e.target.value as RolloverStudentActionType,
                            })
                          }
                          className="w-full rounded-lg border border-slate-300 bg-white px-2.5 min-h-[40px] text-xs font-semibold"
                        >
                          <option value="promote">Promote</option>
                          <option value="retain">Retain</option>
                          <option value="graduate">Graduate</option>
                          <option value="dropout">Dropout</option>
                        </select>
                      </div>

                      <div className="md:col-span-2">
                        <input
                          type="number"
                          step="0.01"
                          min="0.01"
                          max="1000000"
                          disabled={isExiting}
                          aria-label={`New monthly fee for ${s.full_name}`}
                          value={isExiting ? '' : s.new_monthly_fee_amount}
                          onChange={(e) =>
                            updateStudentAction(s.student_id, {
                              new_monthly_fee_amount: e.target.value,
                            })
                          }
                          placeholder={isExiting ? 'N/A' : 'New Fee (₹)'}
                          className="w-full rounded-lg border border-slate-300 px-2.5 min-h-[40px] text-xs disabled:bg-slate-100"
                        />
                      </div>

                      <div className="md:col-span-3">
                        <input
                          type="text"
                          maxLength={255}
                          aria-label={`Reason for ${s.full_name}`}
                          value={s.reason}
                          onChange={(e) =>
                            updateStudentAction(s.student_id, { reason: e.target.value })
                          }
                          placeholder="Reason (optional)"
                          className="w-full rounded-lg border border-slate-300 px-2.5 min-h-[40px] text-xs"
                        />
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            <div className="flex flex-wrap justify-between gap-2">
              <button
                type="button"
                onClick={() => setStep(2)}
                className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-semibold text-slate-700"
              >
                Back
              </button>
              <button
                type="button"
                disabled={previewing || studentsLoading}
                onClick={() => void handleRunPreview()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-brand-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
              >
                <Eye className="h-4 w-4" />
                {previewing ? 'Generating Preview...' : 'Preview Rollover'}
              </button>
            </div>
          </div>
          );
        })()}

        {/* STEP 4: PREVIEW & EXECUTE */}
        {step === 4 && previewData && (
          <div className="space-y-4">
            <div className="rounded-xl border border-emerald-200 bg-emerald-50/70 p-3.5 flex items-start gap-2.5 text-xs text-emerald-900">
              <CheckCircle2 className="h-4 w-4 text-emerald-600 shrink-0 mt-0.5" />
              <div>
                <p className="font-semibold">
                  Dry-Run Preview: {previewData.from_academic_year} → {previewData.to_academic_year}
                </p>
                <p>
                  First Billable Month: {formatFeeMonth(previewData.first_billable_month)} • No
                  database changes have been applied yet.
                </p>
              </div>
            </div>

            {/* Summary Counts */}
            <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5 text-center">
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-2.5">
                <p className="text-[11px] text-slate-500 uppercase">Total</p>
                <p className="text-lg font-bold text-slate-900">
                  {previewData.summary.total_students}
                </p>
              </div>
              <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-2.5">
                <p className="text-[11px] text-emerald-700 uppercase">Promote</p>
                <p className="text-lg font-bold text-emerald-800">
                  {previewData.summary.promote_count}
                </p>
              </div>
              <div className="rounded-xl border border-amber-200 bg-amber-50 p-2.5">
                <p className="text-[11px] text-amber-700 uppercase">Retain</p>
                <p className="text-lg font-bold text-amber-800">
                  {previewData.summary.retain_count}
                </p>
              </div>
              <div className="rounded-xl border border-indigo-200 bg-indigo-50 p-2.5">
                <p className="text-[11px] text-indigo-700 uppercase">Graduate</p>
                <p className="text-lg font-bold text-indigo-800">
                  {previewData.summary.graduate_count}
                </p>
              </div>
              <div className="rounded-xl border border-rose-200 bg-rose-50 p-2.5">
                <p className="text-[11px] text-rose-700 uppercase">Dropout</p>
                <p className="text-lg font-bold text-rose-800">
                  {previewData.summary.dropout_count}
                </p>
              </div>
            </div>

            {previewData.fee_changes.length > 0 && (
              <div className="rounded-xl border border-slate-200 p-3 space-y-1.5">
                <p className="text-xs font-semibold text-slate-700">
                  Fee Changes ({previewData.fee_changes.length})
                </p>
                <div className="max-h-32 overflow-y-auto divide-y divide-slate-100 text-xs">
                  {previewData.fee_changes.map((fc) => (
                    <div key={fc.student_id} className="py-1.5 flex justify-between gap-2">
                      <span className="font-medium text-slate-800">
                        {fc.full_name} ({fc.student_code})
                      </span>
                      <span className="font-mono text-slate-700">
                        {formatINR(fc.from_fee)} →{' '}
                        {fc.to_fee !== null ? formatINR(fc.to_fee) : fc.action}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {previewData.carried_unpaid_balances.length > 0 && (
              <div className="rounded-xl border border-amber-200 bg-amber-50/50 p-3 space-y-1.5">
                <p className="text-xs font-semibold text-amber-900">
                  Carried Unpaid Balances ({previewData.carried_unpaid_balances.length})
                </p>
                <div className="max-h-32 overflow-y-auto divide-y divide-amber-100 text-xs">
                  {previewData.carried_unpaid_balances.map((ub) => (
                    <div key={ub.student_id} className="py-1.5 flex justify-between gap-2">
                      <span className="text-slate-800">
                        {ub.full_name} ({ub.overdue_months.join(', ')})
                      </span>
                      <span className="font-bold text-rose-700">
                        {formatINR(ub.unpaid_amount)}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {previewData.batches_to_archive.length > 0 && (
              <p className="text-xs text-slate-600">
                <strong>Batches to archive:</strong>{' '}
                {previewData.batches_to_archive.map((b) => b.batch_name).join(', ')}
              </p>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-200">
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setStep(3)}
                  className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-semibold text-slate-700"
                >
                  Back
                </button>
                <button
                  type="button"
                  disabled={previewing}
                  onClick={() => void handleRunPreview()}
                  className="inline-flex items-center gap-1 rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-xs font-semibold text-slate-700"
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                  Refresh Preview
                </button>
              </div>

              <button
                type="button"
                disabled={executing}
                onClick={() => void handleExecute()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-emerald-700 disabled:opacity-60"
              >
                <Play className="h-4 w-4" />
                {executing ? 'Executing Rollover...' : 'Confirm & Execute'}
              </button>
            </div>
          </div>
        )}
      </div>
    </Modal>
  );
}
