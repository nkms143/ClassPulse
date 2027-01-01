import type { NotificationStatus } from '../types/api';

/**
 * Build-time feature flag for automated MSG91 WhatsApp send & delivery log UI.
 * Default is OFF (`false`) so the frontend can deploy before cutover without
 * exposing buttons that would return 403 WHATSAPP_AUTOMATION_DISABLED.
 */
export const WHATSAPP_AUTOMATION_UI_ENABLED =
  import.meta.env.VITE_WHATSAPP_AUTOMATION_UI === 'true';

/**
 * Generate a single idempotency key (<= 80 chars, safe for both single & batch routes).
 */
export function makeNotificationIdempotencyKey(prefix = 'wa'): string {
  const cleanPrefix = prefix.replace(/[^a-zA-Z0-9_-]/g, '').slice(0, 12) || 'wa';
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `${cleanPrefix}-${crypto.randomUUID()}`.slice(0, 80);
  }
  return `${cleanPrefix}-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`.slice(0, 80);
}

export interface WhatsAppStatusMeta {
  label: string;
  className: string;
  dotClassName: string;
}

/**
 * Shared display metadata for automated WhatsApp delivery statuses (Rule A).
 * - `queued`    -> "Sending…"
 * - `sent`      -> "Sent, awaiting delivery" (never "Delivered", never green checkmark)
 * - `delivered` -> "Delivered" (green)
 * - `read`      -> "Read" (green)
 * - `failed`    -> "Failed" (red)
 */
export function getWhatsAppStatusMeta(status: NotificationStatus): WhatsAppStatusMeta {
  switch (status) {
    case 'queued':
      return {
        label: 'Sending…',
        className: 'bg-slate-100 text-slate-700 border-slate-200',
        dotClassName: 'bg-slate-400 animate-pulse',
      };
    case 'sent':
      return {
        label: 'Sent, awaiting delivery',
        className: 'bg-amber-50 text-amber-800 border-amber-200',
        dotClassName: 'bg-amber-500',
      };
    case 'delivered':
      return {
        label: 'Delivered',
        className: 'bg-emerald-50 text-emerald-700 border-emerald-200',
        dotClassName: 'bg-emerald-500',
      };
    case 'read':
      return {
        label: 'Read',
        className: 'bg-emerald-100 text-emerald-800 border-emerald-300',
        dotClassName: 'bg-emerald-600',
      };
    case 'failed':
      return {
        label: 'Failed',
        className: 'bg-rose-50 text-rose-700 border-rose-200',
        dotClassName: 'bg-rose-500',
      };
  }
}

/**
 * Friendly failure reason mapper (Rule B).
 * NEVER renders raw provider `error_message` verbatim anywhere in the UI.
 */
export function formatWhatsAppFailureReason(errorCode?: string | null): string {
  const code = (errorCode ?? '').trim();
  if (!code) {
    return 'Failed';
  }
  if (code === 'TEMPLATE_NOT_FOUND') {
    return 'Message template not available, contact support';
  }
  if (/^WA_/.test(code)) {
    return 'Number could not receive WhatsApp';
  }
  if (code === 'STALE_QUEUED') {
    return 'Previous attempt timed out, safe to retry';
  }
  if (code === 'PROVIDER_TIMEOUT' || code === 'PROVIDER_UNAVAILABLE') {
    return 'Provider unreachable, try again';
  }
  return `Failed (${code})`;
}
