import React, { useCallback, useEffect, useState } from 'react';
import { Edit3, Plus, Search, UserCog } from 'lucide-react';
import { ApiError } from '../api/client';
import { usersApi } from '../api/endpoints';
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
import type { StaffUserItem, UserRole } from '../types/api';
import { EMAIL_REGEX, formatDateTimeIST } from '../utils/format';

export function UsersPage() {
  const { user: currentUser } = useAuth();
  const { showToast } = useToast();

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
  const [isActive, setIsActive] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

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
          password: password ? password : undefined,
        });
        showToast('Staff account updated.', 'success');
      } else {
        await usersApi.create({
          full_name: trimmedName,
          email: trimmedEmail,
          password,
          role,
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
                          <button
                            type="button"
                            onClick={() => openEditModal(u)}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 min-h-[38px] text-xs font-semibold text-slate-700 hover:bg-slate-100"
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
                    <div className="flex items-center justify-between pt-1">
                      <StatusBadge
                        value={u.is_active ? 'Active' : 'Inactive'}
                        label={u.is_active ? 'Active' : 'Deactivated'}
                      />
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
              onChange={(e) => setRole(e.target.value as UserRole)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
            >
              <option value="admin">Admin (Full Access)</option>
              <option value="operator">Operator (Daily Operations)</option>
              <option value="viewer">Viewer (Read-Only Auditor)</option>
            </select>
          </div>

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
    </div>
  );
}
