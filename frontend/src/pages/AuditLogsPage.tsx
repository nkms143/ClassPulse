import { useCallback, useEffect, useState } from 'react';
import { ChevronDown, ChevronUp, ClipboardList } from 'lucide-react';
import { auditLogsApi, usersApi } from '../api/endpoints';
import {
  EmptyState,
  ErrorBanner,
  LoadingSkeleton,
  PaginationBar,
  StatusBadge,
} from '../components/ViewStates';
import type {
  AuditAction,
  AuditEntityType,
  AuditLogItem,
  StaffUserItem,
} from '../types/api';
import { formatDateTimeIST } from '../utils/format';

const ENTITY_TYPES: AuditEntityType[] = [
  'user',
  'institute',
  'institute_settings',
  'batch',
  'student',
  'attendance',
  'fee_receipt',
  'exam',
  'exam_score',
  'non_billing_month',
  'rollover_run',
  'fee_head',
  'student_fee_override',
  'teacher_class_assignment',
  'teacher_fee_head_permission',
];

const AUDIT_ACTIONS: AuditAction[] = [
  'CREATE',
  'UPDATE',
  'DEACTIVATE',
  'REACTIVATE',
  'BULK_UPSERT',
  'ALERT_SENT',
  'VOID',
  'INSTITUTE_PROVISIONED',
  'INSTITUTE_SELF_REGISTERED',
  'INSTITUTE_ACTIVATED',
  'INSTITUTE_SUSPENDED',
  'TRIAL_EXTENDED',
  'PASSWORD_RESET',
  'TEACHER_FLAGS_UPDATED',
  'CLASS_ASSIGNED',
  'CLASS_UNASSIGNED',
  'FEE_HEAD_PERMISSION_UPDATED',
  'OVERRIDE_UPSERTED',
  'INSTITUTE_TYPE_UPDATED',
  'ROLLOVER_EXECUTED',
];

