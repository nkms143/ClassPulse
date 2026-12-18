import React, { useState } from 'react';
import {
  Archive,
  BookOpen,
  CalendarCheck2,
  CalendarRange,
  ChevronDown,
  ChevronUp,
  HelpCircle,
  IndianRupee,
} from 'lucide-react';

interface GuideSection {
  id: string;
  title: string;
  subtitle: string;
  icon: React.ComponentType<{ className?: string }>;
  points: Array<{ label: string; detail: string }>;
}

const GUIDE_SECTIONS: GuideSection[] = [
  {
    id: 'getting-started',
    title: '1. Getting Started',
    subtitle: 'Institute Settings, Academic Year & Non-Billing Months, and creating batches',
    icon: BookOpen,
    points: [
      {
        label: 'Institute Settings',
        detail:
          'Configure your institute name, address, phone, and UPI ID under Settings. These appear on all PDF fee receipts and WhatsApp payment reminders.',
      },
      {
        label: 'Holiday / Non-Billing Months',
        detail:
          'Select the Academic Year (Jun–May) and toggle any vacation/holiday months for the whole institute or a specific batch. Non-billing months are excluded from fee dues and overdue alerts.',
      },
      {
        label: 'Batches & Academic Year',
        detail:
          'Create active batches with a default monthly fee and optional Academic Year (e.g., 2026-27) so year-end reports and rollovers stay cleanly separated.',
      },
    ],
  },
  {
    id: 'daily-attendance',
    title: '2. Daily Attendance',
    subtitle: 'Marking bulk attendance, auto-lock after save, Unlock to Edit, and WhatsApp alerts',
    icon: CalendarCheck2,
    points: [
      {
        label: 'Bulk Marking',
        detail:
          'Pick an active batch and date, mark students as Present, Absent, or Late, and click Save Attendance.',
      },
      {
        label: 'Auto-Lock & Unlock to Edit',
        detail:
          'Saved attendance sheets auto-lock to prevent accidental edits. Admin or Operator can click Unlock to Edit, confirm, make updates, and re-save.',
      },
      {
        label: 'WhatsApp Absent Alerts',
        detail:
          'Use the WhatsApp Alert button next to absent students to open a pre-filled message for parents and log the alert as sent.',
      },
    ],
  },
  {
    id: 'fee-ledger',
    title: '3. Fee Ledger & Receipts',
    subtitle: 'Partial vs. full payments, prior overdue dues, PDF receipts, and Admin voiding',
    icon: IndianRupee,
    points: [
      {
        label: 'Partial & Full Payments + Discounts',
        detail:
          'Click Record Payment on any student row. Enter the amount paid and any optional Discount / Rebate with reason; the live settlement summary shows the remaining balance.',
      },
      {
        label: 'Prior Overdue Dues',
        detail:
          'Students with unpaid balances from earlier months display a Prior Overdue badge. Click Pay Older Dues to jump directly to the earliest unpaid month.',
      },
      {
        label: 'PDF Receipts & WhatsApp Share',
        detail:
          'Download or Share PDF receipts from the Receipts tab (uses native file sharing on supported mobile devices or falls back to a formatted WhatsApp link).',
      },
      {
        label: 'Voiding Receipts (Admin Only)',
        detail:
          'Confirmed receipts are immutable. Only an Admin can void an erroneous receipt with a mandatory void reason; voided PDFs automatically carry a VOID watermark.',
      },
    ],
  },
  {
    id: 'year-end-rollover',
    title: '4. Year-End Rollover Wizard',
    subtitle: 'Promote, retain, graduate, dropout, batch mapping, and Include in Rollover',
    icon: CalendarRange,
    points: [
      {
        label: 'Include in Rollover Checkboxes',
        detail:
          'In Step 2, check Include in Rollover only for the source batches you want to roll over right now. Unchecked batches and their students are left untouched.',
      },
      {
        label: 'Best Practice: New Academic-Year Batch',
        detail:
          'Map each included source batch to a new target batch (e.g., "Grade 10 (2027-28)") and optionally archive the old batch once the rollover completes.',
      },
      {
        label: 'Student Actions',
        detail:
          'Promote moves a student to the mapped target batch; Retain keeps them in their current batch for the new year; Graduate and Dropout mark the student Inactive while preserving all history.',
      },
      {
        label: 'Dry-Run Preview & Idempotent Execute',
        detail:
          'Always review the Preview step (summary counts, fee changes, and carried unpaid balances) before clicking Confirm & Execute.',
      },
    ],
  },
  {
    id: 'archived-data',
    title: '5. Archived Data',
    subtitle: 'Closed batches, inactive students, and collecting lingering unpaid prior dues',
    icon: Archive,
    points: [
      {
        label: 'Clean Daily Screens',
        detail:
          'Daily screens (Batches, Students, Attendance, Fee Ledger) default to Active records only so staff stay focused on current classes.',
      },
      {
        label: 'Viewing Closed Batches & Inactive Students',
        detail:
          'Open Archived from the sidebar to browse Closed Batches (Admin can reactivate if needed) and Inactive Students along with their Profile / Fee History timeline.',
      },
      {
        label: 'Collecting Lingering Prior Dues',
        detail:
          'On any inactive student row, click Settle Dues to view unpaid prior-month balances and record a final payment.',
      },
    ],
  },
];

