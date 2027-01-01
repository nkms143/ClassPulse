import React, { useCallback, useEffect, useState } from 'react';
import {
  Edit3,
  Eye,
  MessageCircle,
  Plus,
  Search,
  UserCheck,
  UserMinus,
  Users,
} from 'lucide-react';
import { ApiError } from '../api/client';
import { batchesApi, feeHeadsApi, studentFeeOverridesApi, studentsApi } from '../api/endpoints';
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
import type {
  BatchItem,
  BulkWhatsAppConsentResponse,
  FeeHead,
  StudentDetail,
  StudentFeeHistoryItem,
  StudentItem,
  StudentStatus,
  UpdateStudentRequest,
  WhatsAppOptInSource,
} from '../types/api';
import { formatClassLabel } from '../utils/academicYear';
import { formatDisplayDate, formatFeeMonth } from '../utils/dateFormat';
import { getApiErrorMessage } from '../utils/errors';
import {
  currentMonthIST,
  formatDateTimeIST,
  formatINR,
  formatWhatsAppDisplay,
  isValidIndianPhone,
  normalizeIndianPhone,
  todayIST,
  YMD_REGEX,
} from '../utils/format';
import { getTerms } from '../utils/terminology';

const CONSENT_SOURCE_OPTIONS: Array<{ value: WhatsAppOptInSource; label: string }> = [
  { value: 'admission_form', label: 'Admission Form' },
  { value: 'paper_form', label: 'Paper Form' },
  { value: 'whatsapp_reply', label: 'WhatsApp Reply' },
  { value: 'verbal_office', label: 'Verbal (Office)' },
];

function renderConsentBadge(s: StudentItem) {
  if (s.whatsapp_opt_in) {
    return (
      <span className="inline-flex items-center rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-emerald-700">
        WA Opted In
      </span>
    );
  }
  if (s.whatsapp_opt_out_reason === 'PROVIDER_OPTOUT') {
    return (
      <span className="inline-flex items-center rounded-full border border-rose-200 bg-rose-50 px-2 py-0.5 text-[10px] font-semibold text-rose-700">
        WA Provider Opt-Out
      </span>
    );
  }
  if (s.whatsapp_opt_out_reason === 'NUMBER_CHANGED') {
    return (
      <span className="inline-flex items-center rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[10px] font-semibold text-amber-800">
        WA Reset (Number Changed)
      </span>
    );
  }
  if (s.whatsapp_opt_out_reason === 'MANUAL_OPTOUT') {
    return (
      <span className="inline-flex items-center rounded-full border border-slate-200 bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-slate-600">
        WA Opted Out
      </span>
    );
  }
  return (
    <span className="inline-flex items-center rounded-full border border-slate-200 bg-white px-2 py-0.5 text-[10px] font-medium text-slate-500">
      No WA Consent
    </span>
  );
}

