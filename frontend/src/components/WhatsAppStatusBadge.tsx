import { CheckCheck, Clock, RotateCcw, Send, XCircle } from 'lucide-react';
import type { NotificationStatus } from '../types/api';
import {
  formatWhatsAppFailureReason,
  getWhatsAppStatusMeta,
} from '../utils/whatsappStatus';

interface WhatsAppStatusBadgeProps {
  status: NotificationStatus;
  errorCode?: string | null;
  onRetry?: () => void;
  retrying?: boolean;
  compact?: boolean;
}

/**
 * Shared automated WhatsApp delivery status badge (Rule A & B).
 * - Never renders raw provider `error_message`.
 * - Never shows a green checkmark for `sent` (only for `delivered` / `read`).
 */
export function WhatsAppStatusBadge({
  status,
  errorCode,
  onRetry,
  retrying = false,
  compact = false,
}: WhatsAppStatusBadgeProps) {
  const meta = getWhatsAppStatusMeta(status);

  const Icon =
    status === 'queued'
      ? Clock
      : status === 'sent'
        ? Send
        : status === 'delivered' || status === 'read'
          ? CheckCheck
          : XCircle;

  return (
    <div className={compact ? 'inline-flex flex-col items-start gap-1' : 'flex flex-col items-start gap-1'}>
      <div className="inline-flex flex-wrap items-center gap-1.5">
        <span
          className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold leading-tight whitespace-nowrap ${meta.className}`}
        >
          <Icon className="h-3 w-3 shrink-0" aria-hidden="true" />
          <span>{meta.label}</span>
        </span>
        {status === 'failed' && onRetry && (
          <button
            type="button"
            disabled={retrying}
            onClick={onRetry}
            className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-white px-2 py-0.5 text-[11px] font-semibold text-rose-700 hover:bg-rose-50 disabled:opacity-50"
          >
            <RotateCcw className="h-3 w-3 shrink-0" aria-hidden="true" />
            {retrying ? 'Retrying…' : 'Retry'}
          </button>
        )}
      </div>
      {status === 'failed' && (
        <span className="text-[11px] text-rose-700 leading-snug">
          {formatWhatsAppFailureReason(errorCode)}
        </span>
      )}
    </div>
  );
}
