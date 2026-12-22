import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Building2, CalendarOff, Save } from 'lucide-react';
import { ApiError } from '../api/client';
import { batchesApi, settingsApi } from '../api/endpoints';
import { useToast } from '../components/Toast';
import { ErrorBanner, LoadingSkeleton } from '../components/ViewStates';
import { useAuth } from '../context/AuthContext';
import type { BatchItem, InstituteSettings } from '../types/api';
import { formatClassLabel } from '../utils/academicYear';
import {
  formatDateTimeIST,
  PHONE_CONTACT_REGEX,
  UPI_ID_REGEX,
} from '../utils/format';

export function SettingsPage() {
  const { hasRole } = useAuth();
  const { showToast } = useToast();
  const isAdmin = hasRole('admin');

  const [settings, setSettings] = useState<InstituteSettings | null>(null);
  const [instituteName, setInstituteName] = useState('');
  const [address, setAddress] = useState('');
  const [phone, setPhone] = useState('');
  const [upiId, setUpiId] = useState('');

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  // Holiday / Non-Billing Months state
  const [batches, setBatches] = useState<BatchItem[]>([]);
  const [academicYear, setAcademicYear] = useState('2026-27');
  const [nbBatchId, setNbBatchId] = useState('');
  const [selectedFeeMonths, setSelectedFeeMonths] = useState<string[]>([]);
  const [nbLoading, setNbLoading] = useState(true);
  const [nbSaving, setNbSaving] = useState(false);
  const [nbError, setNbError] = useState<string | null>(null);

  const ACADEMIC_YEAR_OPTIONS = ['2025-26', '2026-27', '2027-28', '2028-29'];

  const academicMonthChips = useMemo(() => {
    const startYear = Number(academicYear.slice(0, 4)) || 2026;
    const endYear = startYear + 1;
    const months = [
      { label: 'Jun', monthNum: '06', year: startYear },
      { label: 'Jul', monthNum: '07', year: startYear },
      { label: 'Aug', monthNum: '08', year: startYear },
      { label: 'Sep', monthNum: '09', year: startYear },
      { label: 'Oct', monthNum: '10', year: startYear },
      { label: 'Nov', monthNum: '11', year: startYear },
      { label: 'Dec', monthNum: '12', year: startYear },
      { label: 'Jan', monthNum: '01', year: endYear },
      { label: 'Feb', monthNum: '02', year: endYear },
      { label: 'Mar', monthNum: '03', year: endYear },
      { label: 'Apr', monthNum: '04', year: endYear },
      { label: 'May', monthNum: '05', year: endYear },
    ];
    return months.map((m) => ({
      label: m.label,
      feeMonth: `${m.year}-${m.monthNum}`,
      fullYear: String(m.year),
    }));
  }, [academicYear]);

  const loadSettings = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await settingsApi.getInstitute();
      setSettings(data);
      setInstituteName(data.institute_name);
      setAddress(data.address);
      setPhone(data.phone);
      setUpiId(data.upi_id);
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSettings();
    batchesApi
      .list({ is_active: true })
      .then((res) => setBatches(res.items))
      .catch(() => {});
  }, [loadSettings]);

  const loadNonBillingMonths = useCallback(async () => {
    setNbLoading(true);
    setNbError(null);
    try {
      const res = await settingsApi.getNonBillingMonths({
        academic_year: academicYear,
        batch_id: nbBatchId || undefined,
      });
      const targetBatchId = nbBatchId || null;
      const matching = res.items
        .filter((item) => (item.batch_id ?? null) === targetBatchId)
        .map((item) => item.fee_month);
      setSelectedFeeMonths(matching);
    } catch (err) {
      setNbError(err instanceof ApiError ? err.message : 'Unable to load non-billing months.');
    } finally {
      setNbLoading(false);
    }
  }, [academicYear, nbBatchId]);

  useEffect(() => {
    void loadNonBillingMonths();
  }, [loadNonBillingMonths]);

  const toggleNonBillingMonth = (feeMonth: string) => {
    if (!isAdmin) return;
    setSelectedFeeMonths((prev) =>
      prev.includes(feeMonth) ? prev.filter((m) => m !== feeMonth) : [...prev, feeMonth],
    );
  };

  const handleSaveNonBillingMonths = async () => {
    if (!isAdmin) return;
    setNbSaving(true);
    setNbError(null);
    try {
      const res = await settingsApi.updateNonBillingMonths({
        academic_year: academicYear,
        batch_id: nbBatchId || null,
        fee_months: [...selectedFeeMonths].sort(),
      });
      setSelectedFeeMonths(res.fee_months);
      showToast(
        `Saved ${res.updated_count} non-billing month(s) for ${res.academic_year}.`,
        'success',
      );
    } catch (err) {
      setNbError(err instanceof ApiError ? err.message : 'Failed to save non-billing months.');
    } finally {
      setNbSaving(false);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!isAdmin) return;

    const name = instituteName.trim();
    const addr = address.trim();
    const ph = phone.trim();
    const upi = upiId.trim();

    if (name.length < 2 || name.length > 150) {
      setFormError('Institute Name must be between 2 and 150 characters.');
      return;
    }
    if (addr.length < 2 || addr.length > 500) {
      setFormError('Address must be between 2 and 500 characters.');
      return;
    }
    if (ph.length < 7 || ph.length > 20 || !PHONE_CONTACT_REGEX.test(ph)) {
      setFormError('Phone must be 7–20 characters using digits, +, -, spaces, or parentheses.');
      return;
    }
    if (upi.length < 3 || upi.length > 120 || !UPI_ID_REGEX.test(upi)) {
      setFormError('UPI ID must follow the format handle@bank (e.g., classpulse@okicici).');
      return;
    }

    setSubmitting(true);
    setFormError(null);
    try {
      const updated = await settingsApi.updateInstitute({
        institute_name: name,
        address: addr,
        phone: ph,
        upi_id: upi,
      });
      setSettings(updated);
      showToast('Institute settings updated.', 'success');
    } catch (err) {
      if (err instanceof ApiError) {
        setFormError(err.message);
      } else {
        setFormError('Failed to save institute settings.');
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-6 max-w-3xl">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">Institute Settings</h1>
        <p className="text-sm text-slate-600 mt-0.5">
          Institute header and UPI ID printed on PDF fee receipts and WhatsApp fee reminders
        </p>
      </div>

      {loading && <LoadingSkeleton rows={4} cards={0} />}
      {!loading && error != null && (
        <ErrorBanner
          error={error}
          title="Unable to load institute settings"
          onRetry={loadSettings}
        />
      )}

      {!loading && !error && settings && (
        <form
          onSubmit={handleSubmit}
          className="rounded-2xl border border-slate-200 bg-white p-5 sm:p-6 shadow-sm space-y-5"
        >
          <div className="flex items-center justify-between gap-3 border-b border-slate-200 pb-4">
            <div className="flex items-center gap-2.5">
              <div className="h-10 w-10 rounded-xl bg-brand-50 text-brand-600 flex items-center justify-center">
                <Building2 className="h-5 w-5" />
              </div>
              <div>
                <h2 className="text-base font-semibold text-slate-900">Institute Profile</h2>
                <p className="text-xs text-slate-500">
                  Last updated {formatDateTimeIST(settings.updated_at)}
                </p>
              </div>
            </div>
            {!isAdmin && (
              <span className="text-xs font-medium rounded-full bg-slate-100 text-slate-600 px-3 py-1">
                Read-only (Admin only)
              </span>
            )}
          </div>

          {formError && (
            <div
              role="alert"
              className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
            >
              {formError}
            </div>
          )}

          <div>
            <label htmlFor="set-name" className="block text-sm font-medium text-slate-700 mb-1">
              Institute Name <span className="text-rose-600">*</span>
            </label>
            <input
              id="set-name"
              type="text"
              required
              minLength={2}
              maxLength={150}
              disabled={!isAdmin}
              value={instituteName}
              onChange={(e) => setInstituteName(e.target.value)}
              className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm disabled:bg-slate-50 disabled:text-slate-600"
            />
          </div>

          <div>
            <label htmlFor="set-address" className="block text-sm font-medium text-slate-700 mb-1">
              Address <span className="text-rose-600">*</span>
            </label>
            <textarea
              id="set-address"
              rows={3}
              required
              minLength={2}
              maxLength={500}
              disabled={!isAdmin}
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              className="w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-sm disabled:bg-slate-50 disabled:text-slate-600"
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label htmlFor="set-phone" className="block text-sm font-medium text-slate-700 mb-1">
                Institute Phone <span className="text-rose-600">*</span>
              </label>
              <input
                id="set-phone"
                type="text"
                required
                minLength={7}
                maxLength={20}
                disabled={!isAdmin}
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm disabled:bg-slate-50 disabled:text-slate-600"
              />
            </div>

            <div>
              <label htmlFor="set-upi" className="block text-sm font-medium text-slate-700 mb-1">
                Institute UPI ID <span className="text-rose-600">*</span>
              </label>
              <input
                id="set-upi"
                type="text"
                required
                minLength={3}
                maxLength={120}
                disabled={!isAdmin}
                value={upiId}
                onChange={(e) => setUpiId(e.target.value)}
                placeholder="institute@upi"
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm font-mono disabled:bg-slate-50 disabled:text-slate-600"
              />
            </div>
          </div>

          {isAdmin && (
            <div className="flex justify-end pt-2">
              <button
                type="submit"
                disabled={submitting}
                className="inline-flex items-center justify-center gap-2 rounded-xl bg-brand-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
              >
                <Save className="h-4 w-4" />
                {submitting ? 'Saving Settings...' : 'Save Institute Settings'}
              </button>
            </div>
          )}
        </form>
      )}

      {/* Holiday / Non-Billing Months */}
      <section className="rounded-2xl border border-slate-200 bg-white p-5 sm:p-6 shadow-sm space-y-5">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 pb-4 border-b border-slate-200">
          <div className="flex items-center gap-3">
            <div className="h-10 w-10 rounded-xl bg-amber-50 text-amber-700 flex items-center justify-center shrink-0">
              <CalendarOff className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-base font-semibold text-slate-900">
                Holiday / Non-Billing Months
              </h2>
              <p className="text-xs text-slate-500">
                Selected months are excluded from fee due and overdue calculations
                {!isAdmin ? ' (Read-only for non-admin users)' : ''}
              </p>
            </div>
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div>
            <label htmlFor="nb-year" className="block text-sm font-medium text-slate-700 mb-1">
              Academic Year
            </label>
            <select
              id="nb-year"
              value={academicYear}
              onChange={(e) => setAcademicYear(e.target.value)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
            >
              {ACADEMIC_YEAR_OPTIONS.map((ay) => (
                <option key={ay} value={ay}>
                  {ay}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="nb-batch" className="block text-sm font-medium text-slate-700 mb-1">
              Scope (Institute or Batch)
            </label>
            <select
              id="nb-batch"
              value={nbBatchId}
              onChange={(e) => setNbBatchId(e.target.value)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
            >
              <option value="">Whole Institute</option>
              {batches.map((b) => (
                <option key={b.id} value={b.id}>
                  {formatClassLabel(b.batch_name, b.batch_academic_year ?? b.academic_year)}
                </option>
              ))}
            </select>
          </div>
        </div>

        {nbError && (
          <div
            role="alert"
            className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800"
          >
            {nbError}
          </div>
        )}

        {nbLoading ? (
          <LoadingSkeleton rows={2} cards={0} />
        ) : (
          <div className="grid grid-cols-3 sm:grid-cols-4 md:grid-cols-6 gap-2.5">
            {academicMonthChips.map((chip) => {
              const isSelected = selectedFeeMonths.includes(chip.feeMonth);
              return (
                <button
                  key={chip.feeMonth}
                  type="button"
                  disabled={!isAdmin}
                  onClick={() => toggleNonBillingMonth(chip.feeMonth)}
                  aria-pressed={isSelected}
                  className={`rounded-xl border px-3 min-h-[44px] text-xs font-semibold transition-colors flex flex-col items-center justify-center ${
                    isSelected
                      ? 'bg-amber-600 text-white border-amber-600 shadow-sm'
                      : 'bg-slate-50 text-slate-700 border-slate-200 hover:bg-slate-100'
                  } disabled:opacity-75 disabled:cursor-default`}
                >
                  <span>{chip.label}</span>
                  <span
                    className={`text-[10px] ${isSelected ? 'text-amber-100' : 'text-slate-400'}`}
                  >
                    {chip.fullYear}
                  </span>
                </button>
              );
            })}
          </div>
        )}

        {isAdmin && (
          <div className="flex justify-end pt-1">
            <button
              type="button"
              disabled={nbSaving || nbLoading}
              onClick={() => void handleSaveNonBillingMonths()}
              className="inline-flex items-center justify-center gap-2 rounded-xl bg-brand-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
            >
              <Save className="h-4 w-4" />
              {nbSaving ? 'Saving...' : 'Save Non-Billing Months'}
            </button>
          </div>
        )}
      </section>
    </div>
  );
}