export function StudentsPage() {
  const { user, hasRole } = useAuth();
  const { showToast } = useToast();
  const canEdit = hasRole('admin', 'operator');
  const isAdmin = hasRole('admin');
  const isSchoolMode = user?.institute_type === 'school';
  const terms = getTerms(user?.institute_type);

  const [batches, setBatches] = useState<BatchItem[]>([]);
  const [monthlyOptInHeads, setMonthlyOptInHeads] = useState<FeeHead[]>([]);
  const [optInSelections, setOptInSelections] = useState<
    Record<string, { checked: boolean; amount: string }>
  >({});
  const [students, setStudents] = useState<StudentItem[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [batchFilter, setBatchFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState<'' | StudentStatus>('Active');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);

  // Create/Edit modal
  const [formModalOpen, setFormModalOpen] = useState(false);
  const [editingStudent, setEditingStudent] = useState<StudentItem | null>(null);
  const [fullName, setFullName] = useState('');
  const [parentName, setParentName] = useState('');
  const [parentWhatsapp, setParentWhatsapp] = useState('');
  const [batchId, setBatchId] = useState('');
  const [monthlyFee, setMonthlyFee] = useState('');
  const [feeOverridden, setFeeOverridden] = useState(false);
  const [billingCycleDay, setBillingCycleDay] = useState('5');
  const [dateOfBirth, setDateOfBirth] = useState('');
  const [enrollmentDate, setEnrollmentDate] = useState(todayIST());
  const [status, setStatus] = useState<StudentStatus>('Active');
  const [waOptIn, setWaOptIn] = useState(false);
  const [waOptInSource, setWaOptInSource] = useState<WhatsAppOptInSource>('admission_form');
  const [waOptInNote, setWaOptInNote] = useState('');
  const [waConfirmOverrideProvider, setWaConfirmOverrideProvider] = useState(false);
  const [formSubmitting, setFormSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  // Bulk WhatsApp Consent modal (API-077, admin only)
  const [bulkConsentOpen, setBulkConsentOpen] = useState(false);
  const [bulkConsentBatchId, setBulkConsentBatchId] = useState('');
  const [bulkConsentSource, setBulkConsentSource] =
    useState<WhatsAppOptInSource>('admission_form');
  const [bulkConsentNote, setBulkConsentNote] = useState('');
  const [bulkConsentConfirmed, setBulkConsentConfirmed] = useState(false);
  const [bulkConsentSubmitting, setBulkConsentSubmitting] = useState(false);
  const [bulkConsentError, setBulkConsentError] = useState<string | null>(null);
  const [bulkConsentResult, setBulkConsentResult] =
    useState<BulkWhatsAppConsentResponse | null>(null);

  // Detail modal
  const [detailStudent, setDetailStudent] = useState<StudentDetail | null>(null);
  const [detailFeeHistory, setDetailFeeHistory] = useState<StudentFeeHistoryItem[]>([]);
  const [detailLoading, setDetailLoading] = useState(false);

  // Deactivate/Reactivate confirmation
  const [toggleTarget, setToggleTarget] = useState<StudentItem | null>(null);
  const [toggleSubmitting, setToggleSubmitting] = useState(false);

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(search.trim());
      setPage(1);
    }, 300);
    return () => clearTimeout(timer);
  }, [search]);

  const loadBatches = useCallback(async () => {
    try {
      const res = await batchesApi.list();
      setBatches(res.items);
    } catch {
      // Non-fatal if students still load
    }
  }, []);

  const loadStudents = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await studentsApi.list({
        batch_id: batchFilter || undefined,
        status: statusFilter || undefined,
        search: debouncedSearch || undefined,
        page,
        page_size: 20,
      });
      setStudents(res.items);
      setTotal(res.total);
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }, [batchFilter, statusFilter, debouncedSearch, page]);

  useEffect(() => {
    void loadBatches();
  }, [loadBatches]);

  useEffect(() => {
    void loadStudents();
  }, [loadStudents]);

  const activeBatches = batches.filter((b) => b.is_active);

  const openCreateModal = () => {
    const defaultBatch = activeBatches[0];
    setEditingStudent(null);
    setFullName('');
    setParentName('');
    setParentWhatsapp('');
    setBatchId(defaultBatch?.id ?? '');
    setMonthlyFee(
      defaultBatch?.default_monthly_fee != null ? String(defaultBatch.default_monthly_fee) : '',
    );
    setFeeOverridden(false);
    setBillingCycleDay('5');
    setDateOfBirth('');
    setEnrollmentDate(todayIST());
    setStatus('Active');
    setWaOptIn(false);
    setWaOptInSource('admission_form');
    setWaOptInNote('');
    setWaConfirmOverrideProvider(false);
    setFormError(null);
    setOptInSelections({});
    if (isSchoolMode && isAdmin) {
      feeHeadsApi
        .list({ is_active: true })
        .then((res) => {
          const optIn = res.items.filter((h) => !h.is_system_default);
          setMonthlyOptInHeads(optIn);
          const init: Record<string, { checked: boolean; amount: string }> = {};
          for (const h of optIn) {
            init[h.id] = { checked: false, amount: String(h.default_amount) };
          }
          setOptInSelections(init);
        })
        .catch(() => setMonthlyOptInHeads([]));
    } else {
      setMonthlyOptInHeads([]);
    }
    setFormModalOpen(true);
  };

  const openEditModal = (student: StudentItem) => {
    setEditingStudent(student);
    setFullName(student.full_name);
    setParentName(student.parent_name);
    setParentWhatsapp(student.parent_whatsapp);
    setBatchId(student.batch_id);
    setMonthlyFee(String(student.monthly_fee_amount));
    setFeeOverridden(true);
    setBillingCycleDay(String(student.billing_cycle_day));
    setDateOfBirth(student.date_of_birth ?? '');
    setEnrollmentDate(student.enrollment_date);
    setStatus(student.status);
    setWaOptIn(Boolean(student.whatsapp_opt_in));
    setWaOptInSource(student.whatsapp_opt_in_source ?? 'admission_form');
    setWaOptInNote(student.whatsapp_opt_in_note ?? '');
    setWaConfirmOverrideProvider(false);
    setFormError(null);
    setFormModalOpen(true);
  };

  const handleBatchChange = (nextBatchId: string) => {
    setBatchId(nextBatchId);
    const chosen = batches.find((b) => b.id === nextBatchId);
    if (chosen && chosen.default_monthly_fee != null && !feeOverridden) {
      setMonthlyFee(String(chosen.default_monthly_fee));
    }
  };

  const handleFormSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedName = fullName.trim();
    const trimmedParent = parentName.trim();
    const normalizedPhone = normalizeIndianPhone(parentWhatsapp);
    const feeNum = Number(monthlyFee);
    const cycleNum = Number(billingCycleDay);

    if (trimmedName.length < 2 || trimmedName.length > 120) {
      setFormError('Student Full Name must be between 2 and 120 characters.');
      return;
    }
    if (trimmedParent.length < 2 || trimmedParent.length > 120) {
      setFormError('Parent Name must be between 2 and 120 characters.');
      return;
    }
    if (!isValidIndianPhone(parentWhatsapp)) {
      setFormError(
        'Parent WhatsApp Number must normalize to a valid 10-digit Indian mobile number.',
      );
      return;
    }
    if (!batchId) {
      setFormError('Please select an active batch.');
      return;
    }
    if (isSchoolMode) {
      if (monthlyFee.trim() === '' || isNaN(feeNum) || !Number.isFinite(feeNum) || feeNum < 0 || feeNum > 1000000) {
        setFormError('Monthly Fee Amount must be between ₹0 and ₹10,00,000.');
        return;
      }
    } else if (monthlyFee.trim() === '' || isNaN(feeNum) || !Number.isFinite(feeNum) || feeNum <= 0) {
      setFormError('Monthly fee must be greater than 0 in tuition mode');
      return;
    } else if (feeNum > 1000000) {
      setFormError('Monthly Fee Amount must be at most ₹10,00,000.');
      return;
    }
    if (!Number.isInteger(cycleNum) || cycleNum < 1 || cycleNum > 31) {
      setFormError('Billing Cycle Day must be an integer between 1 and 31.');
      return;
    }
    if (!YMD_REGEX.test(enrollmentDate)) {
      setFormError('Enrollment Date must be a valid YYYY-MM-DD date.');
      return;
    }
    const cleanDob = dateOfBirth.trim();
    if (cleanDob && !YMD_REGEX.test(cleanDob)) {
      setFormError('Date of Birth must be a valid YYYY-MM-DD date.');
      return;
    }
    const cleanWaNote = waOptInNote.trim();
    if (waOptIn && waOptInSource === 'verbal_office' && !cleanWaNote) {
      setFormError('A consent note is required when consent source is Verbal (Office).');
      return;
    }
    if (cleanWaNote.length > 200) {
      setFormError('WhatsApp consent note cannot exceed 200 characters.');
      return;
    }
    const isReenablingProviderOptout =
      Boolean(editingStudent) &&
      !editingStudent!.whatsapp_opt_in &&
      editingStudent!.whatsapp_opt_out_reason === 'PROVIDER_OPTOUT' &&
      waOptIn;
    if (isReenablingProviderOptout) {
      if (!isAdmin) {
        setFormError('Only admin can override a PROVIDER_OPTOUT status.');
        return;
      }
      if (!waConfirmOverrideProvider) {
        setFormError('Please confirm the explicit override checkbox to re-enable after PROVIDER_OPTOUT.');
        return;
      }
    }

    setFormSubmitting(true);
    setFormError(null);
    try {
      if (editingStudent) {
        const updatePayload: UpdateStudentRequest = {
          full_name: trimmedName,
          parent_name: trimmedParent,
          parent_whatsapp: normalizedPhone,
          batch_id: batchId,
          monthly_fee_amount: Number(feeNum.toFixed(2)),
          billing_cycle_day: cycleNum,
          date_of_birth: cleanDob || null,
          enrollment_date: enrollmentDate,
          status,
        };
        const optInChanged = waOptIn !== Boolean(editingStudent.whatsapp_opt_in);
        const sourceChanged =
          waOptIn && waOptInSource !== (editingStudent.whatsapp_opt_in_source ?? null);
        const noteChanged =
          waOptIn && (cleanWaNote || null) !== (editingStudent.whatsapp_opt_in_note ?? null);
        if (optInChanged) {
          updatePayload.whatsapp_opt_in = waOptIn;
        }
        if (optInChanged && waOptIn) {
          updatePayload.whatsapp_opt_in_source = waOptInSource;
          updatePayload.whatsapp_opt_in_note = cleanWaNote || null;
        } else if (sourceChanged || noteChanged) {
          updatePayload.whatsapp_opt_in_source = waOptInSource;
          updatePayload.whatsapp_opt_in_note = cleanWaNote || null;
        }
        if (isReenablingProviderOptout && waConfirmOverrideProvider) {
          updatePayload.confirm_override_provider_optout = true;
        }
        await studentsApi.update(editingStudent.id, updatePayload);
        showToast('Student profile updated.', 'success');
      } else {
        const created = await studentsApi.create({
          full_name: trimmedName,
          parent_name: trimmedParent,
          parent_whatsapp: normalizedPhone,
          batch_id: batchId,
          monthly_fee_amount: Number(feeNum.toFixed(2)),
          billing_cycle_day: cycleNum,
          ...(cleanDob ? { date_of_birth: cleanDob } : {}),
          enrollment_date: enrollmentDate,
          status,
          whatsapp_opt_in: waOptIn,
          ...(waOptIn
            ? {
                whatsapp_opt_in_source: waOptInSource,
                ...(cleanWaNote ? { whatsapp_opt_in_note: cleanWaNote } : {}),
              }
            : {}),
        });
        if (isSchoolMode && isAdmin) {
          const enrollmentMonth = enrollmentDate.slice(0, 7);
          const currentISTMonth = currentMonthIST();
          const effectiveMonth =
            enrollmentMonth > currentISTMonth ? enrollmentMonth : currentISTMonth;
          const effectiveFrom = `${effectiveMonth}-01`;
          const checkedEntries = monthlyOptInHeads.filter(
            (h) => optInSelections[h.id]?.checked,
          );
          for (const h of checkedEntries) {
            const rawAmt = Number(optInSelections[h.id]?.amount);
            const finalAmt =
              Number.isFinite(rawAmt) && rawAmt > 0 ? Number(rawAmt.toFixed(2)) : h.default_amount;
            await studentFeeOverridesApi
              .create({
                student_id: created.id,
                fee_head_id: h.id,
                is_enrolled: true,
                amount: finalAmt,
                effective_from: effectiveFrom,
              })
              .catch((overrideErr) => {
                const reason = getApiErrorMessage(overrideErr, {
                  path: '/api/v1/student-fee-overrides',
                  fallback: `failed to enroll in ${h.head_name}.`,
                });
                showToast(
                  `Student created, but ${h.head_name} override failed: ${reason}`,
                  'error',
                );
              });
          }
        }
        showToast(`Student ${created.student_code} registered.`, 'success');
      }
      setFormModalOpen(false);
      await loadStudents();
    } catch (err) {
      if (err instanceof ApiError) {
        setFormError(err.message);
      } else {
        setFormError('Failed to save student record.');
      }
    } finally {
      setFormSubmitting(false);
    }
  };

  const openDetailModal = async (studentId: string) => {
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
      showToast(err instanceof ApiError ? err.message : 'Unable to load student details.', 'error');
    } finally {
      setDetailLoading(false);
    }
  };

  const handleConfirmToggleStatus = async () => {
    if (!toggleTarget) return;
    const nextStatus: StudentStatus = toggleTarget.status === 'Active' ? 'Inactive' : 'Active';
    setToggleSubmitting(true);
    try {
      await studentsApi.update(toggleTarget.id, { status: nextStatus });
      showToast(
        `${toggleTarget.full_name} marked as ${nextStatus}.`,
        'success',
      );
      setToggleTarget(null);
      await loadStudents();
    } catch (err) {
      showToast(err instanceof ApiError ? err.message : 'Failed to update status.', 'error');
    } finally {
      setToggleSubmitting(false);
    }
  };

  const selectedBatchDefaultFee = batches.find((b) => b.id === batchId)?.default_monthly_fee;

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Students Directory</h1>
          <p className="text-sm text-slate-600 mt-0.5">
            Manage enrollments, single active batch assignments, fee overrides, and parent contacts
          </p>
        </div>

        {canEdit && (
          <div className="flex flex-wrap items-center gap-2 self-start sm:self-auto">
            {isAdmin && (
              <button
                type="button"
                onClick={() => {
                  setBulkConsentBatchId(batchFilter || activeBatches[0]?.id || '');
                  setBulkConsentSource('admission_form');
                  setBulkConsentNote('');
                  setBulkConsentConfirmed(false);
                  setBulkConsentError(null);
                  setBulkConsentResult(null);
                  setBulkConsentOpen(true);
                }}
                className="inline-flex items-center justify-center gap-2 rounded-xl border border-emerald-300 bg-emerald-50 px-4 min-h-[44px] text-sm font-semibold text-emerald-800 hover:bg-emerald-100 transition-colors"
              >
                <MessageCircle className="h-4 w-4" />
                Bulk WhatsApp Consent
              </button>
            )}
            <button
              type="button"
              onClick={openCreateModal}
              className="inline-flex items-center justify-center gap-2 rounded-xl bg-brand-600 px-4 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 transition-colors"
            >
              <Plus className="h-4 w-4" />
              Add Student
            </button>
          </div>
        )}
      </div>

      {/* Filters */}
      <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm grid grid-cols-1 md:grid-cols-3 gap-3">
        <div className="relative">
          <Search className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search ID, Student, Parent, or 10-digit Phone..."
            aria-label="Search students"
            className="w-full rounded-xl border border-slate-300 pl-10 pr-3.5 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
          />
        </div>

        <select
          aria-label={`Filter by ${terms.batch}`}
          value={batchFilter}
          onChange={(e) => {
            setBatchFilter(e.target.value);
            setPage(1);
          }}
          className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
        >
          <option value="">All Active {terms.batches}</option>
          {activeBatches.map((b) => (
            <option key={b.id} value={b.id}>
              {formatClassLabel(b.batch_name, b.batch_academic_year ?? b.academic_year)}
            </option>
          ))}
        </select>

        <select
          aria-label="Filter by status"
          value={statusFilter}
          onChange={(e) => {
            setStatusFilter(e.target.value as '' | StudentStatus);
            setPage(1);
          }}
          className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
        >
          <option value="">All Statuses</option>
          <option value="Active">Active</option>
          <option value="Inactive">Inactive</option>
        </select>
      </div>

      {loading && <LoadingSkeleton rows={6} cards={0} />}
      {!loading && error != null && (
        <ErrorBanner error={error} title="Unable to load students" onRetry={loadStudents} />
      )}

      {!loading && !error && (
        <>
          {students.length === 0 ? (
            <EmptyState
              icon={Users}
              title="No students found"
              description={
                debouncedSearch || batchFilter || statusFilter
                  ? 'No students matched your current search or filters.'
                  : 'Get started by enrolling your first student into an active batch.'
              }
              actionLabel={canEdit && !debouncedSearch && !batchFilter && !statusFilter ? 'Add Student' : 'Clear Filters'}
              onAction={() => {
                if (canEdit && !debouncedSearch && !batchFilter && statusFilter === 'Active') {
                  openCreateModal();
                } else {
                  setSearch('');
                  setDebouncedSearch('');
                  setBatchFilter('');
                  setStatusFilter('Active');
                  setPage(1);
                }
              }}
            />
          ) : (
            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
              {/* Desktop Table */}
              <div className="hidden lg:block overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                    <tr>
                      <th className="py-2.5 pr-3">Student</th>
                      <th className="py-2.5 px-3">Parent &amp; WhatsApp</th>
                      <th className="py-2.5 px-3">Batch</th>
                      <th className="py-2.5 px-3 text-right">Monthly Fee</th>
                      <th className="py-2.5 px-3">Cycle Day</th>
                      <th className="py-2.5 px-3">Status</th>
                      <th className="py-2.5 pl-3 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {students.map((s) => (
                      <tr key={s.id} className="hover:bg-slate-50/70">
                        <td className="py-3 pr-3">
                          <p className="font-semibold text-slate-900">{s.full_name}</p>
                          <p className="text-xs text-slate-500">
                            <span className="font-mono">{s.student_code}</span> • Enrolled{' '}
                            {formatDisplayDate(s.enrollment_date)}
                          </p>
                        </td>
                        <td className="py-3 px-3">
                          <p className="text-slate-800">{s.parent_name}</p>
                          <p className="text-xs font-mono text-slate-500">
                            {formatWhatsAppDisplay(s.parent_whatsapp)}
                          </p>
                          <div className="mt-1">{renderConsentBadge(s)}</div>
                        </td>
                        <td className="py-3 px-3 text-slate-700">
                          {formatClassLabel(s.batch_name, s.batch_academic_year)}
                        </td>
                        <td className="py-3 px-3 text-right font-semibold text-slate-900">
                          {formatINR(s.monthly_fee_amount)}
                        </td>
                        <td className="py-3 px-3 text-slate-600">Day {s.billing_cycle_day}</td>
                        <td className="py-3 px-3">
                          <StatusBadge value={s.status} />
                        </td>
                        <td className="py-3 pl-3 text-right">
                          <div className="inline-flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => void openDetailModal(s.id)}
                              title="View Details"
                              className="inline-flex items-center justify-center rounded-lg border border-slate-200 bg-white px-2.5 min-h-[38px] text-xs font-medium text-slate-700 hover:bg-slate-100"
                            >
                              <Eye className="h-4 w-4" />
                            </button>
                            {canEdit && (
                              <>
                                <button
                                  type="button"
                                  onClick={() => openEditModal(s)}
                                  title="Edit Student"
                                  className="inline-flex items-center justify-center rounded-lg border border-slate-200 bg-white px-2.5 min-h-[38px] text-xs font-medium text-slate-700 hover:bg-slate-100"
                                >
                                  <Edit3 className="h-4 w-4" />
                                </button>
                                <button
                                  type="button"
                                  onClick={() => setToggleTarget(s)}
                                  title={s.status === 'Active' ? 'Deactivate' : 'Reactivate'}
                                  className={`inline-flex items-center justify-center rounded-lg border px-2.5 min-h-[38px] text-xs font-medium ${
                                    s.status === 'Active'
                                      ? 'border-rose-200 text-rose-700 hover:bg-rose-50'
                                      : 'border-emerald-200 text-emerald-700 hover:bg-emerald-50'
                                  }`}
                                >
                                  {s.status === 'Active' ? (
                                    <UserMinus className="h-4 w-4" />
                                  ) : (
                                    <UserCheck className="h-4 w-4" />
                                  )}
                                </button>
                              </>
                            )}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* Mobile / Tablet Cards */}
              <div className="lg:hidden space-y-3">
                {students.map((s) => (
                  <div
                    key={s.id}
                    className="rounded-xl border border-slate-200 p-4 space-y-3"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <p className="font-semibold text-slate-900 truncate">{s.full_name}</p>
                        <p className="text-xs text-slate-500">
                          <span className="font-mono">{s.student_code}</span> • Enrolled{' '}
                          {formatDisplayDate(s.enrollment_date)}
                        </p>
                      </div>
                      <StatusBadge value={s.status} />
                    </div>

                    <div className="grid grid-cols-2 gap-2 text-xs bg-slate-50 rounded-lg p-2.5">
                      <div>
                        <span className="text-slate-400">Batch: </span>
                        <span className="font-medium text-slate-800">
                          {formatClassLabel(s.batch_name, s.batch_academic_year)}
                        </span>
                      </div>
                      <div>
                        <span className="text-slate-400">Fee: </span>
                        <span className="font-semibold text-slate-900">
                          {formatINR(s.monthly_fee_amount)}
                        </span>
                      </div>
                      <div>
                        <span className="text-slate-400">Parent: </span>
                        <span className="text-slate-800">{s.parent_name}</span>
                      </div>
                      <div>
                        <span className="text-slate-400">WhatsApp: </span>
                        <span className="font-mono text-slate-800">
                          {formatWhatsAppDisplay(s.parent_whatsapp)}
                        </span>
                      </div>
                      <div className="col-span-2 pt-0.5">{renderConsentBadge(s)}</div>
                    </div>

                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        onClick={() => void openDetailModal(s.id)}
                        className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-xs font-semibold text-slate-700"
                      >
                        <Eye className="h-4 w-4" />
                        View
                      </button>
                      {canEdit && (
                        <>
                          <button
                            type="button"
                            onClick={() => openEditModal(s)}
                            className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-xs font-semibold text-slate-700"
                          >
                            <Edit3 className="h-4 w-4" />
                            Edit
                          </button>
                          <button
                            type="button"
                            onClick={() => setToggleTarget(s)}
                            className={`flex-1 inline-flex items-center justify-center gap-1.5 rounded-xl border px-3 min-h-[44px] text-xs font-semibold ${
                              s.status === 'Active'
                                ? 'border-rose-200 bg-rose-50 text-rose-700'
                                : 'border-emerald-200 bg-emerald-50 text-emerald-700'
                            }`}
                          >
                            {s.status === 'Active' ? 'Deactivate' : 'Activate'}
                          </button>
                        </>
                      )}
                    </div>
                  </div>
                ))}
              </div>

              <PaginationBar
                page={page}
                pageSize={20}
                total={total}
                onPageChange={setPage}
              />
            </div>
          )}
        </>
      )}

      {/* Create / Edit Modal */}
      <Modal
        isOpen={formModalOpen}
        onClose={() => setFormModalOpen(false)}
        title={editingStudent ? 'Edit Student Profile' : 'Enroll New Student'}
        subtitle={editingStudent ? `Student ID: ${editingStudent.student_code}` : 'Auto-generates unique Student ID upon creation'}
      >
        <form onSubmit={handleFormSubmit} className="space-y-4">
          {formError && (
            <div
              role="alert"
              className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800"
            >
              {formError}
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label htmlFor="st-name" className="block text-sm font-medium text-slate-700 mb-1">
                Student Full Name <span className="text-rose-600">*</span>
              </label>
              <input
                id="st-name"
                type="text"
                required
                minLength={2}
                maxLength={120}
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
              />
            </div>

            <div>
              <label htmlFor="st-parent" className="block text-sm font-medium text-slate-700 mb-1">
                Parent Name <span className="text-rose-600">*</span>
              </label>
              <input
                id="st-parent"
                type="text"
                required
                minLength={2}
                maxLength={120}
                value={parentName}
                onChange={(e) => setParentName(e.target.value)}
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label htmlFor="st-phone" className="block text-sm font-medium text-slate-700 mb-1">
                Parent WhatsApp (10 digits) <span className="text-rose-600">*</span>
              </label>
              <input
                id="st-phone"
                type="tel"
                required
                maxLength={20}
                placeholder="9876543210 or +91 98765 43210"
                value={parentWhatsapp}
                onChange={(e) => setParentWhatsapp(e.target.value)}
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm font-mono"
              />
              {parentWhatsapp.trim().length > 0 && (
                <p
                  className={`text-xs mt-1 ${
                    isValidIndianPhone(parentWhatsapp) ? 'text-emerald-700' : 'text-amber-700'
                  }`}
                >
                  Normalized: +91 {normalizeIndianPhone(parentWhatsapp)}
                </p>
              )}
              {editingStudent &&
                editingStudent.whatsapp_opt_in &&
                isValidIndianPhone(parentWhatsapp) &&
                normalizeIndianPhone(parentWhatsapp) !==
                  normalizeIndianPhone(editingStudent.parent_whatsapp) && (
                  <p className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-2.5 py-1.5 mt-1.5">
                    Changing the WhatsApp number will reset consent to <strong>NUMBER_CHANGED</strong>. Consent must be re-confirmed for the new number.
                  </p>
                )}
            </div>

            <div>
              <label htmlFor="st-batch" className="block text-sm font-medium text-slate-700 mb-1">
                Active {terms.batch} <span className="text-rose-600">*</span>
              </label>
              <select
                id="st-batch"
                required
                value={batchId}
                onChange={(e) => handleBatchChange(e.target.value)}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
              >
                <option value="" disabled>
                  Select {terms.batch}
                </option>
                {activeBatches.map((b) => (
                  <option key={b.id} value={b.id}>
                    {formatClassLabel(b.batch_name, b.batch_academic_year ?? b.academic_year)}
                    {b.default_monthly_fee != null ? ` (${formatINR(b.default_monthly_fee)}/mo)` : ''}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <div className="flex items-center justify-between mb-1">
                <label htmlFor="st-fee" className="block text-sm font-medium text-slate-700">
                  Monthly Fee (₹) <span className="text-rose-600">*</span>
                </label>
                {selectedBatchDefaultFee !== undefined &&
                  Number(monthlyFee) !== selectedBatchDefaultFee && (
                    <button
                      type="button"
                      onClick={() => {
                        setMonthlyFee(String(selectedBatchDefaultFee));
                        setFeeOverridden(false);
                      }}
                      className="text-xs font-medium text-brand-600 hover:underline"
                    >
                      Use default ({formatINR(selectedBatchDefaultFee)})
                    </button>
                  )}
              </div>
              <input
                id="st-fee"
                type="number"
                step="0.01"
                min={isSchoolMode ? '0' : '0.01'}
                max="1000000"
                required
                value={monthlyFee}
                onChange={(e) => {
                  setMonthlyFee(e.target.value);
                  setFeeOverridden(true);
                }}
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
              />
              <p className="text-xs text-slate-500 mt-1">
                Auto-filled from batch default; edit to set a custom fee for this student
              </p>
              {isSchoolMode && monthlyFee.trim() !== '' && Number(monthlyFee) === 0 && (
                <p className="text-xs text-amber-700 mt-1">
                  Tuition is ₹0.00 — past/current months will not bill Tuition until updated.
                </p>
              )}
            </div>

            <div>
              <label htmlFor="st-cycle" className="block text-sm font-medium text-slate-700 mb-1">
                Billing Cycle Day (1–31) <span className="text-rose-600">*</span>
              </label>
              <input
                id="st-cycle"
                type="number"
                min={1}
                max={31}
                required
                value={billingCycleDay}
                onChange={(e) => setBillingCycleDay(e.target.value)}
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
              />
              <p className="text-xs text-slate-500 mt-1">
                Days 29–31 clamp to the last day of shorter months.
              </p>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
            <div>
              <label htmlFor="st-enroll" className="block text-sm font-medium text-slate-700 mb-1">
                Enrollment Date <span className="text-rose-600">*</span>
              </label>
              <input
                id="st-enroll"
                type="date"
                required
                value={enrollmentDate}
                onChange={(e) => setEnrollmentDate(e.target.value)}
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
              />
            </div>

            <div>
              <label htmlFor="st-dob" className="block text-sm font-medium text-slate-700 mb-1">
                Date of Birth <span className="text-xs text-slate-400">(Optional)</span>
              </label>
              <input
                id="st-dob"
                type="date"
                value={dateOfBirth}
                onChange={(e) => setDateOfBirth(e.target.value)}
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
              />
            </div>

            <div>
              <label htmlFor="st-status" className="block text-sm font-medium text-slate-700 mb-1">
                Status
              </label>
              <select
                id="st-status"
                value={status}
                onChange={(e) => setStatus(e.target.value as StudentStatus)}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
              >
                <option value="Active">Active</option>
                <option value="Inactive">Inactive</option>
              </select>
            </div>
          </div>

          {!editingStudent && isSchoolMode && isAdmin && monthlyOptInHeads.length > 0 && (() => {
            const enrollmentMonth = enrollmentDate.slice(0, 7);
            const currentISTMonth = currentMonthIST();
            const isPastEnrollment =
              YMD_REGEX.test(enrollmentDate) && enrollmentMonth < currentISTMonth;
            const effectiveMonth =
              isPastEnrollment ? currentISTMonth : enrollmentMonth;
            const effectiveMonthShort = formatFeeMonth(effectiveMonth).replace(
              /^([A-Za-z]{3})[a-z]*\s-\s(\d{4})$/,
              '$1 $2',
            );
            return (
            <div className="rounded-xl border border-indigo-200 bg-indigo-50/40 p-3.5 space-y-2.5">
              <div>
                <p className="text-sm font-semibold text-slate-900">
                  Optional Fee Heads
                </p>
                <p className="text-xs text-slate-500">
                  Select any optional monthly or annual/term fee heads to enroll from{' '}
                  {formatDisplayDate(`${effectiveMonth}-01`)}.
                </p>
              </div>
              <div className="space-y-2">
                {monthlyOptInHeads.map((h) => {
                  const sel = optInSelections[h.id] ?? {
                    checked: false,
                    amount: String(h.default_amount),
                  };
                  return (
                    <div
                      key={h.id}
                      className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2"
                    >
                      <div className="space-y-0.5">
                        <label className="inline-flex items-center gap-2 text-sm text-slate-800 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={sel.checked}
                            onChange={(e) =>
                              setOptInSelections((prev) => ({
                                ...prev,
                                [h.id]: { ...sel, checked: e.target.checked },
                              }))
                            }
                            className="h-4 w-4 rounded border-slate-300 text-indigo-600"
                          />
                          <span className="font-medium">
                            {h.head_name} ({h.is_monthly ? 'Monthly' : 'One-Time / Term / Annual'})
                          </span>
                        </label>
                        {isPastEnrollment && (
                          <p className="text-xs text-amber-700 pl-6">
                            {h.is_monthly
                              ? `${h.head_name} starts ${effectiveMonthShort}: back-dating is not allowed.`
                              : `${h.head_name} override recorded from ${effectiveMonthShort} (covers full session; back-dating is not allowed).`}
                          </p>
                        )}
                      </div>
                      {sel.checked && (
                        <div className="flex items-center gap-1.5">
                          <span className="text-xs text-slate-500">
                            {h.is_monthly ? '₹/mo' : '₹'}
                          </span>
                          <input
                            type="number"
                            step="0.01"
                            min="0.01"
                            max="1000000"
                            value={sel.amount}
                            onChange={(e) =>
                              setOptInSelections((prev) => ({
                                ...prev,
                                [h.id]: { ...sel, amount: e.target.value },
                              }))
                            }
                            className="w-28 rounded-lg border border-slate-300 px-2.5 min-h-[38px] text-sm"
                          />
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
            );
          })()}

          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 space-y-3">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <p className="text-sm font-semibold text-slate-900">
                  WhatsApp Notification Consent
                </p>
                <p className="text-xs text-slate-500">
                  Parent opt-in must be obtained (e.g., via admission form consent line) before sending automated WhatsApp messages.
                </p>
              </div>
              {editingStudent && renderConsentBadge(editingStudent)}
            </div>

            {editingStudent?.whatsapp_opt_out_reason === 'PROVIDER_OPTOUT' && !isAdmin ? (
              <p className="text-xs text-rose-700 bg-rose-50 border border-rose-200 rounded-lg px-3 py-2">
                This parent opted out via WhatsApp (<strong>PROVIDER_OPTOUT</strong>). Only an admin can override this status.
              </p>
            ) : (
              <>
                <label className="inline-flex items-start gap-2.5 text-sm text-slate-800 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={waOptIn}
                    onChange={(e) => {
                      setWaOptIn(e.target.checked);
                      if (!e.target.checked) {
                        setWaConfirmOverrideProvider(false);
                      }
                    }}
                    className="mt-0.5 h-4 w-4 rounded border-slate-300 text-emerald-600 focus:ring-emerald-600"
                  />
                  <span>Parent has opted in to receive automated WhatsApp updates</span>
                </label>

                {waOptIn && (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
                    <div>
                      <label htmlFor="st-wa-source" className="block text-xs font-medium text-slate-700 mb-1">
                        Consent Source <span className="text-rose-600">*</span>
                      </label>
                      <select
                        id="st-wa-source"
                        value={waOptInSource}
                        onChange={(e) => setWaOptInSource(e.target.value as WhatsAppOptInSource)}
                        className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[42px] text-sm"
                      >
                        {CONSENT_SOURCE_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label htmlFor="st-wa-note" className="block text-xs font-medium text-slate-700 mb-1">
                        Consent Note{' '}
                        {waOptInSource === 'verbal_office' ? (
                          <span className="text-rose-600">*</span>
                        ) : (
                          <span className="text-slate-400">(Optional)</span>
                        )}
                      </label>
                      <input
                        id="st-wa-note"
                        type="text"
                        maxLength={200}
                        required={waOptInSource === 'verbal_office'}
                        placeholder={
                          waOptInSource === 'verbal_office'
                            ? 'Who confirmed and when (required)'
                            : 'e.g., Signed on admission form'
                        }
                        value={waOptInNote}
                        onChange={(e) => setWaOptInNote(e.target.value)}
                        className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[42px] text-sm"
                      />
                    </div>
                  </div>
                )}

                {editingStudent?.whatsapp_opt_out_reason === 'PROVIDER_OPTOUT' &&
                  isAdmin &&
                  waOptIn && (
                    <label className="flex items-start gap-2.5 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={waConfirmOverrideProvider}
                        onChange={(e) => setWaConfirmOverrideProvider(e.target.checked)}
                        className="mt-0.5 h-4 w-4 rounded border-rose-300 text-rose-600 focus:ring-rose-600"
                      />
                      <span>
                        Confirm override of <strong>PROVIDER_OPTOUT</strong>: parent has explicitly re-consented to WhatsApp messages on this number.
                      </span>
                    </label>
                  )}
              </>
            )}
          </div>

          <div className="flex flex-col-reverse sm:flex-row sm:justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setFormModalOpen(false)}
              disabled={formSubmitting}
              className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={formSubmitting}
              className="rounded-xl bg-brand-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
            >
              {formSubmitting
                ? 'Saving...'
                : editingStudent
                  ? 'Save Changes'
                  : 'Enroll Student'}
            </button>
          </div>
        </form>
      </Modal>

      {/* Detail Modal */}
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
            <div className="space-y-3 text-sm">
              <div className="grid grid-cols-2 gap-3 bg-slate-50 rounded-xl p-4 border border-slate-200">
                <div>
                  <p className="text-xs text-slate-500">Status</p>
                  <div className="mt-1">
                    <StatusBadge value={detailStudent.status} />
                  </div>
                </div>
                <div>
                  <p className="text-xs text-slate-500">Active Batch</p>
                  <p className="font-semibold text-slate-900 mt-0.5">
                    {formatClassLabel(detailStudent.batch_name, detailStudent.batch_academic_year)}
                  </p>
                </div>
                <div>
                  <p className="text-xs text-slate-500">Parent Name</p>
                  <p className="font-medium text-slate-900 mt-0.5">{detailStudent.parent_name}</p>
                </div>
                <div>
                  <p className="text-xs text-slate-500">Parent WhatsApp</p>
                  <p className="font-mono text-slate-900 mt-0.5">
                    {formatWhatsAppDisplay(detailStudent.parent_whatsapp)}
                  </p>
                </div>
                <div>
                  <p className="text-xs text-slate-500">Monthly Fee</p>
                  <p className="font-bold text-slate-900 mt-0.5">
                    {formatINR(detailStudent.monthly_fee_amount)}
                  </p>
                </div>
                <div>
                  <p className="text-xs text-slate-500">Billing Cycle Day</p>
                  <p className="font-medium text-slate-900 mt-0.5">
                    Day {detailStudent.billing_cycle_day}
                  </p>
                </div>
                <div>
                  <p className="text-xs text-slate-500">Enrollment Date</p>
                  <p className="font-medium text-slate-900 mt-0.5">
                    {formatDisplayDate(detailStudent.enrollment_date)}
                  </p>
                </div>
                <div>
                  <p className="text-xs text-slate-500">Last Updated</p>
                  <p className="text-xs text-slate-700 mt-0.5">
                    {formatDateTimeIST(detailStudent.updated_at)}
                  </p>
                </div>
              </div>

              {/* Fee History Timeline */}
              <div className="pt-2 space-y-2">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Fee History Timeline
                </h3>
                {detailFeeHistory.length === 0 ? (
                  <p className="text-xs text-slate-500 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5">
                    No fee history entries recorded yet.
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

      {/* Deactivate/Reactivate Confirmation Modal */}
      <Modal
        isOpen={Boolean(toggleTarget)}
        onClose={() => setToggleTarget(null)}
        title={
          toggleTarget?.status === 'Active' ? 'Deactivate Student' : 'Reactivate Student'
        }
      >
        {toggleTarget && (
          <div className="space-y-4">
            <p className="text-sm text-slate-700">
              Are you sure you want to mark <strong>{toggleTarget.full_name}</strong> (
              {toggleTarget.student_code}) as{' '}
              <strong>{toggleTarget.status === 'Active' ? 'Inactive' : 'Active'}</strong>?
              {toggleTarget.status === 'Active' &&
                ' All historical attendance logs and fee receipts will be preserved, and the student will be excluded from default daily attendance sheets.'}
            </p>
            <div className="flex flex-col-reverse sm:flex-row sm:justify-end gap-2">
              <button
                type="button"
                onClick={() => setToggleTarget(null)}
                disabled={toggleSubmitting}
                className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-medium text-slate-700"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => void handleConfirmToggleStatus()}
                disabled={toggleSubmitting}
                className={`rounded-xl px-5 min-h-[44px] text-sm font-semibold text-white disabled:opacity-60 ${
                  toggleTarget.status === 'Active'
                    ? 'bg-rose-600 hover:bg-rose-700'
                    : 'bg-emerald-600 hover:bg-emerald-700'
                }`}
              >
                {toggleSubmitting ? 'Updating...' : 'Confirm'}
              </button>
            </div>
          </div>
        )}
      </Modal>

      {/* Bulk WhatsApp Consent Modal (API-077, admin only) */}
      <Modal
        isOpen={bulkConsentOpen}
        onClose={() => setBulkConsentOpen(false)}
        title="Bulk WhatsApp Consent"
        subtitle={`Record parent opt-in for active students in a ${terms.batch.toLowerCase()} (max 100 per call)`}
      >
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            if (!bulkConsentBatchId) {
              setBulkConsentError(`Please select an active ${terms.batch.toLowerCase()}.`);
              return;
            }
            const trimmedNote = bulkConsentNote.trim();
            if (!trimmedNote) {
              setBulkConsentError('Consent note is required.');
              return;
            }
            if (trimmedNote.length > 200) {
              setBulkConsentError('Consent note cannot exceed 200 characters.');
              return;
            }
            if (!bulkConsentConfirmed) {
              setBulkConsentError('Please confirm that parent opt-in was obtained.');
              return;
            }

            setBulkConsentSubmitting(true);
            setBulkConsentError(null);
            setBulkConsentResult(null);
            try {
              const res = await studentsApi.bulkUpdateWhatsAppConsent({
                batch_id: bulkConsentBatchId,
                consent_source: bulkConsentSource,
                consent_note: trimmedNote,
                confirmed: true,
              });
              setBulkConsentResult(res);
              showToast(
                `Bulk consent applied: ${res.updated_count} updated, ${res.skipped_provider_optout_count} skipped (provider opt-out), ${res.already_opted_in_count} already opted in.`,
                'success',
              );
              await loadStudents();
            } catch (err) {
              setBulkConsentError(
                getApiErrorMessage(err, {
                  path: '/api/v1/students/whatsapp-consent/bulk',
                  fallback: 'Unable to apply bulk WhatsApp consent.',
                }),
              );
            } finally {
              setBulkConsentSubmitting(false);
            }
          }}
          className="space-y-4"
        >
          <p className="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900">
            Applies to active students in the selected {terms.batch.toLowerCase()} (max 100 per call). Students marked <strong>PROVIDER_OPTOUT</strong> are automatically skipped.
          </p>

          {bulkConsentError && (
            <div
              role="alert"
              className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800"
            >
              {bulkConsentError}
            </div>
          )}

          {bulkConsentResult && (
            <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-3 text-xs text-emerald-900 space-y-1">
              <p className="font-semibold">Bulk Consent Applied</p>
              <p>
                Updated: <strong>{bulkConsentResult.updated_count}</strong> • Skipped (PROVIDER_OPTOUT):{' '}
                <strong>{bulkConsentResult.skipped_provider_optout_count}</strong> • Already opted in:{' '}
                <strong>{bulkConsentResult.already_opted_in_count}</strong>
              </p>
            </div>
          )}

          <div>
            <label htmlFor="bulk-wa-batch" className="block text-sm font-medium text-slate-700 mb-1">
              Active {terms.batch} <span className="text-rose-600">*</span>
            </label>
            <select
              id="bulk-wa-batch"
              required
              value={bulkConsentBatchId}
              onChange={(e) => setBulkConsentBatchId(e.target.value)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
            >
              <option value="" disabled>
                Select {terms.batch}
              </option>
              {activeBatches.map((b) => (
                <option key={b.id} value={b.id}>
                  {formatClassLabel(b.batch_name, b.batch_academic_year ?? b.academic_year)}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="bulk-wa-source" className="block text-sm font-medium text-slate-700 mb-1">
              Consent Source <span className="text-rose-600">*</span>
            </label>
            <select
              id="bulk-wa-source"
              value={bulkConsentSource}
              onChange={(e) => setBulkConsentSource(e.target.value as WhatsAppOptInSource)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
            >
              {CONSENT_SOURCE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="bulk-wa-note" className="block text-sm font-medium text-slate-700 mb-1">
              Consent Note <span className="text-rose-600">*</span>
            </label>
            <input
              id="bulk-wa-note"
              type="text"
              required
              maxLength={200}
              placeholder="e.g., Signed parent consent forms collected Dec 2026"
              value={bulkConsentNote}
              onChange={(e) => setBulkConsentNote(e.target.value)}
              className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
            />
          </div>

          <label className="flex items-start gap-2.5 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs text-slate-800 cursor-pointer">
            <input
              type="checkbox"
              checked={bulkConsentConfirmed}
              onChange={(e) => setBulkConsentConfirmed(e.target.checked)}
              className="mt-0.5 h-4 w-4 rounded border-slate-300 text-emerald-600 focus:ring-emerald-600"
            />
            <span>
              I confirm that parent WhatsApp opt-in consent has been obtained for the eligible students in this {terms.batch.toLowerCase()}.
            </span>
          </label>

          <div className="flex flex-col-reverse sm:flex-row sm:justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setBulkConsentOpen(false)}
              disabled={bulkConsentSubmitting}
              className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-medium text-slate-700"
            >
              Close
            </button>
            <button
              type="submit"
              disabled={bulkConsentSubmitting || !bulkConsentConfirmed}
              className="rounded-xl bg-emerald-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-emerald-700 disabled:opacity-60"
            >
              {bulkConsentSubmitting ? 'Applying...' : 'Apply Bulk Consent'}
            </button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
