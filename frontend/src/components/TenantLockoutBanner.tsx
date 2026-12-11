import { AlertTriangle, Ban, Clock, LogOut } from 'lucide-react';
import type { TenantLockoutInfo } from '../api/client';

export function TenantLockoutBanner({
  lockout,
  onSignOut,
  onDismiss,
}: {
  lockout: TenantLockoutInfo;
  onSignOut?: () => void;
  onDismiss?: () => void;
}) {
  const isTrialExpired = lockout.error_code === 'TRIAL_EXPIRED';

  return (
    <div
      role="alert"
      className={`rounded-2xl border p-4 sm:p-5 shadow-sm ${
        isTrialExpired
          ? 'border-amber-300 bg-amber-50 text-amber-950'
          : 'border-rose-300 bg-rose-50 text-rose-950'
      }`}
    >
      <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-4">
        <div className="flex items-start gap-3 min-w-0">
          <div
            className={`h-10 w-10 rounded-xl flex items-center justify-center shrink-0 ${
              isTrialExpired
                ? 'bg-amber-100 text-amber-700'
                : 'bg-rose-100 text-rose-700'
            }`}
          >
            {isTrialExpired ? (
              <Clock className="h-5 w-5" />
            ) : (
              <Ban className="h-5 w-5" />
            )}
          </div>
          <div className="space-y-1 min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-sm sm:text-base font-bold">
                {isTrialExpired ? '14-Day Free Trial Expired' : 'Institute Account Suspended'}
              </h2>
              <span
                className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-mono font-semibold ${
                  isTrialExpired
                    ? 'bg-amber-200/70 text-amber-900'
                    : 'bg-rose-200/70 text-rose-900'
                }`}
              >
                <AlertTriangle className="h-3 w-3" />
                {lockout.error_code}
              </span>
            </div>
            <p className="text-sm leading-relaxed break-words">
              {lockout.detail}
            </p>
            <p className="text-xs opacity-80">
              {isTrialExpired
                ? 'Please contact ClassPulse support to renew your subscription or extend your trial period. Your existing student, attendance, and fee records remain safely preserved.'
                : 'Access to this institute workspace has been temporarily suspended by the platform administrator. Contact ClassPulse support to reactivate your account.'}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {onSignOut && (
            <button
              type="button"
              onClick={onSignOut}
              className="inline-flex items-center justify-center gap-2 rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-semibold text-slate-800 hover:bg-slate-50 transition-colors"
            >
              <LogOut className="h-4 w-4" />
              Sign Out
            </button>
          )}
          {onDismiss && (
            <button
              type="button"
              onClick={onDismiss}
              className="inline-flex items-center justify-center rounded-xl border border-current/20 bg-white/70 px-3 min-h-[44px] text-xs font-medium hover:bg-white transition-colors"
            >
              Dismiss
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
