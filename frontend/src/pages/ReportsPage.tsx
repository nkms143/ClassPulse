import { useCallback, useEffect, useMemo, useState } from 'react';
import { CalendarCheck2, Download, FileSpreadsheet, IndianRupee, Lock } from 'lucide-react';
import { ApiError } from '../api/client';
import { batchesApi, reportsApi } from '../api/endpoints';
import { useToast } from '../components/Toast';
import { ErrorBanner, LoadingSkeleton } from '../components/ViewStates';
import { useAuth } from '../context/AuthContext';
import type { BatchItem, ExportFormat } from '../types/api';
import { formatClassLabel } from '../utils/academicYear';
import { formatFeeMonth } from '../utils/dateFormat';
import { currentMonthIST, FEE_MONTH_REGEX } from '../utils/format';
import { getTerms } from '../utils/terminology';

export function ReportsPage() {
  const { user, hasRole } = useAuth();
  const { showToast } = useToast();
  const canExportFees = hasRole('admin', 'viewer');
  const terms = getTerms(user?.institute_type);

  const [batches, setBatches] = useState<BatchItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);

  const [feeMonth, setFeeMonth] = useState(currentMonthIST());
  const [batchId, setBatchId] = useState('');
  const [downloadingKey, setDownloadingKey] = useState<string | null>(null);

  const loadBatches = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await batchesApi.list();
      setBatches(res.items);
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadBatches();
  }, [loadBatches]);

  const filteredBatches = useMemo(() => {
    return batches.filter((b) => {
      if (!b.is_active) return false;
      if (b.start_date && FEE_MONTH_REGEX.test(feeMonth)) {
        if (b.start_date.slice(0, 7) > feeMonth) return false;
      }
      if (b.academic_year && /^[0-9]{4}-[0-9]{2}$/.test(b.academic_year) && FEE_MONTH_REGEX.test(feeMonth)) {
        const startYear = Number(b.academic_year.slice(0, 4));
        const ayStartMonth = `${startYear}-06`;
        const ayEndMonth = `${startYear + 1}-05`;
        if (feeMonth < ayStartMonth || feeMonth > ayEndMonth) {
          return false;
        }
      }
      return true;
    });
  }, [batches, feeMonth]);

  useEffect(() => {
    if (batchId && !filteredBatches.some((b) => b.id === batchId)) {
      setBatchId('');
    }
  }, [batchId, filteredBatches]);

  const handleExport = async (type: 'attendance' | 'fees', format: ExportFormat) => {
    if (!FEE_MONTH_REGEX.test(feeMonth)) {
      showToast('Please select a valid Fee Month (YYYY-MM).', 'error');
      return;
    }

    const key = `${type}-${format}`;
    setDownloadingKey(key);
    try {
      const params = {
        fee_month: feeMonth,
        batch_id: batchId || undefined,
        format,
      };
      if (type === 'attendance') {
        await reportsApi.exportAttendance(params);
      } else {
        await reportsApi.exportFees(params);
      }
      showToast(`Exported ${type} report (${format.toUpperCase()}).`, 'success');
    } catch (err) {
      showToast(
        err instanceof ApiError ? err.message : 'Failed to export report.',
        'error',
      );
    } finally {
      setDownloadingKey(null);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">Reports &amp; Exports</h1>
        <p className="text-sm text-slate-600 mt-0.5">
          Download role-scoped monthly attendance summaries and financial fee ledgers in Excel, CSV,
          or PDF
        </p>
      </div>

      {loading && <LoadingSkeleton rows={3} cards={2} />}
      {!loading && error != null && (
        <ErrorBanner error={error} title="Unable to load report filters" onRetry={loadBatches} />
      )}

      {!loading && !error && (
        <>
          {/* Filter Bar */}
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label htmlFor="rep-month" className="block text-sm font-medium text-slate-700 mb-1">
                Month &amp; Year ({formatFeeMonth(feeMonth)}){' '}
                <span className="text-rose-600">*</span>
              </label>
              <input
                id="rep-month"
                type="month"
                required
                value={feeMonth}
                onChange={(e) => {
                  if (e.target.value) setFeeMonth(e.target.value);
                }}
                className="w-full rounded-xl border border-slate-300 px-3.5 min-h-[44px] text-sm"
              />
            </div>

            <div>
              <label htmlFor="rep-batch" className="block text-sm font-medium text-slate-700 mb-1">
                {terms.batch} Filter (Optional)
              </label>
              <select
                id="rep-batch"
                value={batchId}
                onChange={(e) => setBatchId(e.target.value)}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 min-h-[44px] text-sm"
              >
                <option value="">All Active {terms.batches}</option>
                {filteredBatches.map((b) => (
                  <option key={b.id} value={b.id}>
                    {formatClassLabel(b.batch_name, b.batch_academic_year ?? b.academic_year)}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            {/* Monthly Attendance Report (All Roles) */}
            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm flex flex-col justify-between gap-4">
              <div className="space-y-2">
                <div className="flex items-center gap-2.5">
                  <div className="h-10 w-10 rounded-xl bg-brand-50 text-brand-600 flex items-center justify-center shrink-0">
                    <CalendarCheck2 className="h-5 w-5" />
                  </div>
                  <div>
                    <h2 className="text-base font-bold text-slate-900">
                      Monthly Attendance Report
                    </h2>
                    <p className="text-xs text-slate-500">
                      Available to Admin, Operator, and Viewer
                    </p>
                  </div>
                </div>
                <p className="text-sm text-slate-600">
                  Includes Student ID, Student Name, Batch, Total Sessions, Present Count, Late
                  Count, Absent Count, and Attendance %.
                </p>
              </div>

              <div className="grid grid-cols-3 gap-2 pt-2">
                {(['xlsx', 'csv', 'pdf'] as ExportFormat[]).map((fmt) => {
                  const isBusy = downloadingKey === `attendance-${fmt}`;
                  return (
                    <button
                      key={fmt}
                      type="button"
                      disabled={Boolean(downloadingKey)}
                      onClick={() => void handleExport('attendance', fmt)}
                      className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-xs sm:text-sm font-semibold text-slate-800 hover:bg-slate-50 disabled:opacity-50"
                    >
                      {fmt === 'xlsx' ? (
                        <FileSpreadsheet className="h-4 w-4 text-emerald-600" />
                      ) : (
                        <Download className="h-4 w-4 text-brand-600" />
                      )}
                      {isBusy ? '...' : fmt.toUpperCase()}
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Monthly Financial Fee Ledger (Admin & Viewer only) */}
            {canExportFees ? (
              <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm flex flex-col justify-between gap-4">
                <div className="space-y-2">
                  <div className="flex items-center gap-2.5">
                    <div className="h-10 w-10 rounded-xl bg-emerald-50 text-emerald-600 flex items-center justify-center shrink-0">
                      <IndianRupee className="h-5 w-5" />
                    </div>
                    <div>
                      <h2 className="text-base font-bold text-slate-900">
                        Monthly Fee Collection Ledger
                      </h2>
                      <p className="text-xs text-slate-500">Restricted to Admin and Viewer</p>
                    </div>
                  </div>
                  <p className="text-sm text-slate-600">
                    Includes Receipt No, Student ID &amp; Name, Batch, Fee Month, Amount Due,
                    Amount Paid, Balance, Payment Mode, Ref No, Payment Date, Status, and Void
                    Reason.
                  </p>
                </div>

                <div className="grid grid-cols-3 gap-2 pt-2">
                  {(['xlsx', 'csv', 'pdf'] as ExportFormat[]).map((fmt) => {
                    const isBusy = downloadingKey === `fees-${fmt}`;
                    return (
                      <button
                        key={fmt}
                        type="button"
                        disabled={Boolean(downloadingKey)}
                        onClick={() => void handleExport('fees', fmt)}
                        className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-brand-600 px-3 min-h-[44px] text-xs sm:text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-50"
                      >
                        <Download className="h-4 w-4" />
                        {isBusy ? '...' : fmt.toUpperCase()}
                      </button>
                    );
                  })}
                </div>
              </div>
            ) : (
              <div className="rounded-2xl border border-dashed border-slate-300 bg-slate-50 p-5 flex items-start gap-3">
                <Lock className="h-5 w-5 text-slate-400 shrink-0 mt-0.5" />
                <div className="space-y-1">
                  <h2 className="text-base font-semibold text-slate-800">
                    Financial Fee Ledger Export
                  </h2>
                  <p className="text-sm text-slate-600">
                    Financial fee ledger exports are restricted to <strong>Admin</strong> and{' '}
                    <strong>Viewer</strong> roles. Operators may export monthly attendance reports
                    only.
                  </p>
                </div>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
