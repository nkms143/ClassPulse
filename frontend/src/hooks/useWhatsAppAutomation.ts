import { useAuth } from '../context/AuthContext';
import { WHATSAPP_AUTOMATION_UI_ENABLED } from '../utils/whatsappStatus';

export interface WhatsAppAutomationState {
  /** True ONLY when build-time UI flag AND institute-level /auth/me flag are both enabled. */
  active: boolean;
  /** Operator receipt send window in IST days (from /auth/me), or null when unavailable/unlimited. */
  operatorReceiptWindowDays: number | null;
}

/**
 * Combines the build-time UI flag (`VITE_WHATSAPP_AUTOMATION_UI`) with the
 * runtime institute allowlist signal from `GET /api/v1/auth/me`.
 */
export function useWhatsAppAutomation(): WhatsAppAutomationState {
  const { user } = useAuth();
  const active =
    WHATSAPP_AUTOMATION_UI_ENABLED && Boolean(user?.whatsapp_automation_enabled);
  const operatorReceiptWindowDays =
    user?.whatsapp_operator_receipt_window_days ?? null;

  return { active, operatorReceiptWindowDays };
}