export function HelpPage() {
  const [openIds, setOpenIds] = useState<Record<string, boolean>>({
    'getting-started': true,
  });

  const toggleSection = (id: string) => {
    setOpenIds((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  return (
    <div className="space-y-6 max-w-4xl">
      <div className="flex items-start gap-3">
        <div className="h-10 w-10 rounded-xl bg-brand-50 text-brand-700 flex items-center justify-center shrink-0 mt-0.5">
          <HelpCircle className="h-5 w-5" />
        </div>
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Help &amp; Quick Guide</h1>
          <p className="text-sm text-slate-600 mt-0.5">
            Step-by-step workflow reference for ClassPulse staff
          </p>
        </div>
      </div>

      <div className="space-y-3">
        {GUIDE_SECTIONS.map((section) => {
          const Icon = section.icon;
          const isOpen = Boolean(openIds[section.id]);

          return (
            <div
              key={section.id}
              className="rounded-2xl border border-slate-200 bg-white shadow-sm overflow-hidden"
            >
              <button
                type="button"
                aria-expanded={isOpen}
                onClick={() => toggleSection(section.id)}
                className="w-full px-4 sm:px-5 py-3.5 min-h-[56px] flex items-center justify-between gap-3 text-left hover:bg-slate-50/70 transition-colors"
              >
                <div className="flex items-center gap-3 min-w-0">
                  <div className="h-9 w-9 rounded-xl bg-slate-100 text-slate-700 flex items-center justify-center shrink-0">
                    <Icon className="h-4 w-4" />
                  </div>
                  <div className="min-w-0">
                    <h2 className="text-sm sm:text-base font-semibold text-slate-900">
                      {section.title}
                    </h2>
                    <p className="text-xs text-slate-500 truncate">{section.subtitle}</p>
                  </div>
                </div>
                <span className="text-slate-400 shrink-0">
                  {isOpen ? (
                    <ChevronUp className="h-5 w-5" />
                  ) : (
                    <ChevronDown className="h-5 w-5" />
                  )}
                </span>
              </button>

              {isOpen && (
                <div className="px-4 sm:px-5 pb-4 pt-1 border-t border-slate-100 space-y-2.5">
                  {section.points.map((pt) => (
                    <div
                      key={pt.label}
                      className="rounded-xl bg-slate-50 border border-slate-200/80 px-3.5 py-2.5 text-xs sm:text-sm"
                    >
                      <span className="font-semibold text-slate-900">{pt.label}: </span>
                      <span className="text-slate-700">{pt.detail}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
