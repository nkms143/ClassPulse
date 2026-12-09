import React, { useCallback, useEffect, useState } from 'react';
import { Building2, Save } from 'lucide-react';
import { ApiError } from '../api/client';
import { settingsApi } from '../api/endpoints';
import { useToast } from '../components/Toast';
import { ErrorBanner, LoadingSkeleton } from '../components/ViewStates';
import { useAuth } from '../context/AuthContext';
import type { InstituteSettings } from '../types/api';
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
  }, [loadSettings]);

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
    </div>
  );
}
