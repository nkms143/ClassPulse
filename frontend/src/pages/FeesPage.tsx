import { useCallback, useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  AlertTriangle,
  Ban,
  ChevronDown,
  ChevronUp,
  Clock,
  Download,
  IndianRupee,
  Layers,
  Loader2,
  MessageCircle,
  Receipt,
  RefreshCw,
  Search,
  Send,
  Share2,
  X,
} from 'lucide-react';
import { ApiError } from '../api/client';
import {
  batchesApi,
  feeHeadsApi,
  feesApi,
  messagesApi,
  notificationsApi,
  settingsApi,
  studentsApi,
  usersApi,
} from '../api/endpoints';
import { BulkPaymentModal, type BulkPaymentTarget } from '../components/BulkPaymentModal';
import { RecordPaymentModal, type PaymentTarget } from '../components/RecordPaymentModal';
import { RowActionsMenu } from '../components/RowActionsMenu';
import { useToast } from '../components/Toast';
import {
  EmptyState,
  ErrorBanner,
  LoadingSkeleton,
  PaginationBar,
  StatusBadge,
} from '../components/ViewStates';
import { VoidReceiptModal, type VoidTarget } from '../components/VoidReceiptModal';
import { WhatsAppStatusBadge } from '../components/WhatsAppStatusBadge';
import { useAuth } from '../context/AuthContext';
import { useWhatsAppAutomation } from '../hooks/useWhatsAppAutomation';
import type {
  BatchItem,
  FeeHead,
  FeeLedgerItem,
  FeeReceiptItem,
  HandoverSummaryResponse,
  InstituteSettings,
  LedgerStatus,
  NotificationLogListItem,
  PaymentMode,
  ReceiptStatus,
  StaffUserItem,
} from '../types/api';
import { formatClassLabel } from '../utils/academicYear';
import {
  buildArrearsFeeReminderMessage,
  buildWhatsAppDirectUrl,
  buildWhatsAppReceiptMessage,
  formatDisplayDate,
  formatFeeMonth,
  formatWhatsAppReminderUrl,
  type PriorUnpaidMonth,
} from '../utils/dateFormat';
import { getApiErrorMessage } from '../utils/errors';
import {
  currentMonthIST,
  formatINR,
  formatWhatsAppDisplay,
} from '../utils/format';
import { getTerms } from '../utils/terminology';
import {
  fetchAllStudentsOptInMap,
  isWithinOperatorReceiptWindow,
} from '../utils/whatsappOptInLookup';
import { makeNotificationIdempotencyKey } from '../utils/whatsappStatus';

