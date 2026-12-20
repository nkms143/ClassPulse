import React, { useCallback, useEffect, useState } from 'react';
import {
  Building2,
  CalendarPlus,
  ExternalLink,
  MessageCircle,
  Plus,
  Power,
  Search,
  Users,
  Receipt,
  UserCheck,
} from 'lucide-react';
import { ApiError } from '../api/client';
import { superAdminApi } from '../api/endpoints';
import { Modal } from '../components/Modal';
import { useToast } from '../components/Toast';
import {
  EmptyState,
  ErrorBanner,
  LoadingSkeleton,
  PaginationBar,
  StatusBadge,
} from '../components/ViewStates';
import type {
  InstituteType,
  PlanStatus,
  SuperAdminCreateInstituteRequest,
  SuperAdminInstituteItem,
} from '../types/api';
import {
  EMAIL_REGEX,
  formatDateTimeIST,
  PHONE_CONTACT_REGEX,
  UPI_ID_REGEX,
} from '../utils/format';

export function SuperAdminPage() {
  const { showToast } = useToast();

  const [items, setItems] = useState<SuperAdminInstituteItem[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const pageSize = 20;

  const [search, setSearch] = useState('');
  const [planFilter, setPlanFilter] = useState<PlanStatus | ''>('');
  const [activeFilter, setActiveFilter] = useState<'' | 'true' | 'false'>('');

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);

  // Flow A: Onboard Institute Modal
  const [onboardOpen, setOnboardOpen] = useState(false);
  const [onboardSaving, setOnboardSaving] = useState(false);
  const [onboardError, setOnboardError] = useState<string | null>(null);
  const [onboardFieldErrors, setOnboardFieldErrors] = useState<Record<string, string>>({});
  const [onboardForm, setOnboardForm] = useState<SuperAdminCreateInstituteRequest>({
    institute_name: '',
    address: '',
    phone: '',
    upi_id: '',
    plan_status: 'Trial',
    trial_days: 14,
    admin_full_name: '',
    admin_email: '',
    admin_password: '',
  });

  // Extend Trial Modal
  const [extendTarget, setExtendTarget] = useState<SuperAdminInstituteItem | null>(null);
  const [extendDays, setExtendDays] = useState<number>(14);
  const [extendReason, setExtendReason] = useState('');
  const [extendSaving, setExtendSaving] = useState(false);
  const [extendError, setExtendError] = useState<string | null>(null);

  // Institute Mode Switch Modal (API-055)
  const [modeTarget, setModeTarget] = useState<SuperAdminInstituteItem | null>(null);
  const [nextMode, setNextMode] = useState<InstituteType>('school');
  const [modeSubmitting, setModeSubmitting] = useState(false);
  const [modeError, setModeError] = useState<string | null>(null);

  // Status Toggle Modal (Activate / Suspend)
  const [statusTarget, setStatusTarget] = useState<SuperAdminInstituteItem | null>(null);
  const [nextPlanStatus, setNextPlanStatus] = useState<'Active' | 'Trial' | 'Suspended'>('Active');
  const [statusReason, setStatusReason] = useState('');
  const [statusSaving, setStatusSaving] = useState(false);
  const [statusError, setStatusError] = useState<string | null>(null);

  const loadInstitutes = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await superAdminApi.listInstitutes({
        search: search.trim() || undefined,
        plan_status: planFilter || undefined,
        is_active: activeFilter === '' ? undefined : activeFilter === 'true',
        page,
        page_size: pageSize,
      });
      setItems(res.items);
      setTotal(res.total);
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }, [search, planFilter, activeFilter, page]);

  useEffect(() => {
    void loadInstitutes();
  }, [loadInstitutes]);

  const openOnboardModal = () => {
    setOnboardForm({
      institute_name: '',
      address: '',
      phone: '',
      upi_id: '',
      plan_status: 'Trial',
      trial_days: 14,
      admin_full_name: '',
      admin_email: '',
      admin_password: '',
    });
    setOnboardError(null);
    setOnboardFieldErrors({});
    setOnboardOpen(true);
  };

  const handleOnboardSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const errors: Record<string, string> = {};
    if (onboardForm.institute_name.trim().length < 2 || onboardForm.institute_name.trim().length > 150) {
      errors.institute_name = 'Institute name must be 2 to 150 characters.';
    }
    if (onboardForm.address.trim().length < 2 || onboardForm.address.trim().length > 500) {
      errors.address = 'Address must be 2 to 500 characters.';
    }
    if (!PHONE_CONTACT_REGEX.test(onboardForm.phone.trim())) {
      errors.phone = 'Phone must be 7 to 20 characters (digits, +, -, spaces, parentheses).';
    }
    if (!UPI_ID_REGEX.test(onboardForm.upi_id.trim())) {
      errors.upi_id = 'Enter a valid UPI ID (e.g. institute@oksbi).';
    }
    if (onboardForm.plan_status === 'Trial') {
      const td = Number(onboardForm.trial_days ?? 14);
      if (!Number.isInteger(td) || td < 1 || td > 365) {
        errors.trial_days = 'Trial days must be an integer between 1 and 365.';
      }
    }
    if (onboardForm.admin_full_name.trim().length < 2 || onboardForm.admin_full_name.trim().length > 120) {
      errors.admin_full_name = 'Admin name must be 2 to 120 characters.';
    }
    if (!EMAIL_REGEX.test(onboardForm.admin_email.trim())) {
      errors.admin_email = 'Enter a valid admin email address.';
    }
    if (onboardForm.admin_password.length < 8 || onboardForm.admin_password.length > 128) {
      errors.admin_password = 'Password must be 8 to 128 characters.';
    }

    if (Object.keys(errors).length > 0) {
      setOnboardFieldErrors(errors);
      setOnboardError('Please correct the highlighted fields.');
      return;
    }

    setOnboardSaving(true);
    setOnboardError(null);
    setOnboardFieldErrors({});
    try {
      const payload: SuperAdminCreateInstituteRequest = {
        institute_name: onboardForm.institute_name.trim(),
        address: onboardForm.address.trim(),
        phone: onboardForm.phone.trim(),
        upi_id: onboardForm.upi_id.trim(),
        plan_status: onboardForm.plan_status,
        ...(onboardForm.plan_status === 'Trial'
          ? { trial_days: Number(onboardForm.trial_days ?? 14) }
          : {}),
        admin_full_name: onboardForm.admin_full_name.trim(),
        admin_email: onboardForm.admin_email.trim().toLowerCase(),
        admin_password: onboardForm.admin_password,
      };
      const created = await superAdminApi.createInstitute(payload);
      showToast(`Onboarded "${created.institute.institute_name}" successfully.`, 'success');
      setOnboardOpen(false);
      await loadInstitutes();
    } catch (err) {
      if (err instanceof ApiError) {
        setOnboardError(err.message);
        setOnboardFieldErrors(err.fieldErrors);
      } else {
        setOnboardError('Failed to onboard institute.');
      }
    } finally {
      setOnboardSaving(false);
    }
  };

  const openStatusModal = (inst: SuperAdminInstituteItem) => {
    const currentlySuspended = !inst.is_active || inst.plan_status === 'Suspended';
    setStatusTarget(inst);
    setNextPlanStatus(currentlySuspended ? 'Active' : 'Suspended');
    setStatusReason('');
    setStatusError(null);
  };

  const handleStatusSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!statusTarget) return;

    const nextActive = nextPlanStatus !== 'Suspended';
    setStatusSaving(true);
    setStatusError(null);
    try {
      await superAdminApi.updateInstituteStatus(statusTarget.id, {
        plan_status: nextPlanStatus,
        is_active: nextActive,
        reason: statusReason.trim() || undefined,
      });
      showToast(
        `${statusTarget.institute_name} updated to ${nextPlanStatus}.`,
        'success',
      );
      setStatusTarget(null);
      await loadInstitutes();
    } catch (err) {
      if (err instanceof ApiError) {
        setStatusError(err.message);
      } else {
        setStatusError('Failed to update institute status.');
      }
    } finally {
      setStatusSaving(false);
    }
  };

  const openExtendModal = (inst: SuperAdminInstituteItem) => {
    setExtendTarget(inst);
    setExtendDays(14);
    setExtendReason('');
    setExtendError(null);
  };

  const openModeModal = (inst: SuperAdminInstituteItem) => {
    const current = inst.institute_type ?? 'tuition';
    setModeTarget(inst);
    setNextMode(current === 'tuition' ? 'school' : 'tuition');
    setModeError(null);
  };

  const handleModeSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!modeTarget) return;
    setModeSubmitting(true);
    setModeError(null);
    try {
      const updated = await superAdminApi.updateInstituteType(modeTarget.id, {
        institute_type: nextMode,
      });
      setItems((prev) =>
        prev.map((item) =>
          item.id === updated.id ? { ...item, institute_type: updated.institute_type } : item,
        ),
      );
      showToast(
        `${updated.institute_name} switched to ${updated.institute_type === 'school' ? 'School Mode' : 'Tuition Mode'}.`,
        'success',
      );
      setModeTarget(null);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setModeError(
          err.message ||
            'Cannot downgrade from School to Tuition while non-system fee heads or non-Tuition receipts exist.',
        );
      } else if (err instanceof ApiError) {
        setModeError(err.message);
      } else {
        setModeError('Unable to update institute mode.');
      }
    } finally {
      setModeSubmitting(false);
    }
  };

  const handleExtendSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!extendTarget) return;
    if (!Number.isInteger(extendDays) || extendDays < 1 || extendDays > 365) {
      setExtendError('Extend days must be between 1 and 365.');
      return;
    }

    setExtendSaving(true);
    setExtendError(null);
    try {
      await superAdminApi.extendInstituteTrial(extendTarget.id, {
        extend_days: extendDays,
        reason: extendReason.trim() || undefined,
      });
      showToast(`Extended trial for ${extendTarget.institute_name} by ${extendDays} days.`, 'success');
      setExtendTarget(null);
      await loadInstitutes();
    } catch (err) {
      if (err instanceof ApiError) {
        setExtendError(err.message);
      } else {
        setExtendError('Failed to extend trial.');
      }
    } finally {
      setExtendSaving(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h1 className="text-xl sm:text-2xl font-bold text-slate-900">
            Super Admin — Enrolled Institutes
          </h1>
          <p className="text-sm text-slate-600">
            Onboard institutes, manage trial &amp; subscription lifecycles, and view privacy-safe usage counts.
          </p>
        </div>
        <button
          type="button"
          onClick={openOnboardModal}
          className="inline-flex items-center justify-center gap-2 rounded-xl bg-brand-600 px-4 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 shadow-sm transition-colors shrink-0"
        >
          <Plus className="h-4 w-4" />
          Onboard Institute
        </button>
      </div>

      {/* Filters */}
      <div className="rounded-xl border border-slate-200 bg-white p-3 sm:p-4 shadow-sm grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        <div className="relative sm:col-span-2">
          <Search className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="search"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPage(1);
            }}
            placeholder="Search institute name or phone..."
            aria-label="Search institutes"
            className="w-full rounded-xl border border-slate-300 pl-10 pr-3.5 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
          />
        </div>

        <select
          value={planFilter}
          onChange={(e) => {
            setPlanFilter(e.target.value as PlanStatus | '');
            setPage(1);
          }}
          aria-label="Filter by plan status"
          className="w-full rounded-xl border border-slate-300 px-3 min-h-[44px] text-sm bg-white focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
        >
          <option value="">All Plans</option>
          <option value="Trial">Trial</option>
          <option value="Active">Active</option>
          <option value="Suspended">Suspended</option>
        </select>

        <select
          value={activeFilter}
          onChange={(e) => {
            setActiveFilter(e.target.value as '' | 'true' | 'false');
            setPage(1);
          }}
          aria-label="Filter by active status"
          className="w-full rounded-xl border border-slate-300 px-3 min-h-[44px] text-sm bg-white focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
        >
          <option value="">All Statuses</option>
          <option value="true">Active Only</option>
          <option value="false">Inactive Only</option>
        </select>
      </div>

      {/* Content */}
      {loading ? (
        <LoadingSkeleton rows={5} cards={0} />
      ) : error ? (
        <ErrorBanner
          error={error}
          title="Unable to load enrolled institutes"
          onRetry={() => void loadInstitutes()}
        />
      ) : items.length === 0 ? (
        <EmptyState
          icon={Building2}
          title="No institutes found"
          description={
            search || planFilter || activeFilter
              ? 'No enrolled institutes match your current search or filter criteria.'
              : 'Onboard your first tuition institute to get started.'
          }
          actionLabel="+ Onboard Institute"
          onAction={openOnboardModal}
        />
      ) : (
        <div className="space-y-4">
          {/* Desktop Table (>=1024px) */}
          <div className="hidden lg:block rounded-xl border border-slate-200 bg-white shadow-sm overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-slate-200 bg-slate-50/80 text-xs font-semibold uppercase tracking-wide text-slate-600">
                  <th className="py-3.5 px-4">Institute</th>
                  <th className="py-3.5 px-4">Plan &amp; Status</th>
                  <th className="py-3.5 px-4">Trial Ends</th>
                  <th className="py-3.5 px-4">Usage Counts</th>
                  <th className="py-3.5 px-4 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 text-sm">
                {items.map((inst) => {
                  const isSuspended = !inst.is_active || inst.plan_status === 'Suspended';
                  return (
                    <tr key={inst.id} className="hover:bg-slate-50/70">
                      <td className="py-3.5 px-4 align-top">
                        <p className="font-semibold text-slate-900">{inst.institute_name}</p>
                        <div className="mt-1 flex items-center gap-2 text-xs text-slate-600">
                          <span>{inst.phone}</span>
                          <a
                            href={inst.whatsapp_contact_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-700 hover:bg-emerald-100"
                          >
                            <MessageCircle className="h-3.5 w-3.5" />
                            WhatsApp
                            <ExternalLink className="h-3 w-3" />
                          </a>
                        </div>
                      </td>
                      <td className="py-3.5 px-4 align-top">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <StatusBadge value={inst.plan_status} />
                          <StatusBadge
                            value={inst.is_active ? 'Active' : 'Inactive'}
                            label={inst.is_active ? 'Enabled' : 'Disabled'}
                          />
                        </div>
                      </td>
                      <td className="py-3.5 px-4 align-top text-slate-700 whitespace-nowrap">
                        {inst.trial_ends_at ? formatDateTimeIST(inst.trial_ends_at) : '—'}
                      </td>
                      <td className="py-3.5 px-4 align-top">
                        <div className="flex flex-wrap gap-3 text-xs text-slate-700">
                          <span className="inline-flex items-center gap-1" title="Active Students">
                            <Users className="h-3.5 w-3.5 text-slate-400" />
                            <strong className="font-semibold">{inst.active_student_count}</strong> students
                          </span>
                          <span className="inline-flex items-center gap-1" title="Staff Users">
                            <UserCheck className="h-3.5 w-3.5 text-slate-400" />
                            <strong className="font-semibold">{inst.staff_user_count}</strong> staff
                          </span>
                          <span className="inline-flex items-center gap-1" title="Total Receipts">
                            <Receipt className="h-3.5 w-3.5 text-slate-400" />
                            <strong className="font-semibold">{inst.total_receipt_count}</strong> receipts
                          </span>
                        </div>
                      </td>
                      <td className="py-3.5 px-4 align-top">
                        <div className="flex items-center justify-end gap-2">
                          <button
                            type="button"
                            onClick={() => openModeModal(inst)}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-200 bg-indigo-50 px-3 min-h-[44px] text-xs font-semibold text-indigo-800 hover:bg-indigo-100"
                          >
                            Mode: {(inst.institute_type ?? 'tuition') === 'school' ? 'School' : 'Tuition'}
                          </button>
                          <button
                            type="button"
                            onClick={() => openExtendModal(inst)}
                            disabled={isSuspended}
                            title={
                              isSuspended
                                ? 'Reactivate suspended institute before extending trial'
                                : 'Extend trial period'
                            }
                            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 min-h-[44px] text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-40 disabled:cursor-not-allowed"
                          >
                            <CalendarPlus className="h-4 w-4 text-brand-600" />
                            Extend Trial
                          </button>
                          <button
                            type="button"
                            onClick={() => openStatusModal(inst)}
                            className={`inline-flex items-center gap-1.5 rounded-lg border px-3 min-h-[44px] text-xs font-semibold transition-colors ${
                              isSuspended
                                ? 'border-emerald-300 bg-emerald-50 text-emerald-800 hover:bg-emerald-100'
                                : 'border-rose-300 bg-rose-50 text-rose-800 hover:bg-rose-100'
                            }`}
                          >
                            <Power className="h-4 w-4" />
                            {isSuspended ? 'Activate' : 'Suspend'}
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* Mobile / Tablet Cards (<1024px) */}
          <div className="lg:hidden space-y-3">
            {items.map((inst) => {
              const isSuspended = !inst.is_active || inst.plan_status === 'Suspended';
              return (
                <div
                  key={inst.id}
                  className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm space-y-3"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <h3 className="text-base font-semibold text-slate-900 break-words">
                        {inst.institute_name}
                      </h3>
                      <p className="text-xs text-slate-600 mt-0.5">{inst.phone}</p>
                    </div>
                    <div className="flex flex-wrap gap-1 shrink-0">
                      <StatusBadge value={inst.plan_status} />
                    </div>
                  </div>

                  <div className="grid grid-cols-3 gap-2 rounded-lg bg-slate-50 p-2.5 text-center">
                    <div>
                      <p className="text-[11px] text-slate-500">Students</p>
                      <p className="text-sm font-bold text-slate-900">{inst.active_student_count}</p>
                    </div>
                    <div>
                      <p className="text-[11px] text-slate-500">Staff</p>
                      <p className="text-sm font-bold text-slate-900">{inst.staff_user_count}</p>
                    </div>
                    <div>
                      <p className="text-[11px] text-slate-500">Receipts</p>
                      <p className="text-sm font-bold text-slate-900">{inst.total_receipt_count}</p>
                    </div>
                  </div>

                  <div className="flex items-center justify-between text-xs text-slate-600">
                    <span>Trial Ends:</span>
                    <span className="font-medium text-slate-800">
                      {inst.trial_ends_at ? formatDateTimeIST(inst.trial_ends_at) : '—'}
                    </span>
                  </div>

                  <div className="flex flex-col sm:flex-row gap-2 pt-1">
                    <a
                      href={inst.whatsapp_contact_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-emerald-200 bg-emerald-50 px-3 min-h-[44px] text-xs font-semibold text-emerald-700 hover:bg-emerald-100"
                    >
                      <MessageCircle className="h-4 w-4" />
                      WhatsApp Contact
                    </a>
                    <button
                      type="button"
                      onClick={() => openModeModal(inst)}
                      className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-indigo-200 bg-indigo-50 px-3 min-h-[44px] text-xs font-semibold text-indigo-800 hover:bg-indigo-100"
                    >
                      Mode: {(inst.institute_type ?? 'tuition') === 'school' ? 'School' : 'Tuition'}
                    </button>
                    <button
                      type="button"
                      onClick={() => openExtendModal(inst)}
                      disabled={isSuspended}
                      className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                    >
                      <CalendarPlus className="h-4 w-4 text-brand-600" />
                      Extend Trial
                    </button>
                    <button
                      type="button"
                      onClick={() => openStatusModal(inst)}
                      className={`inline-flex items-center justify-center gap-1.5 rounded-xl border px-3 min-h-[44px] text-xs font-semibold ${
                        isSuspended
                          ? 'border-emerald-300 bg-emerald-50 text-emerald-800'
                          : 'border-rose-300 bg-rose-50 text-rose-800'
                      }`}
                    >
                      <Power className="h-4 w-4" />
                      {isSuspended ? 'Activate' : 'Suspend'}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>

          <PaginationBar
            page={page}
            pageSize={pageSize}
            total={total}
            onPageChange={setPage}
          />
        </div>
      )}

      {/* Flow A: Onboard Institute Modal */}
      <Modal
        isOpen={onboardOpen}
        onClose={() => setOnboardOpen(false)}
        title="Onboard New Institute (Flow A)"
        subtitle="Creates the institute and its initial Admin user in a single atomic transaction."
        maxWidthClass="max-w-2xl"
      >
        <form onSubmit={handleOnboardSubmit} className="space-y-4" noValidate>
          {onboardError && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800">
              {onboardError}
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div className="sm:col-span-2">
              <label className="block text-sm font-medium text-slate-700 mb-1">
                Institute Name <span className="text-rose-600">*</span>
              </label>
              <input
                type="text"
                required
                maxLength={150}
                value={onboardForm.institute_name}
                onChange={(e) =>
                  setOnboardForm((p) => ({ ...p, institute_name: e.target.value }))
                }
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
              />
              {onboardFieldErrors.institute_name && (
                <p className="mt-1 text-xs text-rose-600">{onboardFieldErrors.institute_name}</p>
              )}
            </div>

            <div>
              <label className="block text-sm font-medium text-slate-700 mb-1">
                Phone <span className="text-rose-600">*</span>
              </label>
              <input
                type="tel"
                required
                maxLength={20}
                value={onboardForm.phone}
                onChange={(e) => setOnboardForm((p) => ({ ...p, phone: e.target.value }))}
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
              />
              {onboardFieldErrors.phone && (
                <p className="mt-1 text-xs text-rose-600">{onboardFieldErrors.phone}</p>
              )}
            </div>

            <div>
              <label className="block text-sm font-medium text-slate-700 mb-1">
                UPI ID <span className="text-rose-600">*</span>
              </label>
              <input
                type="text"
                required
                maxLength={120}
                value={onboardForm.upi_id}
                onChange={(e) => setOnboardForm((p) => ({ ...p, upi_id: e.target.value }))}
                placeholder="institute@oksbi"
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
              />
              {onboardFieldErrors.upi_id && (
                <p className="mt-1 text-xs text-rose-600">{onboardFieldErrors.upi_id}</p>
              )}
            </div>

            <div className="sm:col-span-2">
              <label className="block text-sm font-medium text-slate-700 mb-1">
                Address <span className="text-rose-600">*</span>
              </label>
              <textarea
                rows={2}
                required
                maxLength={500}
                value={onboardForm.address}
                onChange={(e) => setOnboardForm((p) => ({ ...p, address: e.target.value }))}
                className="w-full rounded-xl border border-slate-300 px-3.5 py-2 text-sm"
              />
              {onboardFieldErrors.address && (
                <p className="mt-1 text-xs text-rose-600">{onboardFieldErrors.address}</p>
              )}
            </div>

            <div>
              <label className="block text-sm font-medium text-slate-700 mb-1">
                Initial Plan <span className="text-rose-600">*</span>
              </label>
              <select
                value={onboardForm.plan_status}
                onChange={(e) =>
                  setOnboardForm((p) => ({
                    ...p,
                    plan_status: e.target.value as 'Active' | 'Trial',
                  }))
                }
                className="w-full rounded-xl border border-slate-300 px-3 min-h-[44px] text-sm bg-white"
              >
                <option value="Trial">Trial (14-Day Default)</option>
                <option value="Active">Active (Paid)</option>
              </select>
            </div>

            {onboardForm.plan_status === 'Trial' && (
              <div>
                <label className="block text-sm font-medium text-slate-700 mb-1">
                  Trial Days (1–365)
                </label>
                <input
                  type="number"
                  min={1}
                  max={365}
                  value={onboardForm.trial_days ?? 14}
                  onChange={(e) =>
                    setOnboardForm((p) => ({
                      ...p,
                      trial_days: parseInt(e.target.value || '14', 10),
                    }))
                  }
                  className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
                />
                {onboardFieldErrors.trial_days && (
                  <p className="mt-1 text-xs text-rose-600">{onboardFieldErrors.trial_days}</p>
                )}
              </div>
            )}
          </div>

          <div className="pt-3 border-t border-slate-200 grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div className="sm:col-span-2">
              <h3 className="text-sm font-semibold text-slate-900">Initial Admin Account</h3>
            </div>
            <div>
              <label className="block text-sm font-medium text-slate-700 mb-1">
                Admin Full Name <span className="text-rose-600">*</span>
              </label>
              <input
                type="text"
                required
                maxLength={120}
                value={onboardForm.admin_full_name}
                onChange={(e) =>
                  setOnboardForm((p) => ({ ...p, admin_full_name: e.target.value }))
                }
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
              />
              {onboardFieldErrors.admin_full_name && (
                <p className="mt-1 text-xs text-rose-600">{onboardFieldErrors.admin_full_name}</p>
              )}
            </div>

            <div>
              <label className="block text-sm font-medium text-slate-700 mb-1">
                Admin Email <span className="text-rose-600">*</span>
              </label>
              <input
                type="email"
                required
                maxLength={255}
                value={onboardForm.admin_email}
                onChange={(e) =>
                  setOnboardForm((p) => ({ ...p, admin_email: e.target.value }))
                }
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
              />
              {onboardFieldErrors.admin_email && (
                <p className="mt-1 text-xs text-rose-600">{onboardFieldErrors.admin_email}</p>
              )}
            </div>

            <div className="sm:col-span-2">
              <label className="block text-sm font-medium text-slate-700 mb-1">
                Temporary Password (min 8 chars) <span className="text-rose-600">*</span>
              </label>
              <input
                type="password"
                required
                minLength={8}
                maxLength={128}
                value={onboardForm.admin_password}
                onChange={(e) =>
                  setOnboardForm((p) => ({ ...p, admin_password: e.target.value }))
                }
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
              />
              {onboardFieldErrors.admin_password && (
                <p className="mt-1 text-xs text-rose-600">{onboardFieldErrors.admin_password}</p>
              )}
            </div>
          </div>

          <div className="flex flex-col-reverse sm:flex-row justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setOnboardOpen(false)}
              className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={onboardSaving}
              className="rounded-xl bg-brand-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
            >
              {onboardSaving ? 'Onboarding...' : 'Onboard Institute'}
            </button>
          </div>
        </form>
      </Modal>

      {/* Activate / Suspend Status Modal */}
      <Modal
        isOpen={Boolean(statusTarget)}
        onClose={() => setStatusTarget(null)}
        title={
          statusTarget && (!statusTarget.is_active || statusTarget.plan_status === 'Suspended')
            ? 'Activate Institute'
            : 'Suspend Institute'
        }
        subtitle={statusTarget?.institute_name}
      >
        <form onSubmit={handleStatusSubmit} className="space-y-4">
          {statusError && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800">
              {statusError}
            </div>
          )}

          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1">
              Target Plan Status
            </label>
            <select
              value={nextPlanStatus}
              onChange={(e) =>
                setNextPlanStatus(e.target.value as 'Active' | 'Trial' | 'Suspended')
              }
              className="w-full rounded-xl border border-slate-300 px-3 min-h-[44px] text-sm bg-white"
            >
              <option value="Active">Active (Full Access)</option>
              <option value="Trial">Trial</option>
              <option value="Suspended">Suspended (Lockout Tenant Users)</option>
            </select>
          </div>

          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1">
              Reason (optional)
            </label>
            <textarea
              rows={2}
              maxLength={500}
              value={statusReason}
              onChange={(e) => setStatusReason(e.target.value)}
              placeholder="e.g., Subscription payment verified / Non-payment lockout"
              className="w-full rounded-xl border border-slate-300 px-3.5 py-2 text-sm"
            />
          </div>

          <div className="flex flex-col-reverse sm:flex-row justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setStatusTarget(null)}
              className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={statusSaving}
              className={`rounded-xl px-5 min-h-[44px] text-sm font-semibold text-white disabled:opacity-60 ${
                nextPlanStatus === 'Suspended'
                  ? 'bg-rose-600 hover:bg-rose-700'
                  : 'bg-emerald-600 hover:bg-emerald-700'
              }`}
            >
              {statusSaving ? 'Updating...' : 'Confirm Status Update'}
            </button>
          </div>
        </form>
      </Modal>

      {/* Extend Trial Modal */}
      <Modal
        isOpen={Boolean(extendTarget)}
        onClose={() => setExtendTarget(null)}
        title="Extend Institute Trial"
        subtitle={extendTarget?.institute_name}
      >
        <form onSubmit={handleExtendSubmit} className="space-y-4">
          {extendError && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800">
              {extendError}
            </div>
          )}

          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1">
              Extend By (Days, 1–365) <span className="text-rose-600">*</span>
            </label>
            <input
              type="number"
              required
              min={1}
              max={365}
              value={extendDays}
              onChange={(e) => setExtendDays(parseInt(e.target.value || '14', 10))}
              className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
            />
          </div>

          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1">
              Reason (optional)
            </label>
            <textarea
              rows={2}
              maxLength={500}
              value={extendReason}
              onChange={(e) => setExtendReason(e.target.value)}
              placeholder="e.g., Extended onboarding evaluation"
              className="w-full rounded-xl border border-slate-300 px-3.5 py-2 text-sm"
            />
          </div>

          <div className="flex flex-col-reverse sm:flex-row justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setExtendTarget(null)}
              className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={extendSaving}
              className="rounded-xl bg-brand-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
            >
              {extendSaving ? 'Extending...' : 'Extend Trial'}
            </button>
          </div>
        </form>
      </Modal>

      {/* Institute Mode Switch Modal (API-055) */}
      <Modal
        isOpen={Boolean(modeTarget)}
        onClose={() => setModeTarget(null)}
        title="Switch Institute Mode"
        subtitle={modeTarget?.institute_name}
      >
        <form onSubmit={handleModeSubmit} className="space-y-4">
          {modeError && (
            <div
              role="alert"
              className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800"
            >
              {modeError}
            </div>
          )}

          <p className="text-xs text-slate-600">
            <strong>Tuition Mode</strong> uses &ldquo;Batch / Class Supervisor&rdquo; terminology and
            locks fee heads to the system Tuition Fee. <strong>School Mode</strong> enables
            &ldquo;Class &amp; Section / Class Teacher&rdquo; terminology and configurable fee heads.
          </p>

          <div>
            <label htmlFor="sa-inst-mode" className="block text-sm font-medium text-slate-700 mb-1">
              Institute Mode
            </label>
            <select
              id="sa-inst-mode"
              value={nextMode}
              onChange={(e) => setNextMode(e.target.value as InstituteType)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
            >
              <option value="tuition">Tuition Mode</option>
              <option value="school">School Mode</option>
            </select>
          </div>

          <div className="flex flex-col-reverse sm:flex-row sm:justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setModeTarget(null)}
              disabled={modeSubmitting}
              className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-medium text-slate-700"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={modeSubmitting}
              className="rounded-xl bg-brand-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
            >
              {modeSubmitting ? 'Updating Mode...' : 'Save Mode'}
            </button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