export function AuditLogsPage() {
  const [logs, setLogs] = useState<AuditLogItem[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [actors, setActors] = useState<StaffUserItem[]>([]);

  const [entityType, setEntityType] = useState<'' | AuditEntityType>('');
  const [actorId, setActorId] = useState('');
  const [action, setAction] = useState<'' | AuditAction>('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [expandedMeta, setExpandedMeta] = useState<Record<string, boolean>>({});

  useEffect(() => {
    usersApi
      .list({ page_size: 100 })
      .then((res) => setActors(res.items))
      .catch(() => {});
  }, []);

  const loadLogs = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await auditLogsApi.list({
        entity_type: entityType || undefined,
        actor_user_id: actorId || undefined,
        action: action || undefined,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
        page,
        page_size: 20,
      });
      setLogs(res.items);
      setTotal(res.total);
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }, [entityType, actorId, action, dateFrom, dateTo, page]);

  useEffect(() => {
    void loadLogs();
  }, [loadLogs]);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">System Audit Trail</h1>
        <p className="text-sm text-slate-600 mt-0.5">
          Immutable log of all creates, updates, attendance alerts, and voided receipts (Admin only)
        </p>
      </div>

      {/* Filters */}
      <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
        <div>
          <label htmlFor="aud-entity" className="block text-xs font-medium text-slate-600 mb-1">
            Entity Type
          </label>
          <select
            id="aud-entity"
            value={entityType}
            onChange={(e) => {
              setEntityType(e.target.value as '' | AuditEntityType);
              setPage(1);
            }}
            className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm"
          >
            <option value="">All Entities</option>
            {ENTITY_TYPES.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label htmlFor="aud-action" className="block text-xs font-medium text-slate-600 mb-1">
            Action
          </label>
          <select
            id="aud-action"
            value={action}
            onChange={(e) => {
              setAction(e.target.value as '' | AuditAction);
              setPage(1);
            }}
            className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm"
          >
            <option value="">All Actions</option>
            {AUDIT_ACTIONS.map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label htmlFor="aud-actor" className="block text-xs font-medium text-slate-600 mb-1">
            Actor
          </label>
          <select
            id="aud-actor"
            value={actorId}
            onChange={(e) => {
              setActorId(e.target.value);
              setPage(1);
            }}
            className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm"
          >
            <option value="">All Actors</option>
            {actors.map((u) => (
              <option key={u.id} value={u.id}>
                {u.full_name} ({u.role})
              </option>
            ))}
          </select>
        </div>

        <div>
          <label htmlFor="aud-from" className="block text-xs font-medium text-slate-600 mb-1">
            From Date
          </label>
          <input
            id="aud-from"
            type="date"
            value={dateFrom}
            onChange={(e) => {
              setDateFrom(e.target.value);
              setPage(1);
            }}
            className="w-full rounded-xl border border-slate-300 px-3 min-h-[44px] text-sm"
          />
        </div>

        <div>
          <label htmlFor="aud-to" className="block text-xs font-medium text-slate-600 mb-1">
            To Date
          </label>
          <input
            id="aud-to"
            type="date"
            value={dateTo}
            onChange={(e) => {
              setDateTo(e.target.value);
              setPage(1);
            }}
            className="w-full rounded-xl border border-slate-300 px-3 min-h-[44px] text-sm"
          />
        </div>
      </div>

      {loading && <LoadingSkeleton rows={6} cards={0} />}
      {!loading && error != null && (
        <ErrorBanner error={error} title="Unable to load audit logs" onRetry={loadLogs} />
      )}

      {!loading && !error && (
        <>
          {logs.length === 0 ? (
            <EmptyState
              icon={ClipboardList}
              title="No audit events found"
              description="No audit trail entries matched your selected filters."
              actionLabel="Reset Filters"
              onAction={() => {
                setEntityType('');
                setAction('');
                setActorId('');
                setDateFrom('');
                setDateTo('');
                setPage(1);
              }}
            />
          ) : (
            <div className="space-y-3">
              {logs.map((entry) => {
                const isOpen = Boolean(expandedMeta[entry.id]);
                return (
                  <div
                    key={entry.id}
                    className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm space-y-2"
                  >
                    <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="inline-flex items-center rounded-lg bg-slate-900 text-white px-2.5 py-0.5 text-xs font-mono font-semibold">
                          {entry.action}
                        </span>
                        <span className="inline-flex items-center rounded-lg bg-slate-100 text-slate-800 px-2.5 py-0.5 text-xs font-mono">
                          {entry.entity_type}
                        </span>
                        <StatusBadge value={entry.actor_role} />
                        <span className="text-sm font-semibold text-slate-900">
                          {entry.actor_name}
                        </span>
                      </div>
                      <span className="text-xs text-slate-500">
                        {formatDateTimeIST(entry.created_at)}
                      </span>
                    </div>

                    <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 text-xs text-slate-600">
                      <div className="space-y-0.5 min-w-0">
                        {entry.entity_label ? (
                          <>
                            <p className="text-sm font-semibold text-slate-900 truncate">
                              {entry.entity_label}
                            </p>
                            <p
                              title={entry.entity_id}
                              className="font-mono text-[11px] text-slate-400 truncate cursor-help"
                            >
                              ID: {entry.entity_id.slice(0, 8)}…
                            </p>
                          </>
                        ) : (
                          <p
                            title={entry.entity_id}
                            className="font-mono text-xs text-slate-600 truncate cursor-help"
                          >
                            Entity ID: {entry.entity_id.slice(0, 8)}…
                          </p>
                        )}
                        {entry.reason && (
                          <p className="text-rose-700 font-medium">Reason: {entry.reason}</p>
                        )}
                      </div>
                      <button
                        type="button"
                        onClick={() =>
                          setExpandedMeta((prev) => ({ ...prev, [entry.id]: !prev[entry.id] }))
                        }
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-3 min-h-[38px] text-xs font-medium text-slate-700 hover:bg-slate-50 self-start sm:self-auto"
                      >
                        {isOpen ? 'Hide Metadata' : 'Inspect Metadata'}
                        {isOpen ? (
                          <ChevronUp className="h-3.5 w-3.5" />
                        ) : (
                          <ChevronDown className="h-3.5 w-3.5" />
                        )}
                      </button>
                    </div>

                    {isOpen && (
                      <pre className="rounded-xl bg-slate-900 text-slate-100 p-3 text-xs overflow-x-auto">
                        {JSON.stringify(entry.metadata_json, null, 2)}
                      </pre>
                    )}
                  </div>
                );
              })}

              <div className="rounded-2xl border border-slate-200 bg-white px-4 pb-4 shadow-sm">
                <PaginationBar page={page} pageSize={20} total={total} onPageChange={setPage} />
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
