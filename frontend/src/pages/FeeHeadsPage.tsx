import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertCircle,
  Edit3,
  Layers,
  Plus,
  Power,
  Shield,
  SlidersHorizontal,
} from 'lucide-react';
import { ApiError } from '../api/client';
import { feeHeadsApi, studentFeeOverridesApi, studentsApi } from '../api/endpoints';
import { Modal } from '../components/Modal';
import { useToast } from '../components/Toast';
import {
  EmptyState,
  ErrorBanner,
  LoadingSkeleton,
  StatusBadge,
} from '../components/ViewStates';
import { useAuth } from '../context/AuthContext';
import type { FeeHead, StudentFeeOverride, StudentItem } from '../types/api';
import { formatDisplayDate } from '../utils/dateFormat';
import { currentMonthIST, formatINR } from '../utils/format';

export function FeeHeadsPage() {
  const { user } = useAuth();
  const { showToast } = useToast();
  const isSchoolMode = user?.institute_type === 'school';

  const [activeTab, setActiveTab] = useState<'heads' | 'overrides'>('heads');

  // Fee Heads state
  const [feeHeads, setFeeHeads] = useState<FeeHead[]>([]);
  const [headsLoading, setHeadsLoading] = useState(true);
  const [headsError, setHeadsError] = useState<unknown>(null);

  const [headModalOpen, setHeadModalOpen] = useState(false);
  const [editingHead, setEditingHead] = useState<FeeHead | null>(null);
  const [headName, setHeadName] = useState('');
  const [defaultAmount, setDefaultAmount] = useState('');
  const [isMonthly, setIsMonthly] = useState(true);
  const [headSubmitting, setHeadSubmitting] = useState(false);
  const [headFormError, setHeadFormError] = useState<string | null>(null);

  // Student Fee Overrides state
  const [overrides, setOverrides] = useState<StudentFeeOverride[]>([]);
  const [students, setStudents] = useState<StudentItem[]>([]);
  const [overridesLoading, setOverridesLoading] = useState(false);
  const [overridesError, setOverridesError] = useState<unknown>(null);
  const [filterStudentId, setFilterStudentId] = useState('');
  const [filterFeeHeadId, setFilterFeeHeadId] = useState('');

  const [overrideModalOpen, setOverrideModalOpen] = useState(false);
  const [editingOverride, setEditingOverride] = useState<StudentFeeOverride | null>(null);
  const [ovStudentId, setOvStudentId] = useState('');
  const [ovFeeHeadId, setOvFeeHeadId] = useState('');
  const [ovAmount, setOvAmount] = useState('');
  const [ovEffectiveFrom, setOvEffectiveFrom] = useState(`${currentMonthIST()}-01`);
  const [ovEnrolled, setOvEnrolled] = useState(true);
  const [ovSubmitting, setOvSubmitting] = useState(false);
  const [ovFormError, setOvFormError] = useState<string | null>(null);

  const loadFeeHeads = useCallback(async () => {
    setHeadsLoading(true);
    setHeadsError(null);
    try {
      const res = await feeHeadsApi.list();
      setFeeHeads(res.items);
    } catch (err) {
      setHeadsError(err);
    } finally {
      setHeadsLoading(false);
    }
  }, []);

  const loadOverrides = useCallback(async () => {
    setOverridesLoading(true);
    setOverridesError(null);
    try {
      const [ovRes, stRes] = await Promise.all([
        studentFeeOverridesApi.list({
          student_id: filterStudentId || undefined,
          fee_head_id: filterFeeHeadId || undefined,
        }),
        studentsApi.list({ status: 'Active', page: 1, page_size: 100 }),
      ]);
      setOverrides(ovRes.items);
      setStudents(stRes.items);
    } catch (err) {
      setOverridesError(err);
    } finally {
      setOverridesLoading(false);
    }
  }, [filterStudentId, filterFeeHeadId]);

  useEffect(() => {
    void loadFeeHeads();
  }, [loadFeeHeads]);

  useEffect(() => {
    if (activeTab === 'overrides') {
      void loadOverrides();
    }
  }, [activeTab, loadOverrides]);

  const assignableFeeHeads = useMemo(
    () => feeHeads.filter((fh) => !fh.is_system_default && fh.is_active),
    [feeHeads],
  );

  const studentNameMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const s of students) {
      map.set(s.id, `${s.full_name} (${s.student_code})`);
    }
    return map;
  }, [students]);

  const openCreateHead = () => {
    setEditingHead(null);
    setHeadName('');
    setDefaultAmount('');
    setIsMonthly(true);
    setHeadFormError(null);
    setHeadModalOpen(true);
  };

  const openEditHead = (fh: FeeHead) => {
    setEditingHead(fh);
    setHeadName(fh.head_name);
    setDefaultAmount(String(fh.default_amount));
    setIsMonthly(fh.is_monthly);
    setHeadFormError(null);
    setHeadModalOpen(true);
  };

  const handleHeadSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanName = headName.trim();
    const amt = Number(defaultAmount);
    if (cleanName.length < 2 || cleanName.length > 100) {
      setHeadFormError('Fee head name must be 2 to 100 characters.');
      return;
    }
    if (!Number.isFinite(amt) || amt <= 0 || amt > 1000000) {
      setHeadFormError('Default amount must be greater than ₹0 and at most ₹10,00,000.');
      return;
    }
    setHeadSubmitting(true);
    setHeadFormError(null);
    try {
      if (editingHead) {
        await feeHeadsApi.update(editingHead.id, {
          head_name: cleanName,
          default_amount: Number(amt.toFixed(2)),
        });
        showToast('Fee head updated.', 'success');
      } else {
        await feeHeadsApi.create({
          head_name: cleanName,
          default_amount: Number(amt.toFixed(2)),
          is_monthly: isMonthly,
        });
        showToast('Fee head created.', 'success');
      }
      setHeadModalOpen(false);
      await loadFeeHeads();
    } catch (err) {
      setHeadFormError(err instanceof ApiError ? err.message : 'Unable to save fee head.');
    } finally {
      setHeadSubmitting(false);
    }
  };

  const handleToggleHeadActive = async (fh: FeeHead) => {
    if (fh.is_system_default) return;
    try {
      await feeHeadsApi.update(fh.id, { is_active: !fh.is_active });
      showToast(`${fh.head_name} ${fh.is_active ? 'deactivated' : 'reactivated'}.`, 'success');
      await loadFeeHeads();
    } catch (err) {
      showToast(err instanceof ApiError ? err.message : 'Unable to update fee head.', 'error');
    }
  };

  const openCreateOverride = () => {
    const firstHead = assignableFeeHeads[0];
    setEditingOverride(null);
    setOvStudentId(students[0]?.id ?? '');
    setOvFeeHeadId(firstHead?.id ?? '');
    setOvAmount(firstHead ? String(firstHead.default_amount) : '');
    setOvEffectiveFrom(`${currentMonthIST()}-01`);
    setOvEnrolled(true);
    setOvFormError(null);
    setOverrideModalOpen(true);
  };

  const openEditOverride = (ov: StudentFeeOverride) => {
    setEditingOverride(ov);
    setOvStudentId(ov.student_id);
    setOvFeeHeadId(ov.fee_head_id);
    setOvAmount(String(ov.amount));
    setOvEffectiveFrom(ov.effective_from);
    setOvEnrolled(ov.is_enrolled);
    setOvFormError(null);
    setOverrideModalOpen(true);
  };

  const handleOverrideSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const amt = Number(ovAmount);
    if (!Number.isFinite(amt) || amt <= 0 || amt > 1000000) {
      setOvFormError('Amount must be greater than ₹0 and at most ₹10,00,000.');
      return;
    }
    setOvSubmitting(true);
    setOvFormError(null);
    try {
      if (editingOverride) {
        await studentFeeOverridesApi.update(editingOverride.id, {
          is_enrolled: ovEnrolled,
          amount: Number(amt.toFixed(2)),
        });
        showToast('Student fee override updated.', 'success');
      } else {
        if (!ovStudentId || !ovFeeHeadId) {
          setOvFormError('Select both a student and a fee head.');
          setOvSubmitting(false);
          return;
        }
        if (!/^[0-9]{4}-(0[1-9]|1[0-2])-01$/.test(ovEffectiveFrom)) {
          setOvFormError('Effective From must be the 1st of a month (YYYY-MM-01).');
          setOvSubmitting(false);
          return;
        }
        await studentFeeOverridesApi.create({
          student_id: ovStudentId,
          fee_head_id: ovFeeHeadId,
          is_enrolled: ovEnrolled,
          amount: Number(amt.toFixed(2)),
          effective_from: ovEffectiveFrom,
        });
        showToast('Student fee override created.', 'success');
      }
      setOverrideModalOpen(false);
      await loadOverrides();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        if (editingOverride) {
          setOvFormError(
            `${err.message} Because this override applies to a billed or past month, create a new prospective effective-dated override instead.`,
          );
        } else {
          setOvFormError(
            `Cannot create backdated or already-receipted override: ${err.message} Choose the 1st of the current IST month (${currentMonthIST()}-01) or a future unbilled month/session.`,
          );
        }
      } else {
        setOvFormError(err instanceof ApiError ? err.message : 'Unable to save override.');
      }
    } finally {
      setOvSubmitting(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Fee Heads &amp; Overrides</h1>
          <p className="text-sm text-slate-600 mt-0.5">
            Configure school fee heads and opt-in effective-dated monthly student enrollments
          </p>
        </div>

        <div className="flex rounded-xl bg-slate-200/70 p-1 self-start sm:self-auto">
          <button
            type="button"
            onClick={() => setActiveTab('heads')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-4 min-h-[44px] text-sm font-semibold transition-colors ${
              activeTab === 'heads'
                ? 'bg-white text-slate-900 shadow-sm'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            <Layers className="h-4 w-4" />
            Fee Heads
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('overrides')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-4 min-h-[44px] text-sm font-semibold transition-colors ${
              activeTab === 'overrides'
                ? 'bg-white text-slate-900 shadow-sm'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            <SlidersHorizontal className="h-4 w-4" />
            Student Overrides
          </button>
        </div>
      </div>

      {!isSchoolMode && (
        <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900 flex items-start gap-2.5">
          <AlertCircle className="h-5 w-5 text-amber-600 shrink-0 mt-0.5" />
          <span>
            This institute is currently in <strong>Tuition Mode</strong>. Only the system{' '}
            <strong>Tuition Fee</strong> head is active. Ask a Super Admin to switch to{' '}
            <strong>School Mode</strong> to create custom fee heads.
          </span>
        </div>
      )}

      {/* TAB 1: FEE HEADS */}
      {activeTab === 'heads' && (
        <div className="space-y-4">
          {isSchoolMode && (
            <div className="flex justify-end">
              <button
                type="button"
                onClick={openCreateHead}
                className="inline-flex items-center gap-2 rounded-xl bg-brand-600 px-4 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700"
              >
                <Plus className="h-4 w-4" />
                New Fee Head
              </button>
            </div>
          )}

          {headsLoading && <LoadingSkeleton rows={4} cards={0} />}
          {!headsLoading && headsError != null && (
            <ErrorBanner error={headsError} title="Unable to load fee heads" onRetry={loadFeeHeads} />
          )}
          {!headsLoading && !headsError && feeHeads.length === 0 && (
            <EmptyState
              icon={Layers}
              title="No fee heads configured"
              description="Create configurable fee heads in School Mode to collect additional fees."
            />
          )}
          {!headsLoading && !headsError && feeHeads.length > 0 && (
            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
              <div className="hidden md:block overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                    <tr>
                      <th className="py-2.5 pr-3">Fee Head</th>
                      <th className="py-2.5 px-3">Billing Type</th>
                      <th className="py-2.5 px-3 text-right">Default Amount</th>
                      <th className="py-2.5 px-3">Status</th>
                      <th className="py-2.5 pl-3 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {feeHeads.map((fh) => (
                      <tr key={fh.id}>
                        <td className="py-3 pr-3">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-semibold text-slate-900">{fh.head_name}</span>
                            {fh.is_system_default && (
                              <span className="inline-flex items-center gap-1 rounded-full bg-indigo-50 border border-indigo-200 px-2 py-0.5 text-[11px] font-semibold text-indigo-700">
                                <Shield className="h-3 w-3" />
                                System Default
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="py-3 px-3 text-slate-600">
                          {fh.is_monthly
                            ? 'Monthly (Recurring)'
                            : 'One-Time / Term / Annual (Pay on Demand)'}
                        </td>
                        <td className="py-3 px-3 text-right font-semibold text-slate-900">
                          {formatINR(fh.default_amount)}
                        </td>
                        <td className="py-3 px-3">
                          <StatusBadge value={fh.is_active ? 'Active' : 'Inactive'} />
                        </td>
                        <td className="py-3 pl-3 text-right">
                          <div className="inline-flex items-center gap-2">
                            <button
                              type="button"
                              onClick={() => openEditHead(fh)}
                              className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 min-h-[38px] text-xs font-semibold text-slate-700 hover:bg-slate-100"
                            >
                              <Edit3 className="h-3.5 w-3.5" />
                              Edit
                            </button>
                            {!fh.is_system_default && (
                              <button
                                type="button"
                                onClick={() => void handleToggleHeadActive(fh)}
                                className={`inline-flex items-center gap-1 rounded-lg border px-3 min-h-[38px] text-xs font-semibold ${
                                  fh.is_active
                                    ? 'border-amber-300 bg-amber-50 text-amber-800 hover:bg-amber-100'
                                    : 'border-emerald-300 bg-emerald-50 text-emerald-800 hover:bg-emerald-100'
                                }`}
                              >
                                <Power className="h-3.5 w-3.5" />
                                {fh.is_active ? 'Deactivate' : 'Activate'}
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="md:hidden space-y-3">
                {feeHeads.map((fh) => (
                  <div key={fh.id} className="rounded-xl border border-slate-200 p-4 space-y-2.5">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <p className="font-semibold text-slate-900">{fh.head_name}</p>
                        <p className="text-xs text-slate-500">
                          {fh.is_monthly
                            ? 'Monthly (Recurring)'
                            : 'One-Time / Term / Annual (Pay on Demand)'}{' '}
                          • {formatINR(fh.default_amount)}
                        </p>
                      </div>
                      <StatusBadge value={fh.is_active ? 'Active' : 'Inactive'} />
                    </div>
                    <div className="flex gap-2">
                      <button
                        type="button"
                        onClick={() => openEditHead(fh)}
                        className="flex-1 inline-flex items-center justify-center gap-1 rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-xs font-semibold text-slate-700"
                      >
                        <Edit3 className="h-4 w-4" />
                        Edit
                      </button>
                      {!fh.is_system_default && (
                        <button
                          type="button"
                          onClick={() => void handleToggleHeadActive(fh)}
                          className={`flex-1 inline-flex items-center justify-center gap-1 rounded-xl border px-3 min-h-[44px] text-xs font-semibold ${
                            fh.is_active
                              ? 'border-amber-300 bg-amber-50 text-amber-800'
                              : 'border-emerald-300 bg-emerald-50 text-emerald-800'
                          }`}
                        >
                          <Power className="h-4 w-4" />
                          {fh.is_active ? 'Deactivate' : 'Activate'}
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* TAB 2: STUDENT FEE OVERRIDES */}
      {activeTab === 'overrides' && (
        <div className="space-y-4">
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm flex flex-col md:flex-row md:items-end justify-between gap-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 flex-1">
              <div>
                <label htmlFor="ov-filter-stu" className="block text-xs font-medium text-slate-600 mb-1">
                  Student
                </label>
                <select
                  id="ov-filter-stu"
                  value={filterStudentId}
                  onChange={(e) => setFilterStudentId(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm"
                >
                  <option value="">All Students</option>
                  {students.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.full_name} ({s.student_code})
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor="ov-filter-head" className="block text-xs font-medium text-slate-600 mb-1">
                  Fee Head
                </label>
                <select
                  id="ov-filter-head"
                  value={filterFeeHeadId}
                  onChange={(e) => setFilterFeeHeadId(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm"
                >
                  <option value="">All Fee Heads</option>
                  {assignableFeeHeads.map((fh) => (
                    <option key={fh.id} value={fh.id}>
                      {fh.head_name} ({fh.is_monthly ? 'Monthly' : 'One-Time / Term / Annual'})
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <button
              type="button"
              disabled={assignableFeeHeads.length === 0}
              onClick={openCreateOverride}
              className="inline-flex items-center justify-center gap-2 rounded-xl bg-brand-600 px-4 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-50 shrink-0"
            >
              <Plus className="h-4 w-4" />
              Assign Override
            </button>
          </div>

          {overridesLoading && <LoadingSkeleton rows={4} cards={0} />}
          {!overridesLoading && overridesError != null && (
            <ErrorBanner
              error={overridesError}
              title="Unable to load student fee overrides"
              onRetry={loadOverrides}
            />
          )}
          {!overridesLoading && !overridesError && overrides.length === 0 && (
            <EmptyState
              icon={SlidersHorizontal}
              title="No opt-in overrides found"
              description="Assign effective-dated enrollments for monthly non-Tuition fee heads (e.g., Bus Fee, Lab Fee)."
            />
          )}
          {!overridesLoading && !overridesError && overrides.length > 0 && (
            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                  <tr>
                    <th className="py-2.5 pr-3">Student</th>
                    <th className="py-2.5 px-3">Fee Head</th>
                    <th className="py-2.5 px-3">Effective From</th>
                    <th className="py-2.5 px-3 text-right">Amount</th>
                    <th className="py-2.5 px-3">Enrolled</th>
                    <th className="py-2.5 pl-3 text-right">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {overrides.map((ov) => (
                    <tr key={ov.id}>
                      <td className="py-3 pr-3 font-medium text-slate-900">
                        {studentNameMap.get(ov.student_id) ?? ov.student_id.slice(0, 8)}
                      </td>
                      <td className="py-3 px-3 text-slate-700">{ov.head_name ?? '—'}</td>
                      <td className="py-3 px-3 text-slate-600">
                        {formatDisplayDate(ov.effective_from)}
                      </td>
                      <td className="py-3 px-3 text-right font-semibold text-slate-900">
                        {formatINR(ov.amount)}
                      </td>
                      <td className="py-3 px-3">
                        <StatusBadge
                          value={ov.is_enrolled ? 'Active' : 'Inactive'}
                          label={ov.is_enrolled ? 'Enrolled' : 'Opted Out'}
                        />
                      </td>
                      <td className="py-3 pl-3 text-right">
                        <button
                          type="button"
                          onClick={() => openEditOverride(ov)}
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 min-h-[38px] text-xs font-semibold text-slate-700 hover:bg-slate-100"
                        >
                          <Edit3 className="h-3.5 w-3.5" />
                          Edit
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* Fee Head Modal */}
      <Modal
        isOpen={headModalOpen}
        onClose={() => setHeadModalOpen(false)}
        title={editingHead ? 'Edit Fee Head' : 'Create Fee Head'}
      >
        <form onSubmit={handleHeadSubmit} className="space-y-4">
          {headFormError && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800">
              {headFormError}
            </div>
          )}
          <div>
            <label htmlFor="fh-name" className="block text-sm font-medium text-slate-700 mb-1">
              Fee Head Name <span className="text-rose-600">*</span>
            </label>
            <input
              id="fh-name"
              type="text"
              required
              minLength={2}
              maxLength={100}
              value={headName}
              onChange={(e) => setHeadName(e.target.value)}
              placeholder="e.g., Bus Fee, Exam Fee"
              className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
            />
          </div>
          <div>
            <label htmlFor="fh-amt" className="block text-sm font-medium text-slate-700 mb-1">
              Default Amount (₹) <span className="text-rose-600">*</span>
            </label>
            <input
              id="fh-amt"
              type="number"
              step="0.01"
              min="0.01"
              max="1000000"
              required
              value={defaultAmount}
              onChange={(e) => setDefaultAmount(e.target.value)}
              className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
            />
          </div>
          {!editingHead && (
            <div className="space-y-2">
              <p className="block text-sm font-medium text-slate-700">Billing Type</p>
              <div className="grid grid-cols-1 gap-2">
                <label
                  className={`flex items-start gap-2.5 rounded-xl border p-3 cursor-pointer transition-colors ${
                    isMonthly
                      ? 'border-brand-500 bg-brand-50/50'
                      : 'border-slate-200 bg-white hover:bg-slate-50'
                  }`}
                >
                  <input
                    type="radio"
                    name="fh-billing-type"
                    checked={isMonthly}
                    onChange={() => setIsMonthly(true)}
                    className="mt-0.5 h-4 w-4 text-brand-600"
                  />
                  <div>
                    <p className="text-sm font-semibold text-slate-900">Monthly (Recurring)</p>
                    <p className="text-xs text-slate-500">
                      Billed each month to opted-in students via Student Fee Overrides.
                    </p>
                  </div>
                </label>
                <label
                  className={`flex items-start gap-2.5 rounded-xl border p-3 cursor-pointer transition-colors ${
                    !isMonthly
                      ? 'border-brand-500 bg-brand-50/50'
                      : 'border-slate-200 bg-white hover:bg-slate-50'
                  }`}
                >
                  <input
                    type="radio"
                    name="fh-billing-type"
                    checked={!isMonthly}
                    onChange={() => setIsMonthly(false)}
                    className="mt-0.5 h-4 w-4 text-brand-600"
                  />
                  <div>
                    <p className="text-sm font-semibold text-slate-900">
                      One-Time / Term / Annual (Pay on Demand)
                    </p>
                    <p className="text-xs text-slate-500">
                      Collected ad-hoc when due with no monthly override required.
                    </p>
                  </div>
                </label>
              </div>
            </div>
          )}
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setHeadModalOpen(false)}
              className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-medium text-slate-700"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={headSubmitting}
              className="rounded-xl bg-brand-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
            >
              {headSubmitting ? 'Saving...' : 'Save Fee Head'}
            </button>
          </div>
        </form>
      </Modal>

      {/* Student Fee Override Modal */}
      <Modal
        isOpen={overrideModalOpen}
        onClose={() => setOverrideModalOpen(false)}
        title={editingOverride ? 'Edit Fee Override' : 'Assign Student Fee Override'}
      >
        <form onSubmit={handleOverrideSubmit} className="space-y-4">
          {ovFormError && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800 space-y-2">
              <p>{ovFormError}</p>
              {editingOverride && ovFormError.toLowerCase().includes('prospective') && (
                <button
                  type="button"
                  onClick={() => {
                    const stuId = editingOverride.student_id;
                    const headId = editingOverride.fee_head_id;
                    setEditingOverride(null);
                    setOvStudentId(stuId);
                    setOvFeeHeadId(headId);
                    setOvEffectiveFrom(`${currentMonthIST()}-01`);
                    setOvFormError(null);
                  }}
                  className="inline-flex items-center rounded-lg border border-rose-300 bg-white px-3 min-h-[36px] text-xs font-semibold text-rose-800 hover:bg-rose-100"
                >
                  Create New Prospective Override
                </button>
              )}
            </div>
          )}
          {!editingOverride && (
            <>
              <div>
                <label htmlFor="ov-stu" className="block text-sm font-medium text-slate-700 mb-1">
                  Student <span className="text-rose-600">*</span>
                </label>
                <select
                  id="ov-stu"
                  required
                  value={ovStudentId}
                  onChange={(e) => setOvStudentId(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
                >
                  {students.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.full_name} ({s.student_code})
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor="ov-head" className="block text-sm font-medium text-slate-700 mb-1">
                  Fee Head <span className="text-rose-600">*</span>
                </label>
                <select
                  id="ov-head"
                  required
                  value={ovFeeHeadId}
                  onChange={(e) => {
                    const id = e.target.value;
                    setOvFeeHeadId(id);
                    const matched = assignableFeeHeads.find((h) => h.id === id);
                    if (matched) setOvAmount(String(matched.default_amount));
                  }}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
                >
                  {assignableFeeHeads.map((fh) => (
                    <option key={fh.id} value={fh.id}>
                      {fh.head_name} ({fh.is_monthly ? 'Monthly' : 'One-Time / Term / Annual'}) — {formatINR(fh.default_amount)}{fh.is_monthly ? '/mo' : ''}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor="ov-eff" className="block text-sm font-medium text-slate-700 mb-1">
                  Effective From (YYYY-MM-01) <span className="text-rose-600">*</span>
                </label>
                <input
                  id="ov-eff"
                  type="date"
                  required
                  value={ovEffectiveFrom}
                  onChange={(e) => setOvEffectiveFrom(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
                />
                <p className="text-xs text-slate-500 mt-1">
                  Defaults to the 1st of the current IST month ({currentMonthIST()}-01). Backdated months and already-receipted annual sessions are rejected by the server (HTTP 409).
                </p>
              </div>
            </>
          )}
          <div>
            <label htmlFor="ov-amt" className="block text-sm font-medium text-slate-700 mb-1">
              Snapshot Amount (₹) <span className="text-rose-600">*</span>
            </label>
            <input
              id="ov-amt"
              type="number"
              step="0.01"
              min="0.01"
              max="1000000"
              required
              value={ovAmount}
              onChange={(e) => setOvAmount(e.target.value)}
              className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
            />
          </div>
          <label className="flex items-center gap-2.5 text-sm text-slate-700 cursor-pointer min-h-[44px]">
            <input
              type="checkbox"
              checked={ovEnrolled}
              onChange={(e) => setOvEnrolled(e.target.checked)}
              className="h-4 w-4 rounded border-slate-300 text-brand-600"
            />
            <span>Enrolled for this fee head (uncheck to opt out / exempt student)</span>
          </label>
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setOverrideModalOpen(false)}
              className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-medium text-slate-700"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={ovSubmitting}
              className="rounded-xl bg-brand-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
            >
              {ovSubmitting ? 'Saving...' : 'Save Override'}
            </button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