export function FeesPage() {
  const { user, hasRole } = useAuth();
  const { active: waAutomationActive, operatorReceiptWindowDays } = useWhatsAppAutomation();
  const terms = getTerms(user?.institute_type);
  const { showToast } = useToast();
  const [searchParams, setSearchParams] = useSearchParams();

  const canRecordPayment = hasRole('admin', 'operator');
  const canBulkPay =
    hasRole('admin', 'operator') ||
    (hasRole('teacher') && user?.can_collect_fees === true);
  const canSendReminder = hasRole('admin', 'operator');
  const canSendAutoReceipt =
    waAutomationActive && hasRole('admin', 'operator');
  const isAdmin = hasRole('admin');

  const initialTab = searchParams.get('tab') === 'receipts' ? 'receipts' : 'ledger';
  const [activeTab, setActiveTab] = useState<'ledger' | 'receipts'>(initialTab);

  const [batches, setBatches] = useState<BatchItem[]>([]);
  const [feeHeads, setFeeHeads] = useState<FeeHead[]>([]);
  const [instituteSettings, setInstituteSettings] = useState<InstituteSettings | null>(null);

  // Ledger state
  const [ledgerMonth, setLedgerMonth] = useState(currentMonthIST());
  const [ledgerFeeHeadId, setLedgerFeeHeadId] = useState('');
  const [ledgerBatchId, setLedgerBatchId] = useState('');
  const [ledgerStatus, setLedgerStatus] = useState<'' | LedgerStatus>('');
  const [ledgerSearch, setLedgerSearch] = useState('');
  const [debouncedLedgerSearch, setDebouncedLedgerSearch] = useState('');
  const [ledgerPage, setLedgerPage] = useState(1);
  const [ledgerItems, setLedgerItems] = useState<FeeLedgerItem[]>([]);
  const [ledgerTotal, setLedgerTotal] = useState(0);
  const [ledgerLoading, setLedgerLoading] = useState(true);
  const [ledgerError, setLedgerError] = useState<unknown>(null);
  const [expandedStudents, setExpandedStudents] = useState<Record<string, boolean>>({});
  const [priorDuesByStudent, setPriorDuesByStudent] = useState<
    Record<string, { months: PriorUnpaidMonth[]; priorDueTotal: number }>
  >({});
  const [highlightedStudentId, setHighlightedStudentId] = useState<string | null>(null);
  const ledgerRowRefs = useRef<Record<string, HTMLDivElement | null>>({});

  // Receipts state
  const [rcptMonth, setRcptMonth] = useState('');
  const [rcptBatchId, setRcptBatchId] = useState('');
  const [rcptStatus, setRcptStatus] = useState<'' | ReceiptStatus>('');
  const [rcptMode, setRcptMode] = useState<'' | PaymentMode>('');
  const [rcptCreatedBy, setRcptCreatedBy] = useState('');
  const [teacherUsers, setTeacherUsers] = useState<StaffUserItem[]>([]);
  const [handoverSummary, setHandoverSummary] = useState<HandoverSummaryResponse | null>(null);
  const [rcptSearch, setRcptSearch] = useState('');
  const [debouncedRcptSearch, setDebouncedRcptSearch] = useState('');
  const [rcptPage, setRcptPage] = useState(1);
  const [receipts, setReceipts] = useState<FeeReceiptItem[]>([]);
  const [receiptsTotal, setReceiptsTotal] = useState(0);
  const [receiptsLoading, setReceiptsLoading] = useState(false);
  const [receiptsError, setReceiptsError] = useState<unknown>(null);

  // Modals & action loading
  const [paymentTarget, setPaymentTarget] = useState<PaymentTarget | null>(null);
  const [bulkTarget, setBulkTarget] = useState<BulkPaymentTarget | null>(null);
  const [voidTarget, setVoidTarget] = useState<VoidTarget | null>(null);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);
  const [sharingId, setSharingId] = useState<string | null>(null);
  const [remindingStudentId, setRemindingStudentId] = useState<string | null>(null);
  const [selectedReceiptIds, setSelectedReceiptIds] = useState<string[]>([]);
  const [selectedStudentId, setSelectedStudentId] = useState<string | null>(null);
  const [selectedStudentCode, setSelectedStudentCode] = useState<string | null>(null);
  const [downloadingCombinedPdf, setDownloadingCombinedPdf] = useState(false);

  // Automated MSG91 fee_receipt status & send state (flag-gated, no polling)
  const [rcptNotifByKey, setRcptNotifByKey] = useState<
    Record<string, NotificationLogListItem>
  >({});
  const [rcptNotifRefreshing, setRcptNotifRefreshing] = useState(false);
  const [rcptOptInMap, setRcptOptInMap] = useState<Map<string, boolean>>(() => new Map());
  const [rcptOptInCapHit, setRcptOptInCapHit] = useState(false);
  const [rcptDemotedManualKeys, setRcptDemotedManualKeys] = useState<Record<string, boolean>>({});
  const [rcptAutoDisabled, setRcptAutoDisabled] = useState(false);
  const [rcptAutoSendingKeys, setRcptAutoSendingKeys] = useState<Record<string, boolean>>({});
  const [rcptExcludedVoidedByKey, setRcptExcludedVoidedByKey] = useState<Record<string, number>>({});
  const rcptAutoIdemRef = useRef<Record<string, string>>({});

  useEffect(() => {
    const t = setTimeout(() => {
      setDebouncedLedgerSearch(ledgerSearch.trim());
      setLedgerPage(1);
    }, 300);
    return () => clearTimeout(t);
  }, [ledgerSearch]);

  useEffect(() => {
    const t = setTimeout(() => {
      setDebouncedRcptSearch(rcptSearch.trim());
      setRcptPage(1);
    }, 300);
    return () => clearTimeout(t);
  }, [rcptSearch]);

  useEffect(() => {
    batchesApi
      .list()
      .then((res) => setBatches(res.items))
      .catch(() => {});
    feeHeadsApi
      .list({ is_active: true })
      .then((res) => {
        setFeeHeads(res.items);
        const sysDefault = res.items.find((h) => h.is_system_default) ?? res.items[0];
        if (sysDefault) {
          setLedgerFeeHeadId((prev) => prev || sysDefault.id);
        }
      })
      .catch(() => {});
    settingsApi
      .getInstitute()
      .then((s) => setInstituteSettings(s))
      .catch(() => {});
    if (isAdmin) {
      usersApi
        .list({ role: 'teacher', page: 1, page_size: 100 })
        .then((res) => setTeacherUsers(res.items))
        .catch(() => {});
    }
  }, [isAdmin]);

  const loadLedger = useCallback(async () => {
    if (!ledgerMonth) return;
    setLedgerLoading(true);
    setLedgerError(null);
    try {
      const res = await feesApi.getLedger({
        fee_month: ledgerMonth,
        fee_head_id: ledgerFeeHeadId || undefined,
        batch_id: ledgerBatchId || undefined,
        status: ledgerStatus || undefined,
        search: debouncedLedgerSearch || undefined,
        page: ledgerPage,
        page_size: 20,
      });
      setLedgerItems(res.items);
      setLedgerTotal(res.total);
    } catch (err) {
      setLedgerError(err);
    } finally {
      setLedgerLoading(false);
    }
  }, [ledgerMonth, ledgerFeeHeadId, ledgerBatchId, ledgerStatus, debouncedLedgerSearch, ledgerPage]);

  const loadReceipts = useCallback(async () => {
    setReceiptsLoading(true);
    setReceiptsError(null);
    try {
      const res = await feesApi.listReceipts({
        fee_month: rcptMonth || undefined,
        batch_id: rcptBatchId || undefined,
        created_by: rcptCreatedBy || undefined,
        status: rcptStatus || undefined,
        payment_mode: rcptMode || undefined,
        search: debouncedRcptSearch || undefined,
        page: rcptPage,
        page_size: 20,
      });
      setReceipts(res.items);
      setReceiptsTotal(res.total);
    } catch (err) {
      setReceiptsError(err);
    } finally {
      setReceiptsLoading(false);
    }
  }, [rcptMonth, rcptBatchId, rcptCreatedBy, rcptStatus, rcptMode, debouncedRcptSearch, rcptPage]);

  useEffect(() => {
    if (!isAdmin || activeTab !== 'receipts') return;
    feesApi
      .getHandoverSummary({ teacher_id: rcptCreatedBy || undefined })
      .then((res) => setHandoverSummary(res))
      .catch(() => setHandoverSummary(null));
  }, [isAdmin, activeTab, rcptCreatedBy]);

  useEffect(() => {
    if (activeTab === 'ledger') {
      void loadLedger();
    } else {
      void loadReceipts();
    }
  }, [activeTab, loadLedger, loadReceipts]);

  // Single API-076 call per page load / manual refresh / post-send refresh (NO polling, NO per-row calls)
  const loadReceiptNotificationLogs = useCallback(async () => {
    if (!canSendAutoReceipt) {
      setRcptNotifByKey({});
      return;
    }
    setRcptNotifRefreshing(true);
    try {
      const res = await notificationsApi.listLogs({
        template_type: 'fee_receipt',
        page: 1,
        page_size: 100,
      });
      const map: Record<string, NotificationLogListItem> = {};
      for (const item of res.items) {
        const key = item.payment_group_key
          ? `g:${item.payment_group_key}`
          : item.receipt_id
            ? `r:${item.receipt_id}`
            : null;
        if (!key) continue;
        const existing = map[key];
        if (!existing || item.created_at > existing.created_at) {
          map[key] = item;
        }
      }
      setRcptNotifByKey(map);
    } catch {
      // Non-blocking: preserve existing Receipts History actions
    } finally {
      setRcptNotifRefreshing(false);
    }
  }, [canSendAutoReceipt]);

  useEffect(() => {
    if (canSendAutoReceipt && activeTab === 'receipts') {
      void loadReceiptNotificationLogs();
    } else if (!canSendAutoReceipt) {
      setRcptOptInMap(new Map());
      setRcptOptInCapHit(false);
    }
  }, [canSendAutoReceipt, activeTab, loadReceiptNotificationLogs]);

  // Paginated API-011 opt-in lookup ONCE per page load when automation is active (includes Inactive students)
  useEffect(() => {
    if (!canSendAutoReceipt) return;
    let cancelled = false;
    void fetchAllStudentsOptInMap()
      .then(({ optInMap, capHit }) => {
        if (cancelled) return;
        setRcptOptInMap(optInMap);
        setRcptOptInCapHit(capHit);
      })
      .catch(() => {
        // Non-blocking: missing students default to not opted in (manual fallback)
      });
    return () => {
      cancelled = true;
    };
  }, [canSendAutoReceipt]);

  const isReceiptEligibleForAuto = (receipt: FeeReceiptItem): boolean => {
    if (!canSendAutoReceipt) return false;
    if (receipt.status === 'Voided') return false;
    if (isAdmin) return true;
    if (operatorReceiptWindowDays === null) return false;
    const groupCreatedAts = receipt.payment_group_key
      ? receipts
          .filter(
            (x) =>
              x.payment_group_key === receipt.payment_group_key &&
              x.status !== 'Voided',
          )
          .map((x) => x.created_at)
      : [receipt.created_at];
    return isWithinOperatorReceiptWindow(
      groupCreatedAts.length > 0 ? groupCreatedAts : [receipt.created_at],
      operatorReceiptWindowDays,
    );
  };

  const handleSendAutoReceipt = async (receipt: FeeReceiptItem, isRetry = false) => {
    if (!canSendAutoReceipt) return;
    const targetKey = receipt.payment_group_key
      ? `g:${receipt.payment_group_key}`
      : `r:${receipt.id}`;
    if (rcptAutoSendingKeys[targetKey]) return;

    const idemKey =
      isRetry || !rcptAutoIdemRef.current[targetKey]
        ? makeNotificationIdempotencyKey('rcptwa')
        : rcptAutoIdemRef.current[targetKey];
    rcptAutoIdemRef.current[targetKey] = idemKey;

    setRcptAutoSendingKeys((prev) => ({ ...prev, [targetKey]: true }));
    try {
      const res = await notificationsApi.sendFeeReceipt({
        ...(receipt.payment_group_key
          ? { payment_group_key: receipt.payment_group_key }
          : { receipt_id: receipt.id }),
        idempotency_key: idemKey,
      });
      delete rcptAutoIdemRef.current[targetKey];
      if (res.excluded_voided_count > 0) {
        setRcptExcludedVoidedByKey((prev) => ({
          ...prev,
          [targetKey]: res.excluded_voided_count,
        }));
      }
      if (res.status === 'sent') {
        showToast(
          res.excluded_voided_count > 0
            ? `WhatsApp receipt sent excluding ${res.excluded_voided_count} voided receipt(s).`
            : 'WhatsApp receipt sent (text only, awaiting delivery).',
          'success',
        );
      } else {
        showToast('Automated WhatsApp receipt failed to send.', 'error');
      }
      await loadReceiptNotificationLogs();
    } catch (err) {
      if (err instanceof ApiError && (err.status === 408 || err.status === 0)) {
        showToast('Request took too long — refresh delivery status before retrying.', 'error');
        return;
      }
      if (err instanceof ApiError && err.status === 403 && err.errorCode === 'WHATSAPP_AUTOMATION_DISABLED') {
        setRcptAutoDisabled(true);
        setRcptDemotedManualKeys((prev) => ({ ...prev, [targetKey]: true }));
      } else if (err instanceof ApiError && err.status === 403 && err.errorCode === 'OPERATOR_RECEIPT_WINDOW_EXCEEDED') {
        setRcptDemotedManualKeys((prev) => ({ ...prev, [targetKey]: true }));
      } else if (err instanceof ApiError && err.status === 422 && err.errorCode === 'WHATSAPP_OPT_IN_REQUIRED') {
        setRcptDemotedManualKeys((prev) => ({ ...prev, [targetKey]: true }));
        setRcptOptInMap((prev) => {
          const next = new Map(prev);
          next.set(receipt.student_id, false);
          return next;
        });
      }
      delete rcptAutoIdemRef.current[targetKey];
      showToast(
        getApiErrorMessage(err, {
          path: '/api/v1/notifications/whatsapp/fee-receipt',
          fallback: 'Unable to send WhatsApp receipt.',
        }),
        'error',
      );
    } finally {
      setRcptAutoSendingKeys((prev) => {
        const next = { ...prev };
        delete next[targetKey];
        return next;
      });
    }
  };

  // Single-call API-039 lookup of prior unpaid/partial months per student for the selected monthly head
  useEffect(() => {
    const selectedFeeHead = feeHeads.find((h) => h.id === ledgerFeeHeadId) ?? null;

    if (
      activeTab !== 'ledger' ||
      ledgerLoading ||
      ledgerItems.length === 0 ||
      !ledgerMonth ||
      (selectedFeeHead !== null && !selectedFeeHead.is_monthly)
    ) {
      setPriorDuesByStudent({});
      return;
    }

    let cancelled = false;

    const fetchPriorDues = async () => {
      try {
        const res = await feesApi.getPriorDues({
          before_month: ledgerMonth,
          batch_id: ledgerBatchId || undefined,
          fee_head_id:
            selectedFeeHead && !selectedFeeHead.is_system_default
              ? selectedFeeHead.id
              : undefined,
        });
        if (cancelled) return;

        const nextMap: Record<string, { months: PriorUnpaidMonth[]; priorDueTotal: number }> = {};
        for (const item of res.items) {
          const sortedMonths = [...item.overdue_months].sort();
          nextMap[item.student_id] = {
            months: sortedMonths.map((m) => ({
              month: m,
              monthLabel: formatFeeMonth(m),
              balance: 0,
            })),
            priorDueTotal: Number(item.prior_due_amount || 0),
          };
        }
        setPriorDuesByStudent(nextMap);
      } catch {
        // Non-blocking lookup: preserve current month ledger cleanly if prior lookup fails
      }
    };

    void fetchPriorDues();

    return () => {
      cancelled = true;
    };
  }, [activeTab, ledgerLoading, ledgerItems, ledgerMonth, ledgerBatchId, ledgerFeeHeadId, feeHeads]);

  // Smoothly scroll to and highlight student after clicking "Pay Older Dues"
  useEffect(() => {
    if (!highlightedStudentId || ledgerLoading) return;
    const targetEl = ledgerRowRefs.current[highlightedStudentId];
    if (targetEl) {
      targetEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
    const timer = setTimeout(() => {
      setHighlightedStudentId(null);
    }, 4000);
    return () => clearTimeout(timer);
  }, [highlightedStudentId, ledgerLoading, ledgerItems]);

  const switchTab = (tab: 'ledger' | 'receipts') => {
    setActiveTab(tab);
    const next = new URLSearchParams(searchParams);
    next.set('tab', tab);
    setSearchParams(next, { replace: true });
  };

  const clearReceiptSelection = () => {
    setSelectedReceiptIds([]);
    setSelectedStudentId(null);
    setSelectedStudentCode(null);
  };

  const toggleReceiptSelection = (receipt: FeeReceiptItem) => {
    setSelectedReceiptIds((prev) => {
      if (prev.includes(receipt.id)) {
        const next = prev.filter((id) => id !== receipt.id);
        if (next.length === 0) {
          setSelectedStudentId(null);
          setSelectedStudentCode(null);
        }
        return next;
      }
      if (selectedStudentId && selectedStudentId !== receipt.student_id) {
        showToast('Combined PDFs need receipts from one student.', 'error');
        return prev;
      }
      if (prev.length >= 36) {
        showToast('You can combine at most 36 receipts into one PDF.', 'error');
        return prev;
      }
      if (!selectedStudentId) {
        setSelectedStudentId(receipt.student_id);
        setSelectedStudentCode(receipt.student_code);
      }
      return [...prev, receipt.id];
    });
  };

  const handleDownloadCombinedReceipts = async () => {
    if (selectedReceiptIds.length === 0 || !selectedStudentCode) return;
    setDownloadingCombinedPdf(true);
    try {
      await feesApi.downloadBulkReceiptPdf(selectedReceiptIds, selectedStudentCode);
      showToast(
        `Downloaded consolidated_receipt_${selectedStudentCode}.pdf`,
        'success',
      );
    } catch (err) {
      showToast(
        getApiErrorMessage(err, {
          path: '/api/v1/fees/receipts/bulk-pdf',
          fallback: 'Unable to download combined receipt PDF.',
        }),
        'error',
      );
    } finally {
      setDownloadingCombinedPdf(false);
    }
  };

  const handleDownloadPdf = async (receiptId: string, receiptNo: string) => {
    setDownloadingId(receiptId);
    try {
      await feesApi.downloadReceiptPdf(receiptId, receiptNo);
      showToast(`Downloaded ${receiptNo}.pdf`, 'success');
    } catch (err) {
      showToast(err instanceof ApiError ? err.message : 'Failed to download PDF.', 'error');
    } finally {
      setDownloadingId(null);
    }
  };

  const handleShareReceiptPdf = async (receipt: FeeReceiptItem) => {
    setSharingId(receipt.id);
    const balanceDue = Math.max(0, Number(receipt.amount_due || 0) - Number(receipt.amount_paid || 0));
    const message = buildWhatsAppReceiptMessage({
      receiptNo: receipt.receipt_no,
      studentName: receipt.student_name,
      studentCode: receipt.student_code,
      batchName: receipt.batch_name,
      feeMonth: receipt.fee_month,
      amountPaid: Number(receipt.amount_paid || 0),
      balanceDue,
      upiId: instituteSettings?.upi_id,
      instituteName: instituteSettings?.institute_name,
    });

    const openWhatsAppFallback = async () => {
      let parentWhatsapp = ledgerItems.find(
        (item) => item.student_id === receipt.student_id,
      )?.parent_whatsapp;
      if (!parentWhatsapp) {
        const student = await studentsApi.get(receipt.student_id);
        parentWhatsapp = student.parent_whatsapp;
      }
      const waUrl = parentWhatsapp
        ? buildWhatsAppDirectUrl(parentWhatsapp, message)
        : `https://wa.me/?text=${encodeURIComponent(message)}`;
      window.open(waUrl, '_blank', 'noopener,noreferrer');
      void messagesApi
        .logSent({
          student_id: receipt.student_id,
          message_type: 'fee_receipt',
          context_key: receipt.receipt_no,
        })
        .catch(() => {});
      showToast(`Opened WhatsApp receipt for ${receipt.student_name}.`, 'success');
    };

    try {
      const canUseWebShare =
        typeof navigator !== 'undefined' &&
        typeof navigator.canShare === 'function' &&
        typeof navigator.share === 'function';

      if (canUseWebShare) {
        const { blob, filename } = await feesApi.fetchReceiptPdfBlob(
          receipt.id,
          receipt.receipt_no,
        );
        const file = new File([blob], filename || `${receipt.receipt_no}.pdf`, {
          type: 'application/pdf',
        });

        if (navigator.canShare({ files: [file] })) {
          try {
            await navigator.share({
              title: `Receipt ${receipt.receipt_no}`,
              text: message,
              files: [file],
            });
            return;
          } catch (shareErr) {
            if (shareErr instanceof Error && shareErr.name === 'AbortError') {
              return;
            }
            // Fall back to WhatsApp deep link if native share fails
          }
        }
      }

      await openWhatsAppFallback();
    } catch (err) {
      showToast(
        err instanceof ApiError ? err.message : 'Unable to share receipt.',
        'error',
      );
    } finally {
      setSharingId(null);
    }
  };

  const handleWhatsAppReminder = async (row: FeeLedgerItem) => {
    const priorInfo = priorDuesByStudent[row.student_id];
    const priorDueTotal = priorInfo?.priorDueTotal ?? 0;

    setRemindingStudentId(row.student_id);
    try {
      if (priorDueTotal > 0 && priorInfo && priorInfo.months.length > 0) {
        const message = buildArrearsFeeReminderMessage({
          parentName: row.parent_name,
          studentName: row.full_name,
          feeMonth: row.fee_month,
          currentBalance: Number(row.balance_remaining || 0),
          priorMonths: priorInfo.months,
          priorDueTotal,
          instituteName: instituteSettings?.institute_name,
        });
        const directUrl = buildWhatsAppDirectUrl(row.parent_whatsapp, message);
        window.open(directUrl, '_blank', 'noopener,noreferrer');
        void messagesApi
          .logSent({
            student_id: row.student_id,
            message_type: 'fee_reminder',
            context_key: row.fee_month,
          })
          .catch(() => {});
        showToast(`Opened WhatsApp arrears reminder for ${row.full_name}.`, 'success');
      } else {
        const res = await feesApi.getReminderLink({
          student_id: row.student_id,
          fee_month: row.fee_month,
          fee_head_id: ledgerFeeHeadId || row.fee_head_id || undefined,
        });
        const formattedUrl = formatWhatsAppReminderUrl(res.whatsapp_url, res.fee_month);
        window.open(formattedUrl, '_blank', 'noopener,noreferrer');
        void messagesApi
          .logSent({
            student_id: row.student_id,
            message_type: 'fee_reminder',
            context_key: row.fee_month,
          })
          .catch(() => {});
        showToast(
          `Opened WhatsApp ${res.fee_head_name || 'fee'} reminder for ${res.student_name}.`,
          'success',
        );
      }
    } catch (err) {
      showToast(
        err instanceof ApiError ? err.message : 'Unable to generate fee reminder link.',
        'error',
      );
    } finally {
      setRemindingStudentId(null);
    }
  };

  const handlePayOlderDues = (studentId: string, earliestMonth: string) => {
    setHighlightedStudentId(studentId);
    if (ledgerStatus === 'Paid') {
      setLedgerStatus('');
    }
    setLedgerPage(1);
    setLedgerMonth(earliestMonth);
  };

  const toggleExpanded = (studentId: string) => {
    setExpandedStudents((prev) => ({ ...prev, [studentId]: !prev[studentId] }));
  };

  return (
    <div className="space-y-6">
      {/* Header & Tabs */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Fee Ledger &amp; Receipts</h1>
          <p className="text-sm text-slate-600 mt-0.5">
            Track monthly dues, partial installments, PDF receipts, and WhatsApp fee reminders
          </p>
        </div>

        <div className="flex rounded-xl bg-slate-200/70 p-1 self-start sm:self-auto">
          <button
            type="button"
            onClick={() => switchTab('ledger')}
            className={`rounded-lg px-4 min-h-[44px] text-sm font-semibold transition-colors ${
              activeTab === 'ledger'
                ? 'bg-white text-slate-900 shadow-sm'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Monthly Ledger
          </button>
          <button
            type="button"
            onClick={() => switchTab('receipts')}
            className={`rounded-lg px-4 min-h-[44px] text-sm font-semibold transition-colors ${
              activeTab === 'receipts'
                ? 'bg-white text-slate-900 shadow-sm'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Receipts History
          </button>
        </div>
      </div>

      {activeTab === 'ledger' ? (
        <div className="space-y-4">
          {/* Ledger Filters */}
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
            <div>
              <label htmlFor="ledger-month" className="block text-xs font-medium text-slate-600 mb-1">
                Fee Month ({formatFeeMonth(ledgerMonth)})
              </label>
              <input
                id="ledger-month"
                type="month"
                value={ledgerMonth}
                onChange={(e) => {
                  if (e.target.value) {
                    setLedgerMonth(e.target.value);
                    setLedgerPage(1);
                  }
                }}
                className="w-full rounded-xl border border-slate-300 px-3 min-h-[44px] text-sm"
              />
            </div>

            <div>
              <label htmlFor="ledger-fee-head" className="block text-xs font-medium text-slate-600 mb-1">
                Fee Head
              </label>
              <select
                id="ledger-fee-head"
                value={ledgerFeeHeadId}
                onChange={(e) => {
                  setLedgerFeeHeadId(e.target.value);
                  setLedgerPage(1);
                }}
                className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm"
              >
                {feeHeads.length === 0 ? (
                  <option value="">Tuition Fee</option>
                ) : (
                  feeHeads.map((fh) => (
                    <option key={fh.id} value={fh.id}>
                      {fh.head_name} ({fh.is_monthly ? 'Monthly' : 'One-Time / Term / Annual'})
                    </option>
                  ))
                )}
              </select>
            </div>

            <div>
              <label htmlFor="ledger-batch" className="block text-xs font-medium text-slate-600 mb-1">
                {terms.batch}
              </label>
              <select
                id="ledger-batch"
                value={ledgerBatchId}
                onChange={(e) => {
                  setLedgerBatchId(e.target.value);
                  setLedgerPage(1);
                }}
                className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm"
              >
                <option value="">All Active {terms.batches}</option>
                {batches
                  .filter((b) => b.is_active)
                  .map((b) => (
                    <option key={b.id} value={b.id}>
                      {formatClassLabel(b.batch_name, b.batch_academic_year ?? b.academic_year)}
                    </option>
                  ))}
              </select>
            </div>

            <div>
              <label htmlFor="ledger-status" className="block text-xs font-medium text-slate-600 mb-1">
                Ledger Status
              </label>
              <select
                id="ledger-status"
                value={ledgerStatus}
                onChange={(e) => {
                  setLedgerStatus(e.target.value as '' | LedgerStatus);
                  setLedgerPage(1);
                }}
                className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm"
              >
                <option value="">All Statuses</option>
                <option value="Pending">Pending</option>
                <option value="Partial">Partial</option>
                <option value="Paid">Paid</option>
              </select>
            </div>

            <div>
              <label htmlFor="ledger-search" className="block text-xs font-medium text-slate-600 mb-1">
                Search Student
              </label>
              <div className="relative">
                <Search className="h-4 w-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
                <input
                  id="ledger-search"
                  type="text"
                  value={ledgerSearch}
                  onChange={(e) => setLedgerSearch(e.target.value)}
                  placeholder="Name, ID, or Phone..."
                  className="w-full rounded-xl border border-slate-300 pl-9 pr-3 min-h-[44px] text-sm"
                />
              </div>
            </div>
          </div>

          {ledgerLoading && <LoadingSkeleton rows={6} cards={0} />}
          {!ledgerLoading && ledgerError != null && (
            <ErrorBanner
              error={ledgerError}
              title="Unable to load monthly fee ledger"
              onRetry={loadLedger}
            />
          )}

          {!ledgerLoading && !ledgerError && (
            <>
              {ledgerItems.length === 0 ? (
                <EmptyState
                  icon={IndianRupee}
                  title="No fee ledger entries found"
                  description="Try selecting a different fee month or clearing your batch/status filters."
                  actionLabel="Clear Filters"
                  onAction={() => {
                    setLedgerBatchId('');
                    setLedgerStatus('');
                    setLedgerSearch('');
                    setDebouncedLedgerSearch('');
                    setLedgerPage(1);
                  }}
                />
              ) : (
                <div className="space-y-3">
                  {ledgerItems.map((row) => {
                    const isExpanded = Boolean(expandedStudents[row.student_id]);
                    const priorInfo = priorDuesByStudent[row.student_id];
                    const priorDueTotal = priorInfo?.priorDueTotal ?? 0;
                    const priorMonthsSummary =
                      priorInfo?.months.map((m) => m.monthLabel).join(', ') ?? '';
                    const isHighlighted = highlightedStudentId === row.student_id;

                    return (
                      <div
                        key={row.student_id}
                        ref={(el) => {
                          ledgerRowRefs.current[row.student_id] = el;
                        }}
                        className={`rounded-2xl border bg-white p-4 shadow-sm space-y-3 transition-all ${
                          isHighlighted
                            ? 'border-amber-400 ring-2 ring-amber-400/70 bg-amber-50/30'
                            : 'border-slate-200'
                        }`}
                      >
                        <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
                          <div className="min-w-0 space-y-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <p className="font-semibold text-slate-900">{row.full_name}</p>
                              <span className="text-xs font-mono text-slate-500">
                                {row.student_code}
                              </span>
                              <StatusBadge value={row.ledger_status} />
                              {row.is_overdue && <StatusBadge value="Overdue" />}
                              {row.is_monthly === false && (
                                <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold border border-slate-200 bg-slate-100 text-slate-700">
                                  One-Time / Term / Annual
                                </span>
                              )}
                              {(row.total_discount ?? 0) > 0 && (
                                <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-semibold border border-indigo-200 bg-indigo-50 text-indigo-800">
                                  Discount: {formatINR(row.total_discount ?? 0)}
                                </span>
                              )}
                              {priorDueTotal > 0 && (
                                <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs font-semibold border border-amber-300 bg-amber-50 text-amber-800">
                                  <AlertTriangle className="h-3 w-3 shrink-0" />
                                  Prior Overdue: {formatINR(priorDueTotal)} ({priorMonthsSummary})
                                </span>
                              )}
                            </div>
                            <p className="text-xs text-slate-500">
                              {formatClassLabel(row.batch_name, row.batch_academic_year)} •{' '}
                              {formatFeeMonth(row.fee_month)}
                              {row.is_monthly === false && row.academic_year
                                ? ` • Session: ${row.academic_year}`
                                : ''}{' '}
                              • Due:{' '}
                              {row.due_date ? formatDisplayDate(row.due_date) : '—'} • Parent:{' '}
                              {row.parent_name} ({formatWhatsAppDisplay(row.parent_whatsapp)})
                            </p>
                          </div>

                          <div className="grid grid-cols-3 gap-3 bg-slate-50 rounded-xl px-3.5 py-2 text-center lg:min-w-[320px]">
                            <div>
                              <p className="text-[10px] uppercase text-slate-500 font-semibold">
                                Due
                              </p>
                              <p className="text-sm font-semibold text-slate-900">
                                {formatINR(row.amount_due)}
                              </p>
                            </div>
                            <div>
                              <p className="text-[10px] uppercase text-slate-500 font-semibold">
                                {row.is_monthly === false ? 'Paid (Session)' : 'Paid'}
                              </p>
                              <p className="text-sm font-semibold text-emerald-700">
                                {formatINR(row.total_paid)}
                              </p>
                            </div>
                            <div>
                              <p className="text-[10px] uppercase text-slate-500 font-semibold">
                                Balance
                              </p>
                              <p
                                className={`text-sm font-bold ${
                                  row.balance_remaining > 0 ? 'text-rose-700' : 'text-emerald-700'
                                }`}
                              >
                                {formatINR(row.balance_remaining)}
                              </p>
                            </div>
                          </div>

                          <div className="flex flex-wrap items-center gap-2">
                            {canRecordPayment && row.balance_remaining > 0 && (
                              <button
                                type="button"
                                onClick={() =>
                                  setPaymentTarget({
                                    student_id: row.student_id,
                                    student_code: row.student_code,
                                    full_name: row.full_name,
                                    batch_name: row.batch_name,
                                    batch_academic_year: row.batch_academic_year,
                                    fee_month: row.fee_month,
                                    amount_due: row.amount_due,
                                    balance_remaining: row.balance_remaining,
                                    fee_head_id: ledgerFeeHeadId || undefined,
                                  })
                                }
                                className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-brand-600 px-3.5 min-h-[44px] text-xs sm:text-sm font-semibold text-white hover:bg-brand-700"
                              >
                                <IndianRupee className="h-4 w-4" />
                                Record Payment
                              </button>
                            )}

                            {canBulkPay && (
                              <button
                                type="button"
                                onClick={() =>
                                  setBulkTarget({
                                    student_id: row.student_id,
                                    student_code: row.student_code,
                                    full_name: row.full_name,
                                    batch_id: row.batch_id,
                                    batch_name: row.batch_name,
                                    batch_academic_year: row.batch_academic_year,
                                    fee_month: row.fee_month,
                                    amount_due: row.amount_due,
                                    balance_remaining: row.balance_remaining,
                                    fee_head_id: ledgerFeeHeadId || undefined,
                                  })
                                }
                                className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-indigo-300 bg-indigo-50 px-3.5 min-h-[44px] text-xs sm:text-sm font-semibold text-indigo-800 hover:bg-indigo-100"
                              >
                                <Layers className="h-4 w-4 shrink-0" />
                                Pay Full / Bulk
                              </button>
                            )}

                            {canRecordPayment && priorDueTotal > 0 && priorInfo?.months[0] && (
                              <button
                                type="button"
                                onClick={() =>
                                  handlePayOlderDues(row.student_id, priorInfo.months[0].month)
                                }
                                className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-amber-300 bg-amber-50 px-3 min-h-[44px] text-xs sm:text-sm font-semibold text-amber-900 hover:bg-amber-100"
                              >
                                <Clock className="h-4 w-4 shrink-0" />
                                Pay Older Dues
                              </button>
                            )}

                            {canSendReminder && (row.balance_remaining > 0 || priorDueTotal > 0) && (
                              <button
                                type="button"
                                disabled={remindingStudentId === row.student_id}
                                onClick={() => void handleWhatsAppReminder(row)}
                                className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 min-h-[44px] text-xs sm:text-sm font-semibold text-white hover:bg-emerald-700 disabled:opacity-60"
                              >
                                <MessageCircle className="h-4 w-4" />
                                Remind
                              </button>
                            )}

                            {row.receipts.length > 0 && (
                              <button
                                type="button"
                                onClick={() => toggleExpanded(row.student_id)}
                                className="inline-flex items-center justify-center gap-1 rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-xs font-semibold text-slate-700 hover:bg-slate-50"
                              >
                                <Receipt className="h-4 w-4" />
                                Receipts ({row.receipts.length})
                                {isExpanded ? (
                                  <ChevronUp className="h-4 w-4" />
                                ) : (
                                  <ChevronDown className="h-4 w-4" />
                                )}
                              </button>
                            )}
                          </div>
                        </div>

                        {isExpanded && row.receipts.length > 0 && (
                          <div className="border-t border-slate-200 pt-3 space-y-2">
                            {row.receipts.map((rcpt) => (
                              <div
                                key={rcpt.id}
                                className="rounded-xl bg-slate-50 border border-slate-200 px-3.5 py-2.5 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2"
                              >
                                <div className="space-y-0.5 min-w-0">
                                  <div className="flex flex-wrap items-center gap-2">
                                    <span className="font-mono text-xs font-semibold text-slate-900">
                                      {rcpt.receipt_no}
                                    </span>
                                    <StatusBadge value={rcpt.status} />
                                    <span className="text-sm font-bold text-slate-900">
                                      {formatINR(rcpt.amount_paid)}
                                    </span>
                                    {(rcpt.discount_amount ?? 0) > 0 && (
                                      <span
                                        title={rcpt.discount_reason || undefined}
                                        className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold border border-indigo-200 bg-indigo-50 text-indigo-700"
                                      >
                                        -{formatINR(rcpt.discount_amount ?? 0)} discount
                                      </span>
                                    )}
                                  </div>
                                  <p className="text-xs text-slate-600">
                                    {rcpt.payment_mode}
                                    {rcpt.transaction_ref_no
                                      ? ` (Ref: ${rcpt.transaction_ref_no})`
                                      : ''}{' '}
                                    • {formatDisplayDate(rcpt.payment_date)}
                                  </p>
                                  {rcpt.void_reason && (
                                    <p className="text-xs text-rose-700">
                                      Void reason: {rcpt.void_reason}
                                    </p>
                                  )}
                                </div>

                                <div className="flex items-center gap-2">
                                  <button
                                    type="button"
                                    disabled={downloadingId === rcpt.id}
                                    onClick={() => void handleDownloadPdf(rcpt.id, rcpt.receipt_no)}
                                    className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 min-h-[40px] text-xs font-semibold text-slate-700 hover:bg-slate-100"
                                  >
                                    <Download className="h-3.5 w-3.5" />
                                    PDF
                                  </button>
                                  {isAdmin && rcpt.status !== 'Voided' && (
                                    <button
                                      type="button"
                                      onClick={() =>
                                        setVoidTarget({
                                          id: rcpt.id,
                                          receipt_no: rcpt.receipt_no,
                                          student_name: row.full_name,
                                          fee_month: row.fee_month,
                                          amount_paid: rcpt.amount_paid,
                                        })
                                      }
                                      className="inline-flex items-center justify-center gap-1 rounded-lg border border-rose-300 bg-rose-50 px-3 min-h-[40px] text-xs font-semibold text-rose-700 hover:bg-rose-100"
                                    >
                                      <Ban className="h-3.5 w-3.5" />
                                      Void
                                    </button>
                                  )}
                                </div>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })}

                  <div className="rounded-2xl border border-slate-200 bg-white px-4 pb-4 shadow-sm">
                    <PaginationBar
                      page={ledgerPage}
                      pageSize={20}
                      total={ledgerTotal}
                      onPageChange={setLedgerPage}
                    />
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      ) : (
        <div className="space-y-4">
          {isAdmin && handoverSummary && (
            <div className="rounded-2xl border border-emerald-200 bg-emerald-50/50 p-4 shadow-sm space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-sm font-semibold text-emerald-900">
                  Today&apos;s Handover Summary ({formatDisplayDate(handoverSummary.date)} IST)
                </p>
                <span className="text-xs font-medium text-emerald-800">
                  {handoverSummary.receipt_count} receipt{handoverSummary.receipt_count === 1 ? '' : 's'}
                </span>
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 text-center">
                <div className="rounded-xl bg-white border border-emerald-200 px-3 py-2">
                  <p className="text-[10px] uppercase font-semibold text-slate-500">Total</p>
                  <p className="text-sm font-bold text-emerald-700">
                    {formatINR(handoverSummary.total_collected)}
                  </p>
                </div>
                <div className="rounded-xl bg-white border border-slate-200 px-3 py-2">
                  <p className="text-[10px] uppercase font-semibold text-slate-500">Cash</p>
                  <p className="text-sm font-semibold text-slate-900">
                    {formatINR(handoverSummary.by_payment_mode.cash)}
                  </p>
                </div>
                <div className="rounded-xl bg-white border border-slate-200 px-3 py-2">
                  <p className="text-[10px] uppercase font-semibold text-slate-500">UPI</p>
                  <p className="text-sm font-semibold text-slate-900">
                    {formatINR(handoverSummary.by_payment_mode.upi)}
                  </p>
                </div>
                <div className="rounded-xl bg-white border border-slate-200 px-3 py-2">
                  <p className="text-[10px] uppercase font-semibold text-slate-500">Bank Transfer</p>
                  <p className="text-sm font-semibold text-slate-900">
                    {formatINR(handoverSummary.by_payment_mode.bank_transfer)}
                  </p>
                </div>
              </div>
            </div>
          )}

          {/* Receipts Filters */}
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-3">
            <div>
              <label htmlFor="rcpt-month" className="block text-xs font-medium text-slate-600 mb-1">
                Fee Month ({rcptMonth ? formatFeeMonth(rcptMonth) : 'All'})
              </label>
              <input
                id="rcpt-month"
                type="month"
                value={rcptMonth}
                onChange={(e) => {
                  setRcptMonth(e.target.value);
                  setRcptPage(1);
                }}
                className="w-full rounded-xl border border-slate-300 px-3 min-h-[44px] text-sm"
              />
            </div>

            <div>
              <label htmlFor="rcpt-batch" className="block text-xs font-medium text-slate-600 mb-1">
                Batch
              </label>
              <select
                id="rcpt-batch"
                value={rcptBatchId}
                onChange={(e) => {
                  setRcptBatchId(e.target.value);
                  setRcptPage(1);
                }}
                className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm"
              >
                <option value="">All Active Batches</option>
                {batches
                  .filter((b) => b.is_active)
                  .map((b) => (
                    <option key={b.id} value={b.id}>
                      {formatClassLabel(b.batch_name, b.batch_academic_year ?? b.academic_year)}
                    </option>
                  ))}
              </select>
            </div>

            <div>
              <label htmlFor="rcpt-status" className="block text-xs font-medium text-slate-600 mb-1">
                Receipt Status
              </label>
              <select
                id="rcpt-status"
                value={rcptStatus}
                onChange={(e) => {
                  setRcptStatus(e.target.value as '' | ReceiptStatus);
                  setRcptPage(1);
                }}
                className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm"
              >
                <option value="">All Statuses</option>
                <option value="Paid">Paid</option>
                <option value="Partial">Partial</option>
                <option value="Voided">Voided</option>
              </select>
            </div>

            <div>
              <label htmlFor="rcpt-mode" className="block text-xs font-medium text-slate-600 mb-1">
                Payment Mode
              </label>
              <select
                id="rcpt-mode"
                value={rcptMode}
                onChange={(e) => {
                  setRcptMode(e.target.value as '' | PaymentMode);
                  setRcptPage(1);
                }}
                className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm"
              >
                <option value="">All Modes</option>
                <option value="UPI">UPI</option>
                <option value="Cash">Cash</option>
                <option value="Bank Transfer">Bank Transfer</option>
              </select>
            </div>

            {isAdmin && (
              <div>
                <label htmlFor="rcpt-teacher" className="block text-xs font-medium text-slate-600 mb-1">
                  Collected by Teacher
                </label>
                <select
                  id="rcpt-teacher"
                  value={rcptCreatedBy}
                  onChange={(e) => {
                    setRcptCreatedBy(e.target.value);
                    setRcptPage(1);
                  }}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm"
                >
                  <option value="">All Collectors</option>
                  {teacherUsers.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.full_name}
                    </option>
                  ))}
                </select>
              </div>
            )}

            <div>
              <label htmlFor="rcpt-search" className="block text-xs font-medium text-slate-600 mb-1">
                Search Receipt / Student
              </label>
              <div className="relative">
                <Search className="h-4 w-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
                <input
                  id="rcpt-search"
                  type="text"
                  value={rcptSearch}
                  onChange={(e) => setRcptSearch(e.target.value)}
                  placeholder="Receipt No, Name, Ref..."
                  className="w-full rounded-xl border border-slate-300 pl-9 pr-3 min-h-[44px] text-sm"
                />
              </div>
            </div>
          </div>

          {receiptsLoading && <LoadingSkeleton rows={6} cards={0} />}
          {!receiptsLoading && receiptsError != null && (
            <ErrorBanner
              error={receiptsError}
              title="Unable to load fee receipts"
              onRetry={loadReceipts}
            />
          )}

          {!receiptsLoading && !receiptsError && (
            <>
              {receipts.length === 0 ? (
                <EmptyState
                  icon={Receipt}
                  title="No fee receipts found"
                  description="No receipts matched your filter criteria."
                  actionLabel="Reset Filters"
                  onAction={() => {
                    setRcptMonth('');
                    setRcptBatchId('');
                    setRcptStatus('');
                    setRcptMode('');
                    setRcptSearch('');
                    setDebouncedRcptSearch('');
                    setRcptPage(1);
                  }}
                />
              ) : (
                <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm space-y-3">
                  {canSendAutoReceipt && (
                    <div className="space-y-2 pb-1 border-b border-slate-100">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <p className="text-xs text-slate-500">
                          Automated WhatsApp receipts are text-only (grouped receipts send 1 consolidated message).
                        </p>
                        <button
                          type="button"
                          disabled={rcptNotifRefreshing}
                          onClick={() => void loadReceiptNotificationLogs()}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 min-h-[36px] text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-60"
                        >
                          <RefreshCw className={`h-3.5 w-3.5 ${rcptNotifRefreshing ? 'animate-spin' : ''}`} />
                          Refresh Status
                        </button>
                      </div>
                      {rcptOptInCapHit && (
                        <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-1.5 text-xs text-amber-800">
                          Opt-in status loaded for the first 2,000 students only; remaining students default to manual WhatsApp.
                        </p>
                      )}
                    </div>
                  )}
                  {selectedReceiptIds.length > 0 && (
                    <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 rounded-xl border border-brand-200 bg-brand-50 px-3.5 py-2.5">
                      <p className="text-xs sm:text-sm font-medium text-brand-900">
                        {selectedReceiptIds.length} receipt
                        {selectedReceiptIds.length === 1 ? '' : 's'} selected for{' '}
                        <span className="font-mono font-semibold">{selectedStudentCode}</span>
                        <span className="text-brand-700"> (max 36, same student)</span>
                      </p>
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          onClick={clearReceiptSelection}
                          disabled={downloadingCombinedPdf}
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 min-h-[38px] text-xs font-semibold text-slate-700 hover:bg-slate-50"
                        >
                          <X className="h-3.5 w-3.5" />
                          Clear
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleDownloadCombinedReceipts()}
                          disabled={downloadingCombinedPdf}
                          className="inline-flex items-center gap-1.5 rounded-lg bg-brand-600 px-3.5 min-h-[38px] text-xs font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
                        >
                          {downloadingCombinedPdf ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <Download className="h-3.5 w-3.5" />
                          )}
                          {downloadingCombinedPdf
                            ? 'Generating...'
                            : `Download Combined PDF (${selectedReceiptIds.length})`}
                        </button>
                      </div>
                    </div>
                  )}

                  {/* Desktop Table */}
                  <div className="hidden lg:block overflow-x-auto">
                    <table className="w-full text-left text-sm">
                      <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                        <tr>
                          <th className="py-2.5 pr-2 w-10">
                            <span className="sr-only">Select</span>
                          </th>
                          <th className="py-2.5 pr-3">Receipt No</th>
                          <th className="py-2.5 px-3">Student</th>
                          <th className="py-2.5 px-3">Month</th>
                          <th className="py-2.5 px-3 text-right">Amount Paid</th>
                          <th className="py-2.5 px-3">Mode / Date</th>
                          <th className="py-2.5 px-3">Status</th>
                          <th className="py-2.5 pl-3 text-right">Actions</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {receipts.map((r) => {
                          const isChecked = selectedReceiptIds.includes(r.id);
                          const isOtherStudent =
                            Boolean(selectedStudentId) && selectedStudentId !== r.student_id;
                          return (
                            <tr
                              key={r.id}
                              className={isChecked ? 'bg-brand-50/40' : 'hover:bg-slate-50/70'}
                            >
                              <td className="py-3 pr-2">
                                <input
                                  type="checkbox"
                                  checked={isChecked}
                                  disabled={isOtherStudent}
                                  title={
                                    isOtherStudent
                                      ? 'Combined PDFs require receipts from the same student.'
                                      : 'Select receipt for combined PDF download'
                                  }
                                  aria-label={`Select receipt ${r.receipt_no}`}
                                  onChange={() => toggleReceiptSelection(r)}
                                  className="h-4 w-4 rounded border-slate-300 text-brand-600 focus:ring-brand-600 disabled:opacity-40 disabled:cursor-not-allowed"
                                />
                              </td>
                              <td className="py-3 pr-3 font-mono text-xs font-semibold text-slate-900">
                                {r.receipt_no}
                              </td>
                              <td className="py-3 px-3">
                                <p className="font-medium text-slate-900">{r.student_name}</p>
                                <p className="text-xs text-slate-500">
                                  {r.student_code} •{' '}
                                  {formatClassLabel(r.batch_name, r.batch_academic_year)}
                                </p>
                              </td>
                            <td className="py-3 px-3 font-medium text-slate-800">
                              {formatFeeMonth(r.fee_month)}
                            </td>
                            <td className="py-3 px-3 text-right">
                              <p className="font-bold text-slate-900">{formatINR(r.amount_paid)}</p>
                              <p className="text-xs text-slate-500">
                                of {formatINR(r.amount_due)}
                              </p>
                              {(r.discount_amount ?? 0) > 0 && (
                                <span
                                  title={r.discount_reason || undefined}
                                  className="inline-flex items-center mt-0.5 px-2 py-0.5 rounded-full text-[11px] font-semibold border border-indigo-200 bg-indigo-50 text-indigo-700"
                                >
                                  Discount {formatINR(r.discount_amount ?? 0)}
                                </span>
                              )}
                            </td>
                            <td className="py-3 px-3">
                              <p className="text-slate-800">{r.payment_mode}</p>
                              <p className="text-xs text-slate-500">
                                {formatDisplayDate(r.payment_date)}
                                {r.transaction_ref_no ? ` • ${r.transaction_ref_no}` : ''}
                              </p>
                            </td>
                            <td className="py-3 px-3">
                              <StatusBadge value={r.status} />
                              {r.void_reason && (
                                <p className="text-xs text-rose-700 mt-1 max-w-xs break-words">
                                  {r.void_reason}
                                </p>
                              )}
                            </td>
                            <td className="py-3 pl-3 text-right">
                              <div className="inline-flex items-center gap-2">
                                <button
                                  type="button"
                                  disabled={downloadingId === r.id}
                                  onClick={() => void handleDownloadPdf(r.id, r.receipt_no)}
                                  className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 min-h-[38px] text-xs font-semibold text-slate-700 hover:bg-slate-100"
                                >
                                  <Download className="h-3.5 w-3.5" />
                                  PDF
                                </button>
                                <button
                                  type="button"
                                  disabled={sharingId === r.id}
                                  onClick={() => void handleShareReceiptPdf(r)}
                                  className="inline-flex items-center gap-1 rounded-lg border border-emerald-300 bg-emerald-50 px-3 min-h-[38px] text-xs font-semibold text-emerald-700 hover:bg-emerald-100 disabled:opacity-60"
                                >
                                  <Share2 className="h-3.5 w-3.5" />
                                  {sharingId === r.id ? 'Sharing...' : 'Share PDF'}
                                </button>
                                {canSendAutoReceipt && (() => {
                                  const targetKey = r.payment_group_key
                                    ? `g:${r.payment_group_key}`
                                    : `r:${r.id}`;
                                  const notif = rcptNotifByKey[targetKey];
                                  const isSending = Boolean(rcptAutoSendingKeys[targetKey]);
                                  const excludedCount = rcptExcludedVoidedByKey[targetKey] ?? 0;
                                  const isOptedIn = rcptOptInMap.get(r.student_id) === true;
                                  const isEligible = isReceiptEligibleForAuto(r);
                                  const isDemoted =
                                    Boolean(rcptDemotedManualKeys[targetKey]) || rcptAutoDisabled;

                                  if (isEligible && isOptedIn && !isDemoted) {
                                    return (
                                      <div className="inline-flex flex-col items-end gap-0.5">
                                        <div className="inline-flex items-center gap-1.5">
                                          {notif ? (
                                            <WhatsAppStatusBadge
                                              compact
                                              status={notif.status}
                                              errorCode={notif.error_code}
                                              retrying={isSending}
                                              onRetry={() => void handleSendAutoReceipt(r, true)}
                                            />
                                          ) : (
                                            <button
                                              type="button"
                                              disabled={isSending}
                                              onClick={() => void handleSendAutoReceipt(r)}
                                              className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3 min-h-[38px] text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-60"
                                              title={
                                                r.payment_group_key
                                                  ? 'Send consolidated text-only WhatsApp receipt for this payment group'
                                                  : 'Send text-only WhatsApp receipt'
                                              }
                                            >
                                              <Send className="h-3.5 w-3.5" />
                                              {isSending ? 'Sending...' : 'Send WA (Text)'}
                                            </button>
                                          )}
                                          <RowActionsMenu
                                            label="Send manually"
                                            disabled={sharingId === r.id}
                                            ariaLabel={`More actions for receipt ${r.receipt_no}`}
                                            onSelect={() => void handleShareReceiptPdf(r)}
                                          />
                                        </div>
                                        {excludedCount > 0 && (
                                          <span className="text-[10px] text-slate-500">
                                            Sent excluding {excludedCount} voided receipt{excludedCount === 1 ? '' : 's'}
                                          </span>
                                        )}
                                      </div>
                                    );
                                  }

                                  if (isEligible && !isOptedIn && !isDemoted) {
                                    return (
                                      <span className="text-[10px] text-slate-500 whitespace-nowrap">
                                        No WhatsApp consent, manual only
                                      </span>
                                    );
                                  }
                                  return null;
                                })()}
                                {isAdmin && r.status !== 'Voided' && (
                                  <button
                                    type="button"
                                    onClick={() =>
                                      setVoidTarget({
                                        id: r.id,
                                        receipt_no: r.receipt_no,
                                        student_name: r.student_name,
                                        fee_month: r.fee_month,
                                        amount_paid: r.amount_paid,
                                      })
                                    }
                                    className="inline-flex items-center gap-1 rounded-lg border border-rose-300 bg-rose-50 px-3 min-h-[38px] text-xs font-semibold text-rose-700 hover:bg-rose-100"
                                  >
                                    <Ban className="h-3.5 w-3.5" />
                                    Void
                                  </button>
                                )}
                              </div>
                            </td>
                          </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>

                  {/* Mobile Cards */}
                  <div className="lg:hidden space-y-3">
                    {receipts.map((r) => {
                      const isChecked = selectedReceiptIds.includes(r.id);
                      const isOtherStudent =
                        Boolean(selectedStudentId) && selectedStudentId !== r.student_id;
                      return (
                        <div
                          key={r.id}
                          className={`rounded-xl border p-4 space-y-2.5 ${
                            isChecked ? 'border-brand-300 bg-brand-50/30' : 'border-slate-200'
                          }`}
                        >
                          <div className="flex items-start justify-between gap-2">
                            <div className="flex items-start gap-2.5 min-w-0">
                              <input
                                type="checkbox"
                                checked={isChecked}
                                disabled={isOtherStudent}
                                title={
                                  isOtherStudent
                                    ? 'Combined PDFs require receipts from the same student.'
                                    : 'Select receipt for combined PDF download'
                                }
                                aria-label={`Select receipt ${r.receipt_no}`}
                                onChange={() => toggleReceiptSelection(r)}
                                className="mt-1 h-4 w-4 rounded border-slate-300 text-brand-600 focus:ring-brand-600 disabled:opacity-40 disabled:cursor-not-allowed shrink-0"
                              />
                              <div className="min-w-0">
                                <p className="font-mono text-xs font-bold text-slate-900">
                                  {r.receipt_no}
                                </p>
                                <p className="font-semibold text-slate-900 truncate mt-0.5">
                                  {r.student_name}
                                </p>
                                <p className="text-xs text-slate-500">
                                  {r.student_code} •{' '}
                                  {formatClassLabel(r.batch_name, r.batch_academic_year)}
                                </p>
                              </div>
                            </div>
                            <StatusBadge value={r.status} />
                          </div>

                        <div className="grid grid-cols-2 gap-2 text-xs bg-slate-50 rounded-lg p-2.5">
                          <div>
                            <span className="text-slate-400">Paid: </span>
                            <span className="font-bold text-slate-900">
                              {formatINR(r.amount_paid)}
                            </span>
                            {(r.discount_amount ?? 0) > 0 && (
                              <span className="ml-1.5 inline-flex items-center px-1.5 py-0.5 rounded-full text-[10px] font-semibold border border-indigo-200 bg-indigo-50 text-indigo-700">
                                -{formatINR(r.discount_amount ?? 0)} disc.
                              </span>
                            )}
                          </div>
                          <div>
                            <span className="text-slate-400">Month: </span>
                            <span className="font-medium text-slate-800">
                              {formatFeeMonth(r.fee_month)}
                            </span>
                          </div>
                          <div>
                            <span className="text-slate-400">Mode: </span>
                            <span>{r.payment_mode}</span>
                          </div>
                          <div>
                            <span className="text-slate-400">Date: </span>
                            <span>{formatDisplayDate(r.payment_date)}</span>
                          </div>
                        </div>

                        {r.void_reason && (
                          <p className="text-xs text-rose-700 bg-rose-50 rounded-lg px-2.5 py-1.5">
                            Void Reason: {r.void_reason}
                          </p>
                        )}

                        <div className="flex flex-wrap gap-2">
                          <button
                            type="button"
                            disabled={downloadingId === r.id}
                            onClick={() => void handleDownloadPdf(r.id, r.receipt_no)}
                            className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-xs font-semibold text-slate-700"
                          >
                            <Download className="h-4 w-4" />
                            Download PDF
                          </button>
                          <button
                            type="button"
                            disabled={sharingId === r.id}
                            onClick={() => void handleShareReceiptPdf(r)}
                            className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-xl border border-emerald-300 bg-emerald-50 px-3 min-h-[44px] text-xs font-semibold text-emerald-700 disabled:opacity-60"
                          >
                            <Share2 className="h-4 w-4" />
                            {sharingId === r.id ? 'Sharing...' : 'Share PDF'}
                          </button>
                          {canSendAutoReceipt && (() => {
                            const targetKey = r.payment_group_key
                              ? `g:${r.payment_group_key}`
                              : `r:${r.id}`;
                            const notif = rcptNotifByKey[targetKey];
                            const isSending = Boolean(rcptAutoSendingKeys[targetKey]);
                            const excludedCount = rcptExcludedVoidedByKey[targetKey] ?? 0;
                            const isOptedIn = rcptOptInMap.get(r.student_id) === true;
                            const isEligible = isReceiptEligibleForAuto(r);
                            const isDemoted =
                              Boolean(rcptDemotedManualKeys[targetKey]) || rcptAutoDisabled;

                            if (isEligible && isOptedIn && !isDemoted) {
                              return (
                                <div className="w-full space-y-1">
                                  <div className="flex items-center gap-2">
                                    <div className="flex-1 min-w-0">
                                      {notif ? (
                                        <WhatsAppStatusBadge
                                          status={notif.status}
                                          errorCode={notif.error_code}
                                          retrying={isSending}
                                          onRetry={() => void handleSendAutoReceipt(r, true)}
                                        />
                                      ) : (
                                        <button
                                          type="button"
                                          disabled={isSending}
                                          onClick={() => void handleSendAutoReceipt(r)}
                                          className="w-full inline-flex items-center justify-center gap-1.5 rounded-xl bg-indigo-600 px-3 min-h-[44px] text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-60"
                                        >
                                          <Send className="h-4 w-4" />
                                          {isSending
                                            ? 'Sending...'
                                            : 'Send Receipt on WhatsApp (Text Only)'}
                                        </button>
                                      )}
                                    </div>
                                    <RowActionsMenu
                                      label="Send manually"
                                      disabled={sharingId === r.id}
                                      ariaLabel={`More actions for receipt ${r.receipt_no}`}
                                      onSelect={() => void handleShareReceiptPdf(r)}
                                    />
                                  </div>
                                  {excludedCount > 0 && (
                                    <p className="text-[11px] text-slate-500">
                                      Sent excluding {excludedCount} voided receipt{excludedCount === 1 ? '' : 's'}
                                    </p>
                                  )}
                                </div>
                              );
                            }

                            if (isEligible && !isOptedIn && !isDemoted) {
                              return (
                                <p className="w-full text-[11px] text-slate-500">
                                  No WhatsApp consent, manual only
                                </p>
                              );
                            }
                            return null;
                          })()}
                          {isAdmin && r.status !== 'Voided' && (
                            <button
                              type="button"
                              onClick={() =>
                                setVoidTarget({
                                  id: r.id,
                                  receipt_no: r.receipt_no,
                                  student_name: r.student_name,
                                  fee_month: r.fee_month,
                                  amount_paid: r.amount_paid,
                                })
                              }
                              className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-xl border border-rose-300 bg-rose-50 px-3 min-h-[44px] text-xs font-semibold text-rose-700"
                            >
                              <Ban className="h-4 w-4" />
                              Void Receipt
                            </button>
                          )}
                        </div>
                      </div>
                      );
                    })}
                  </div>

                  <PaginationBar
                    page={rcptPage}
                    pageSize={20}
                    total={receiptsTotal}
                    onPageChange={setRcptPage}
                  />
                </div>
              )}
            </>
          )}
        </div>
      )}

      <RecordPaymentModal
        target={paymentTarget}
        feeHeads={feeHeads}
        defaultFeeHeadId={ledgerFeeHeadId}
        onClose={() => setPaymentTarget(null)}
        onSuccess={(receipt) => {
          setPaymentTarget(null);
          showToast(`Receipt ${receipt.receipt_no} created (${receipt.status}).`, 'success');
          if (activeTab === 'ledger') {
            void loadLedger();
          } else {
            void loadReceipts();
          }
        }}
      />

      <BulkPaymentModal
        target={bulkTarget}
        feeHeads={feeHeads}
        isSchoolMode={terms.isSchool}
        isAdmin={isAdmin}
        onClose={() => setBulkTarget(null)}
        onSuccess={() => {
          if (activeTab === 'ledger') {
            void loadLedger();
          } else {
            void loadReceipts();
          }
        }}
      />

      <VoidReceiptModal
        target={voidTarget}
        onClose={() => setVoidTarget(null)}
        onSuccess={(res) => {
          setVoidTarget(null);
          showToast(`Receipt ${res.receipt_no} has been voided.`, 'success');
          if (activeTab === 'ledger') {
            void loadLedger();
          } else {
            void loadReceipts();
          }
        }}
      />
    </div>
  );
}
