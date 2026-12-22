import React, { useCallback, useEffect, useState } from 'react';
import { BookOpen, Edit3, Layers, Plus, Search, UserCog } from 'lucide-react';
import { ApiError } from '../api/client';
import { batchesApi, feeHeadsApi, teachersApi, usersApi } from '../api/endpoints';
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
import type { BatchItem, FeeHead, StaffUserItem, UserRole } from '../types/api';
import { formatClassLabel } from '../utils/academicYear';
import { EMAIL_REGEX, formatDateTimeIST } from '../utils/format';
import { getTerms } from '../utils/terminology';

export function UsersPage() {
  const { user: currentUser } = useAuth();
  const { showToast } = useToast();
  const terms = getTerms(currentUser?.institute_type);

  const [users, setUsers] = useState<StaffUserItem[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [roleFilter, setRoleFilter] = useState<'' | UserRole>('');
  const [activeFilter, setActiveFilter] = useState<'all' | 'true' | 'false'>('all');
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);

  // Modal state
  const [modalOpen, setModalOpen] = useState(false);
  const [editingUser, setEditingUser] = useState<StaffUserItem | null>(null);
  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [role, setRole] = useState<UserRole>('operator');
  const [allowMultipleClasses, setAllowMultipleClasses] = useState(false);
  const [canCollectFees, setCanCollectFees] = useState(false);
  const [isActive, setIsActive] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  // Teacher Class Assignments Modal (API-062..063)
  const [classTarget, setClassTarget] = useState<StaffUserItem | null>(null);
  const [allBatches, setAllBatches] = useState<BatchItem[]>([]);
  const [selectedBatchIds, setSelectedBatchIds] = useState<string[]>([]);
  const [primaryBatchId, setPrimaryBatchId] = useState<string>('');
  const [classAllowMultiple, setClassAllowMultiple] = useState(false);
  const [classLoading, setClassLoading] = useState(false);
  const [classSaving, setClassSaving] = useState(false);
  const [classError, setClassError] = useState<string | null>(null);

  // Teacher Fee Head Permissions Modal (API-064..065)
  const [permTarget, setPermTarget] = useState<StaffUserItem | null>(null);
  const [allFeeHeads, setAllFeeHeads] = useState<FeeHead[]>([]);
  const [selectedFeeHeadIds, setSelectedFeeHeadIds] = useState<string[]>([]);
  const [permLoading, setPermLoading] = useState(false);
  const [permSaving, setPermSaving] = useState(false);
  const [permError, setPermError] = useState<string | null>(null);

  useEffect(() => {
    const t = setTimeout(() => {
      setDebouncedSearch(search.trim());
      setPage(1);
    }, 300);
    return () => clearTimeout(t);
  }, [search]);

  const loadUsers = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await usersApi.list({
        role: roleFilter || undefined,
        is_active: activeFilter === 'all' ? undefined : activeFilter === 'true',
        search: debouncedSearch || undefined,
        page,
        page_size: 20,
      });
      setUsers(res.items);
      setTotal(res.total);
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }, [roleFilter, activeFilter, debouncedSearch, page]);

  useEffect(() => {
    void loadUsers();
  }, [loadUsers]);

  const openCreateModal = () => {
    setEditingUser(null);
    setFullName('');
    setEmail('');
    setPassword('');
    setRole('operator');
    setAllowMultipleClasses(false);
    setCanCollectFees(false);
    setIsActive(true);
    setFormError(null);
    setModalOpen(true);
  };

  const openEditModal = (u: StaffUserItem) => {
    setEditingUser(u);
    setFullName(u.full_name);
    setEmail(u.email);
    setPassword('');
    setRole(u.role);
    setAllowMultipleClasses(Boolean(u.allow_multiple_classes));
    setCanCollectFees(Boolean(u.can_collect_fees));
    setIsActive(u.is_active);
    setFormError(null);
    setModalOpen(true);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedName = fullName.trim();
    const trimmedEmail = email.trim();

    if (trimmedName.length < 2 || trimmedName.length > 120) {
      setFormError('Full Name must be between 2 and 120 characters.');
      return;
    }

    if (!editingUser) {
      if (trimmedEmail.length < 5 || trimmedEmail.length > 255 || !EMAIL_REGEX.test(trimmedEmail)) {
        setFormError('Please enter a valid email address.');
        return;
      }
      if (password.length < 8 || password.length > 128) {
        setFormError('Password must be between 8 and 128 characters.');
        return;
      }
    } else if (password && (password.length < 8 || password.length > 128)) {
      setFormError('New password must be between 8 and 128 characters.');
      return;
    }

    setSubmitting(true);
    setFormError(null);
    try {
      if (editingUser) {
        await usersApi.update(editingUser.id, {
          full_name: trimmedName,
          role,
          is_active: isActive,
          allow_multiple_classes: role === 'teacher' ? allowMultipleClasses : false,
          can_collect_fees: role === 'teacher' ? canCollectFees : false,
          password: password ? password : undefined,
        });
        showToast('Staff account updated.', 'success');
      } else {
        await usersApi.create({
          full_name: trimmedName,
          email: trimmedEmail,
          password,
          role,
          ...(role === 'teacher'
            ? {
                allow_multiple_classes: allowMultipleClasses,
                can_collect_fees: canCollectFees,
              }
            : {}),
        });
        showToast('Staff account created.', 'success');
      }
      setModalOpen(false);
      await loadUsers();
    } catch (err) {
      if (err instanceof ApiError) {
        setFormError(err.message);
      } else {
        setFormError('Failed to save staff account.');
      }
    } finally {
      setSubmitting(false);
    }
  };

  const openAssignClassesModal = async (u: StaffUserItem) => {
    setClassTarget(u);
    setClassLoading(true);
    setClassError(null);
    try {
      const [classesRes, batchesRes] = await Promise.all([
        teachersApi.getClasses(u.id),
        batchesApi.list({ is_active: true }),
      ]);
      setAllBatches(batchesRes.items);
      setClassAllowMultiple(classesRes.allow_multiple_classes);
      setSelectedBatchIds(classesRes.items.map((a) => a.batch_id));
      const prim = classesRes.items.find((a) => a.is_primary);
      setPrimaryBatchId(prim?.batch_id ?? classesRes.items[0]?.batch_id ?? '');
    } catch (err) {
      setClassError(err instanceof ApiError ? err.message : 'Unable to load class assignments.');
    } finally {
      setClassLoading(false);
    }
  };

  const handleSaveClasses = async () => {
    if (!classTarget) return;
    if (!classAllowMultiple && selectedBatchIds.length > 1) {
      setClassError('Multiple classes are disabled for this teacher. Select at most 1.');
      return;
    }
    setClassSaving(true);
    setClassError(null);
    try {
      await teachersApi.replaceClasses(classTarget.id, {
        assignments: selectedBatchIds.map((bid) => ({
          batch_id: bid,
          is_primary: bid === primaryBatchId,
        })),
      });
      showToast(`${terms.batches} assignments updated.`, 'success');
      setClassTarget(null);
    } catch (err) {
      setClassError(err instanceof ApiError ? err.message : 'Failed to save class assignments.');
    } finally {
      setClassSaving(false);
    }
  };

  const openFeePermsModal = async (u: StaffUserItem) => {
    setPermTarget(u);
    setPermLoading(true);
    setPermError(null);
    try {
      const [permsRes, headsRes] = await Promise.all([
        teachersApi.getFeeHeadPermissions(u.id),
        feeHeadsApi.list({ is_active: true }),
      ]);
      setAllFeeHeads(headsRes.items);
      setSelectedFeeHeadIds(permsRes.items.map((p) => p.fee_head_id));
    } catch (err) {
      setPermError(err instanceof ApiError ? err.message : 'Unable to load fee head permissions.');
    } finally {
      setPermLoading(false);
    }
  };

  const handleSaveFeePerms = async () => {
    if (!permTarget) return;
    setPermSaving(true);
    setPermError(null);
    try {
      await teachersApi.replaceFeeHeadPermissions(permTarget.id, {
        fee_head_ids: selectedFeeHeadIds,
      });
      showToast('Fee head permissions updated.', 'success');
      setPermTarget(null);
    } catch (err) {
      setPermError(err instanceof ApiError ? err.message : 'Failed to save fee head permissions.');
    } finally {
      setPermSaving(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Staff &amp; User Accounts</h1>
          <p className="text-sm text-slate-600 mt-0.5">
            Admin-only management of Admin, Operator, and Viewer staff accounts
          </p>
        </div>

        <button
          type="button"
          onClick={openCreateModal}
          className="inline-flex items-center justify-center gap-2 rounded-xl bg-brand-600 px-4 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 self-start sm:self-auto"
        >
          <Plus className="h-4 w-4" />
          Add Staff User
        </button>
      </div>

      {/* Filters */}
      <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm grid grid-cols-1 md:grid-cols-3 gap-3">
        <div className="relative">
          <Search className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search name or email..."
            aria-label="Search staff accounts"
            className="w-full rounded-xl border border-slate-300 pl-10 pr-3.5 min-h-[44px] text-sm"
          />
        </div>

        <select
          aria-label="Filter by role"
          value={roleFilter}
          onChange={(e) => {
            setRoleFilter(e.target.value as '' | UserRole);
            setPage(1);
          }}
          className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
        >
          <option value="">All Roles</option>
          <option value="admin">Admin</option>
          <option value="operator">Operator</option>
          <option value="viewer">Viewer</option>
          <option value="teacher">{terms.supervisor}</option>
        </select>

        <select
          aria-label="Filter by account status"
          value={activeFilter}
          onChange={(e) => {
            setActiveFilter(e.target.value as 'all' | 'true' | 'false');
            setPage(1);
          }}
          className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
        >
          <option value="all">All Statuses</option>
          <option value="true">Active Only</option>
          <option value="false">Deactivated Only</option>
        </select>
      </div>

      {loading && <LoadingSkeleton rows={5} cards={0} />}
      {!loading && error != null && (
        <ErrorBanner error={error} title="Unable to load staff accounts" onRetry={loadUsers} />
      )}

      {!loading && !error && (
        <>
          {users.length === 0 ? (
            <EmptyState
              icon={UserCog}
              title="No staff users found"
              description="Adjust your search or create a new staff account."
              actionLabel="Add Staff User"
              onAction={openCreateModal}
            />
          ) : (
            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
              {/* Desktop Table */}
              <div className="hidden md:block overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                    <tr>
                      <th className="py-2.5 pr-3">Name</th>
                      <th className="py-2.5 px-3">Email</th>
                      <th className="py-2.5 px-3">Role</th>
                      <th className="py-2.5 px-3">Status</th>
                      <th className="py-2.5 px-3">Updated</th>
                      <th className="py-2.5 pl-3 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {users.map((u) => (
                      <tr key={u.id} className="hover:bg-slate-50/70">
                        <td className="py-3 pr-3 font-semibold text-slate-900">
                          {u.full_name}
                          {u.id === currentUser?.id && (
                            <span className="ml-2 text-xs font-normal text-brand-600">(You)</span>
                          )}
                        </td>
                        <td className="py-3 px-3 text-slate-600">{u.email}</td>
                        <td className="py-3 px-3">
                          <StatusBadge value={u.role} />
                        </td>
                        <td className="py-3 px-3">
                          <StatusBadge
                            value={u.is_active ? 'Active' : 'Inactive'}
                            label={u.is_active ? 'Active' : 'Deactivated'}
                          />
                        </td>
                        <td className="py-3 px-3 text-xs text-slate-500">
                          {formatDateTimeIST(u.updated_at)}
                        </td>
                        <td className="py-3 pl-3 text-right">
                          <div className="inline-flex items-center gap-2">
                            {u.role === 'teacher' && (
                              <>
                                <button
                                  type="button"
                                  onClick={() => void openAssignClassesModal(u)}
                                  className="inline-flex items-center gap-1 rounded-lg border border-indigo-200 bg-indigo-50 px-2.5 min-h-[38px] text-xs font-semibold text-indigo-800 hover:bg-indigo-100"
                                >
                                  <BookOpen className="h-3.5 w-3.5" />
                                  {terms.batches}
                                </button>
                                <button
                                  type="button"
                                  onClick={() => void openFeePermsModal(u)}
                                  className="inline-flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 min-h-[38px] text-xs font-semibold text-emerald-800 hover:bg-emerald-100"
                                >
                                  <Layers className="h-3.5 w-3.5" />
                                  Fee Heads
                                </button>
                              </>
                            )}
                            <button
                              type="button"
                              onClick={() => openEditModal(u)}
                              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 min-h-[38px] text-xs font-semibold text-slate-700 hover:bg-slate-100"
                            >
                              <Edit3 className="h-3.5 w-3.5" />
                              Edit
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* Mobile Cards */}
              <div className="md:hidden space-y-3">
                {users.map((u) => (
                  <div
                    key={u.id}
                    className="rounded-xl border border-slate-200 p-4 space-y-2.5"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <p className="font-semibold text-slate-900 truncate">
                          {u.full_name}
                          {u.id === currentUser?.id ? ' (You)' : ''}
                        </p>
                        <p className="text-xs text-slate-500 truncate">{u.email}</p>
                      </div>
                      <StatusBadge value={u.role} />
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                      <StatusBadge
                        value={u.is_active ? 'Active' : 'Inactive'}
                        label={u.is_active ? 'Active' : 'Deactivated'}
                      />
                      <div className="flex flex-wrap gap-2">
                        {u.role === 'teacher' && (
                          <>
                            <button
                              type="button"
                              onClick={() => void openAssignClassesModal(u)}
                              className="inline-flex items-center gap-1 rounded-xl border border-indigo-200 bg-indigo-50 px-3 min-h-[44px] text-xs font-semibold text-indigo-800"
                            >
                              <BookOpen className="h-4 w-4" />
                              {terms.batches}
                            </button>
                            <button
                              type="button"
                              onClick={() => void openFeePermsModal(u)}
                              className="inline-flex items-center gap-1 rounded-xl border border-emerald-200 bg-emerald-50 px-3 min-h-[44px] text-xs font-semibold text-emerald-800"
                            >
                              <Layers className="h-4 w-4" />
                              Fee Heads
                            </button>
                          </>
                        )}
                        <button
                          type="button"
                          onClick={() => openEditModal(u)}
                          className="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-xs font-semibold text-slate-700"
                        >
                          <Edit3 className="h-4 w-4" />
                          Edit
                        </button>
                      </div>
                    </div>
                  </div>
                ))}
              </div>

              <PaginationBar page={page} pageSize={20} total={total} onPageChange={setPage} />
            </div>
          )}
        </>
      )}

      <Modal
        isOpen={modalOpen}
        onClose={() => setModalOpen(false)}
        title={editingUser ? 'Edit Staff Account' : 'Create Staff Account'}
        subtitle={editingUser ? editingUser.email : undefined}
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
            <label htmlFor="usr-name" className="block text-sm font-medium text-slate-700 mb-1">
              Full Name <span className="text-rose-600">*</span>
            </label>
            <input
              id="usr-name"
              type="text"
              required
              minLength={2}
              maxLength={120}
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
            />
          </div>

          {!editingUser && (
            <div>
              <label htmlFor="usr-email" className="block text-sm font-medium text-slate-700 mb-1">
                Email Address <span className="text-rose-600">*</span>
              </label>
              <input
                id="usr-email"
                type="email"
                required
                minLength={5}
                maxLength={255}
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
              />
            </div>
          )}

          <div>
            <label htmlFor="usr-role" className="block text-sm font-medium text-slate-700 mb-1">
              Canonical Role <span className="text-rose-600">*</span>
            </label>
            <select
              id="usr-role"
              value={role}
              onChange={(e) => {
                const nextRole = e.target.value as UserRole;
                setRole(nextRole);
                if (nextRole !== 'teacher') {
                  setAllowMultipleClasses(false);
                  setCanCollectFees(false);
                }
              }}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
            >
              <option value="admin">Admin (Full Access)</option>
              <option value="operator">Operator (Daily Operations)</option>
              <option value="viewer">Viewer (Read-Only Auditor)</option>
              <option value="teacher">{terms.supervisor} (Teacher Portal)</option>
            </select>
            {editingUser?.role === 'teacher' && role !== 'teacher' && (
              <p className="mt-1.5 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
                Changing role from Teacher to {role} will reset teacher flags and clear existing
                class assignments and fee-head permissions.
              </p>
            )}
          </div>

          {role === 'teacher' && (
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 space-y-2">
              <label className="flex items-center gap-2.5 text-sm text-slate-800 cursor-pointer min-h-[40px]">
                <input
                  type="checkbox"
                  checked={allowMultipleClasses}
                  onChange={(e) => setAllowMultipleClasses(e.target.checked)}
                  className="h-4 w-4 rounded border-slate-300 text-brand-600"
                />
                <span>Allow Multiple {terms.batches}</span>
              </label>
              <label className="flex items-center gap-2.5 text-sm text-slate-800 cursor-pointer min-h-[40px]">
                <input
                  type="checkbox"
                  checked={canCollectFees}
                  onChange={(e) => setCanCollectFees(e.target.checked)}
                  className="h-4 w-4 rounded border-slate-300 text-brand-600"
                />
                <span>Can Collect Fees (shows permitted fee heads &amp; Handover)</span>
              </label>
            </div>
          )}

          <div>
            <label htmlFor="usr-pass" className="block text-sm font-medium text-slate-700 mb-1">
              {editingUser ? 'Reset Password (optional)' : 'Password'}{' '}
              {!editingUser && <span className="text-rose-600">*</span>}
            </label>
            <input
              id="usr-pass"
              type="password"
              required={!editingUser}
              minLength={8}
              maxLength={128}
              placeholder={editingUser ? 'Leave blank to keep existing password' : 'Min 8 characters'}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
            />
          </div>

          {editingUser && (
            <label className="flex items-center gap-2.5 text-sm text-slate-700 cursor-pointer min-h-[44px]">
              <input
                type="checkbox"
                checked={isActive}
                disabled={editingUser.id === currentUser?.id}
                onChange={(e) => setIsActive(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 text-brand-600"
              />
              <span>
                Account Active{' '}
                {editingUser.id === currentUser?.id && (
                  <span className="text-xs text-slate-400">(cannot deactivate self)</span>
                )}
              </span>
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
              {submitting ? 'Saving...' : editingUser ? 'Save Changes' : 'Create User'}
            </button>
          </div>
        </form>
      </Modal>

      {/* Teacher Class Assignments Modal (API-062..063) */}
      <Modal
        isOpen={Boolean(classTarget)}
        onClose={() => setClassTarget(null)}
        title={`Assign ${terms.batches}`}
        subtitle={classTarget ? `${classTarget.full_name} • ${classAllowMultiple ? 'Multiple allowed' : 'Max 1 allowed'}` : undefined}
      >
        <div className="space-y-4">
          {classError && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800">
              {classError}
            </div>
          )}
          {classLoading ? (
            <LoadingSkeleton rows={3} cards={0} />
          ) : (
            <div className="space-y-2 max-h-[50vh] overflow-y-auto">
              {allBatches.map((b) => {
                const checked = selectedBatchIds.includes(b.id);
                return (
                  <div
                    key={b.id}
                    className="rounded-xl border border-slate-200 px-3.5 py-2.5 flex items-center justify-between gap-2"
                  >
                    <label className="inline-flex items-center gap-2.5 text-sm text-slate-800 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={(e) => {
                          if (e.target.checked) {
                            const next = classAllowMultiple ? [...selectedBatchIds, b.id] : [b.id];
                            setSelectedBatchIds(next);
                            if (!primaryBatchId || !classAllowMultiple) setPrimaryBatchId(b.id);
                          } else {
                            const next = selectedBatchIds.filter((id) => id !== b.id);
                            setSelectedBatchIds(next);
                            if (primaryBatchId === b.id) setPrimaryBatchId(next[0] ?? '');
                          }
                        }}
                        className="h-4 w-4 rounded border-slate-300 text-brand-600"
                      />
                      <span className="font-medium">
                        {formatClassLabel(b.batch_name, b.batch_academic_year ?? b.academic_year)}
                      </span>
                    </label>
                    {checked && (
                      <label className="inline-flex items-center gap-1.5 text-xs font-semibold text-indigo-700 cursor-pointer">
                        <input
                          type="radio"
                          name="primary-batch"
                          checked={primaryBatchId === b.id}
                          onChange={() => setPrimaryBatchId(b.id)}
                          className="h-3.5 w-3.5 text-indigo-600"
                        />
                        Primary
                      </label>
                    )}
                  </div>
                );
              })}
            </div>
          )}
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setClassTarget(null)}
              className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-medium text-slate-700"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={classSaving || classLoading}
              onClick={() => void handleSaveClasses()}
              className="rounded-xl bg-brand-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
            >
              {classSaving ? 'Saving...' : 'Save Assignments'}
            </button>
          </div>
        </div>
      </Modal>

      {/* Teacher Fee Head Permissions Modal (API-064..065) */}
      <Modal
        isOpen={Boolean(permTarget)}
        onClose={() => setPermTarget(null)}
        title="Permitted Fee Heads"
        subtitle={permTarget?.full_name}
      >
        <div className="space-y-4">
          {permError && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800">
              {permError}
            </div>
          )}
          {permLoading ? (
            <LoadingSkeleton rows={3} cards={0} />
          ) : (
            <div className="space-y-2 max-h-[50vh] overflow-y-auto">
              {allFeeHeads.map((fh) => {
                const checked = selectedFeeHeadIds.includes(fh.id);
                return (
                  <label
                    key={fh.id}
                    className="rounded-xl border border-slate-200 px-3.5 py-2.5 flex items-center justify-between gap-2 cursor-pointer"
                  >
                    <div className="flex items-center gap-2.5">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={(e) => {
                          setSelectedFeeHeadIds((prev) =>
                            e.target.checked
                              ? [...prev, fh.id]
                              : prev.filter((id) => id !== fh.id),
                          );
                        }}
                        className="h-4 w-4 rounded border-slate-300 text-emerald-600"
                      />
                      <span className="text-sm font-medium text-slate-900">{fh.head_name}</span>
                    </div>
                    <span className="text-xs text-slate-500">
                      {fh.is_monthly ? 'Monthly' : 'On-Demand'}
                    </span>
                  </label>
                );
              })}
            </div>
          )}
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setPermTarget(null)}
              className="rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-medium text-slate-700"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={permSaving || permLoading}
              onClick={() => void handleSaveFeePerms()}
              className="rounded-xl bg-brand-600 px-5 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
            >
              {permSaving ? 'Saving...' : 'Save Permissions'}
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
