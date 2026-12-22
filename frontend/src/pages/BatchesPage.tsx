import React, { useCallback, useEffect, useState } from 'react';
import { BookOpen, CalendarRange, Edit3, Plus, Power } from 'lucide-react';
import { ApiError } from '../api/client';
import { batchesApi } from '../api/endpoints';
import { Modal } from '../components/Modal';
import { RolloverWizardModal } from '../components/RolloverWizardModal';
import { useToast } from '../components/Toast';
import {
  EmptyState,
  ErrorBanner,
  LoadingSkeleton,
  StatusBadge,
} from '../components/ViewStates';
import { useAuth } from '../context/AuthContext';
import type { BatchItem, UpdateBatchRequest } from '../types/api';
import {
  formatClassLabel,
  getAcademicYearOptions,
  getCurrentAcademicYearIST,
  hasEmbeddedAcademicYear,
} from '../utils/academicYear';
import { getApiErrorMessage } from '../utils/errors';
import { formatDateTimeIST, formatINR } from '../utils/format';
import { getTerms } from '../utils/terminology';

export function BatchesPage() {
  const { user, hasRole } = useAuth();
  const { showToast } = useToast();
  const isAdmin = hasRole('admin');
  const isSchool = user?.institute_type === 'school';
  const terms = getTerms(user?.institute_type);

  const [batches, setBatches] = useState<BatchItem[]>([]);
  const [filterActive, setFilterActive] = useState<'all' | 'true' | 'false'>('true');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);

  const [modalOpen, setModalOpen] = useState(false);
  const [editingBatch, setEditingBatch] = useState<BatchItem | null>(null);
  const [batchName, setBatchName] = useState('');
  const [scheduleDesc, setScheduleDesc] = useState('');
  const [defaultFee, setDefaultFee] = useState('');
  const [academicYear, setAcademicYear] = useState('');
  const [initialAcademicYear, setInitialAcademicYear] = useState<string | null>(null);
  const [isActive, setIsActive] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [rolloverOpen, setRolloverOpen] = useState(false);

  const loadBatches = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await batchesApi.list({
        is_active: filterActive === 'all' ? undefined : filterActive === 'true',
      });
      setBatches(res.items);
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }, [filterActive]);

  useEffect(() => {
    void loadBatches();
  }, [loadBatches]);

  const openCreateModal = () => {
    setEditingBatch(null);
    setBatchName('');
    setScheduleDesc('');
    setDefaultFee('');
    const defaultAY = isSchool ? getCurrentAcademicYearIST() : '';
    setAcademicYear(defaultAY);
    setInitialAcademicYear(null);
    setIsActive(true);
    setFormError(null);
    setModalOpen(true);
  };

  const openEditModal = (batch: BatchItem) => {
    const existingAY = batch.batch_academic_year ?? batch.academic_year ?? null;
    setEditingBatch(batch);
    setBatchName(batch.batch_name);
    setScheduleDesc(batch.schedule_description ?? '');
    setDefaultFee(batch.default_monthly_fee != null ? String(batch.default_monthly_fee) : '');
    setAcademicYear(existingAY ?? '');
    setInitialAcademicYear(existingAY);
    setIsActive(batch.is_active);
    setFormError(null);
    setModalOpen(true);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedName = batchName.trim();
    const trimmedDesc = scheduleDesc.trim();
    const trimmedYear = academicYear.trim();
    const feeNum = Number(defaultFee);

    if (trimmedName.length < 2 || trimmedName.length > 120) {
      setFormError(`${terms.batch} Name must be between 2 and 120 characters.`);
      return;
    }
    if (trimmedDesc.length > 255) {
      setFormError('Schedule description cannot exceed 255 characters.');
      return;
    }
    const yearChanged = editingBatch
      ? (trimmedYear || null) !== (initialAcademicYear || null)
      : true;
    if (isSchool && (!editingBatch || yearChanged) && !trimmedYear) {
      setFormError(`Academic Year is required in school mode.`);
      return;
    }
    if (trimmedYear && !/^[0-9]{4}-[0-9]{2}$/.test(trimmedYear)) {
      setFormError('Academic Year must follow YYYY-YY format (e.g., 2026-27).');
      return;
    }
    if (isSchool) {
      if (defaultFee.trim() === '' || isNaN(feeNum) || !Number.isFinite(feeNum) || feeNum < 0 || feeNum > 1000000) {
        setFormError('Default Monthly Fee must be between ₹0 and ₹10,00,000.');
        return;
      }
    } else if (defaultFee.trim() === '' || isNaN(feeNum) || !Number.isFinite(feeNum) || feeNum <= 0) {
      setFormError('Monthly fee must be greater than 0 in tuition mode');
      return;
    } else if (feeNum > 1000000) {
      setFormError('Default Monthly Fee must be at most ₹10,00,000.');
      return;
    }

    setSubmitting(true);
    setFormError(null);
    try {
      if (editingBatch) {
        const patch: UpdateBatchRequest = {
          batch_name: trimmedName,
          schedule_description: trimmedDesc || undefined,
          default_monthly_fee: Number(feeNum.toFixed(2)),
          is_active: isActive,
        };
        if (yearChanged) {
          patch.academic_year = trimmedYear || null;
        }
        await batchesApi.update(editingBatch.id, patch);
        showToast(`${terms.batch} updated successfully.`, 'success');
      } else {
        await batchesApi.create({
          batch_name: trimmedName,
          schedule_description: trimmedDesc || undefined,
          default_monthly_fee: Number(feeNum.toFixed(2)),
          academic_year: trimmedYear || null,
        });
        showToast(`${terms.batch} created successfully.`, 'success');
      }
      setModalOpen(false);
      await loadBatches();
    } catch (err) {
      if (err instanceof ApiError) {
        setFormError(
          getApiErrorMessage(err, {
            path: editingBatch ? `/api/v1/batches/${editingBatch.id}` : '/api/v1/batches',
            fallback: err.message,
          }),
        );
      } else {
        setFormError(`Failed to save ${terms.batch.toLowerCase()}.`);
      }
    } finally {
      setSubmitting(false);
    }
  };

  const handleQuickToggle = async (batch: BatchItem) => {
    try {
      await batchesApi.update(batch.id, { is_active: !batch.is_active });
      showToast(
        `${batch.batch_name} ${!batch.is_active ? 'activated' : 'archived'}.`,
        'success',
      );
      await loadBatches();
    } catch (err) {
      showToast(
        err instanceof ApiError ? err.message : 'Unable to update batch status.',
        'error',
      );
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">
            {terms.isSchool ? 'Classes & Sections' : 'Batches & Classes'}
          </h1>
          <p className="text-sm text-slate-600 mt-0.5">
            Define {terms.batches.toLowerCase()} and default monthly fees used to auto-fill student
            enrollments
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Filter batches"
            value={filterActive}
            onChange={(e) => setFilterActive(e.target.value as 'all' | 'true' | 'false')}
            className="rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
          >
            <option value="all">All {terms.batches}</option>
            <option value="true">Active Only</option>
            <option value="false">Archived Only</option>
          </select>

          {isAdmin && (
            <>
              <button
                type="button"
                onClick={() => setRolloverOpen(true)}
                className="inline-flex items-center justify-center gap-2 rounded-xl border border-indigo-300 bg-indigo-50 px-4 min-h-[44px] text-sm font-semibold text-indigo-800 hover:bg-indigo-100"
              >
                <CalendarRange className="h-4 w-4" />
                Year-End Rollover
              </button>
              <button
                type="button"
                onClick={openCreateModal}
                className="inline-flex items-center justify-center gap-2 rounded-xl bg-brand-600 px-4 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700"
              >
                <Plus className="h-4 w-4" />
                New {terms.batch}
              </button>
            </>
          )}
        </div>
      </div>

      {loading && <LoadingSkeleton rows={4} cards={3} />}
      {!loading && error != null && (
        <ErrorBanner error={error} title="Unable to load batches" onRetry={loadBatches} />
      )}

      {!loading && !error && (
        <>
          {batches.length === 0 ? (
            <EmptyState
              icon={BookOpen}
              title="No batches found"
              description="Create your first tuition batch with a default monthly fee to enroll students."
              actionLabel={isAdmin ? 'Create Batch' : undefined}
              onAction={isAdmin ? openCreateModal : undefined}
            />
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
              {batches.map((b) => (
                <div
                  key={b.id}
                  className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm flex flex-col justify-between gap-4"
                >
                  <div className="space-y-2">
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <h2 className="text-base font-bold text-slate-900 break-words">
                          {formatClassLabel(b.batch_name, b.batch_academic_year ?? b.academic_year)}
                        </h2>
                        {(b.batch_academic_year ?? b.academic_year) && (
                          <span className="inline-flex items-center mt-1 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-indigo-50 text-indigo-700 border border-indigo-200">
                            AY {b.batch_academic_year ?? b.academic_year}
                          </span>
                        )}
                      </div>
                      <StatusBadge
                        value={b.is_active ? 'Active' : 'Inactive'}
                        label={b.is_active ? 'Active' : 'Archived'}
                      />
                    </div>
                    <p className="text-sm text-slate-600">
                      {b.schedule_description || 'No schedule description'}
                    </p>
                  </div>

                  <div className="space-y-3">
                    <div className="grid grid-cols-2 gap-2 rounded-xl bg-slate-50 border border-slate-200 p-3">
                      <div>
                        <p className="text-[11px] font-medium uppercase text-slate-500">
                          Default Fee
                        </p>
                        <p className="text-base font-bold text-slate-900">
                          {b.default_monthly_fee != null ? formatINR(b.default_monthly_fee) : '—'}
                        </p>
                      </div>
                      <div>
                        <p className="text-[11px] font-medium uppercase text-slate-500">
                          Active Students
                        </p>
                        <p className="text-base font-bold text-brand-700">
                          {b.active_student_count}
                        </p>
                      </div>
                    </div>

                    <p className="text-xs text-slate-400">
                      Updated {formatDateTimeIST(b.updated_at)}
                    </p>

                    {isAdmin && (
                      <div className="flex gap-2 pt-1">
                        <button
                          type="button"
                          onClick={() => openEditModal(b)}
                          className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-xs font-semibold text-slate-700 hover:bg-slate-50"
                        >
                          <Edit3 className="h-4 w-4" />
                          Edit
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleQuickToggle(b)}
                          className={`flex-1 inline-flex items-center justify-center gap-1.5 rounded-xl border px-3 min-h-[44px] text-xs font-semibold ${
                            b.is_active
                              ? 'border-amber-300 bg-amber-50 text-amber-800 hover:bg-amber-100'
                              : 'border-emerald-300 bg-emerald-50 text-emerald-800 hover:bg-emerald-100'
                          }`}
                        >
                          <Power className="h-4 w-4" />
                          {b.is_active ? 'Archive' : 'Activate'}
                        </button>
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </>
      )}

      <Modal
        isOpen={modalOpen}
        onClose={() => setModalOpen(false)}
        title={editingBatch ? `Edit ${terms.batch}` : `Create New ${terms.batch}`}
      >
        <form onSubmit={handleSubmit} className="space-y-4">
          {formError && (
            <div
              role="alert"
              className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800"
            >
              {formError}
            </div>
          )}

          <div>
            <label htmlFor="batch-name" className="block text-sm font-medium text-slate-700 mb-1">
              {terms.batch} Name <span className="text-rose-600">*</span>
            </label>
            <input
              id="batch-name"
              type="text"
              required
              minLength={2}
              maxLength={120}
              placeholder={
                isSchool
                  ? 'e.g., Grade 10 - A (without academic year)'
                  : 'e.g., Grade 10 Maths - Morning'
              }
              value={batchName}
              onChange={(e) => setBatchName(e.target.value)}
              className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
            />
            <p className="text-xs text-slate-500 mt-1">
              Enter the {terms.batch.toLowerCase()} name only — store the year in the Academic Year selector below.
            </p>
            {hasEmbeddedAcademicYear(batchName) && (
              <p className="text-xs text-amber-700 mt-1">
                Tip: This name already includes a year (YYYY-YY). You can keep it, or remove it and use the Academic Year dropdown instead.
              </p>
            )}
          </div>

          <div>
            <label htmlFor="batch-desc" className="block text-sm font-medium text-slate-700 mb-1">
              Schedule Description
            </label>
            <input
              id="batch-desc"
              type="text"
              maxLength={255}
              placeholder="e.g., Mon–Sat, 7:00 AM – 8:30 AM"
              value={scheduleDesc}
              onChange={(e) => setScheduleDesc(e.target.value)}
              className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
            />
          </div>

          <div>
            <label htmlFor="batch-fee" className="block text-sm font-medium text-slate-700 mb-1">
              Default Monthly Fee (INR) <span className="text-rose-600">*</span>
            </label>
            <input
              id="batch-fee"
              type="number"
              step="0.01"
              min={isSchool ? '0' : '0.01'}
              max="1000000"
              required
              value={defaultFee}
              onChange={(e) => setDefaultFee(e.target.value)}
              className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
            />
          </div>

          <div>
            <label htmlFor="batch-ay" className="block text-sm font-medium text-slate-700 mb-1">
              Academic Year{' '}
              {isSchool && (!editingBatch || Boolean(initialAcademicYear)) ? (
                <span className="text-rose-600">*</span>
              ) : (
                <span className="text-xs text-slate-400">
                  ({isSchool ? 'Legacy unset — optional unless changed' : 'Optional'})
                </span>
              )}
            </label>
            <select
              id="batch-ay"
              value={academicYear}
              onChange={(e) => setAcademicYear(e.target.value)}
              required={isSchool && !editingBatch}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
            >
              {isSchool ? (
                editingBatch && !initialAcademicYear ? (
                  <option value="">Not set (legacy {terms.batch.toLowerCase()})</option>
                ) : (
                  <option value="">Select academic year...</option>
                )
              ) : (
                <option value="">None (Ongoing / Optional)</option>
              )}
              {getAcademicYearOptions(initialAcademicYear).map((opt) => (
                <option key={opt} value={opt}>
                  {opt}
                </option>
              ))}
            </select>
            <p className="text-xs text-slate-500 mt-1">
              Keeps year-end reports separate.{' '}
              {editingBatch
                ? 'Changing this is locked once records exist for this cohort.'
                : `Current IST academic year: ${getCurrentAcademicYearIST()}.`}
            </p>
          </div>

          {editingBatch && (
            <label className="flex items-center gap-2.5 text-sm text-slate-700 cursor-pointer min-h-[44px]">
              <input
                type="checkbox"
                checked={isActive}
                onChange={(e) => setIsActive(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 text-brand-600 focus:ring-brand-600"
              />
              <span>{terms.batch} is Active</span>
            </label>
          )}

          <div className="flex flex-col-reverse sm:flex-row sm:justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setModalOpen(false)}
              disabled={submitting}
              className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-medium text-slate-700"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="rounded-xl bg-brand-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
            >
              {submitting ? 'Saving...' : editingBatch ? 'Save Changes' : `Create ${terms.batch}`}
            </button>
          </div>
        </form>
      </Modal>

      <RolloverWizardModal
        isOpen={rolloverOpen}
        onClose={() => setRolloverOpen(false)}
        batches={batches}
        onSuccess={() => {
          void loadBatches();
        }}
      />
    </div>
  );
}
