import React, { useMemo, useState } from 'react';
import {
  BookOpen,
  Building2,
  CalendarCheck2,
  ChevronDown,
  ChevronUp,
  Filter,
  HelpCircle,
  IndianRupee,
  Layers,
  ShieldCheck,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { getTerms } from '../utils/terminology';

interface GuideSection {
  id: string;
  title: string;
  subtitle: string;
  icon: React.ComponentType<{ className?: string }>;
  content: React.ReactNode;
}

export function HelpPage() {
  const { user } = useAuth();
  const terms = getTerms(user?.institute_type);

  const [openIds, setOpenIds] = useState<Record<string, boolean>>({
    'mode-comparison': true,
    'role-permissions': true,
  });

  const toggleSection = (id: string) => {
    setOpenIds((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const sections: GuideSection[] = useMemo(
    () => [
      {
        id: 'mode-comparison',
        title: '1. School Mode vs. Tuition Mode',
        subtitle: `Currently in ${terms.modeLabel} (${terms.batch} / ${terms.supervisor})`,
        icon: Building2,
        content: (
          <div className="space-y-2.5 text-xs sm:text-sm text-slate-700">
            <div className="rounded-xl bg-slate-50 border border-slate-200/80 px-3.5 py-2.5">
              <span className="font-semibold text-slate-900">Mode Switching: </span>
              A <code className="font-mono text-xs bg-slate-200/70 px-1 rounded">super_admin</code>{' '}
              can switch an institute between <strong>Tuition Mode</strong> and{' '}
              <strong>School Mode</strong> from the Super Admin portal.
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <div className="rounded-xl bg-white border border-slate-200 px-3.5 py-2.5">
                <p className="font-semibold text-slate-900">Tuition Mode</p>
                <p className="text-xs text-slate-600 mt-0.5">
                  Uses <strong>Batch / Class Supervisor</strong> terminology with the system{' '}
                  <strong>Tuition Fee</strong> head.
                </p>
              </div>
              <div className="rounded-xl bg-indigo-50/60 border border-indigo-200 px-3.5 py-2.5">
                <p className="font-semibold text-indigo-950">School Mode</p>
                <p className="text-xs text-indigo-900/80 mt-0.5">
                  Unlocks <strong>Class &amp; Section / Class Teacher</strong> terminology, custom
                  fee heads, and optional monthly fee heads during student enrollment.
                </p>
              </div>
            </div>
          </div>
        ),
      },
      {
        id: 'daily-workflow',
        title: '2. Daily Staff Workflow',
        subtitle: `From creating ${terms.batches.toLowerCase()} to collecting fees and PDF receipts`,
        icon: CalendarCheck2,
        content: (
          <ol className="space-y-2 text-xs sm:text-sm text-slate-700">
            <li className="rounded-xl bg-slate-50 border border-slate-200/80 px-3.5 py-2.5">
              <strong className="text-slate-900">1. Create {terms.batches}:</strong> Set up active{' '}
              {terms.batches.toLowerCase()} with default monthly fees and an optional academic year
              (e.g., 2026-27).
            </li>
            <li className="rounded-xl bg-slate-50 border border-slate-200/80 px-3.5 py-2.5">
              <strong className="text-slate-900">2. Enroll Students:</strong> Add student and parent
              WhatsApp details.
              {terms.isSchool
                ? ' In School Mode, check any optional monthly fee heads (such as Bus-Fee) directly in the enrollment form.'
                : ' In School Mode, admins can also check optional monthly fee heads (such as Bus-Fee) during enrollment.'}
            </li>
            <li className="rounded-xl bg-slate-50 border border-slate-200/80 px-3.5 py-2.5">
              <strong className="text-slate-900">3. Mark Attendance:</strong> Record bulk attendance
              as Present, Absent, or Late. Sheets auto-lock after saving (use{' '}
              <strong>Unlock to Edit</strong> for corrections) and absent alerts can be sent on
              WhatsApp.
            </li>
            <li className="rounded-xl bg-slate-50 border border-slate-200/80 px-3.5 py-2.5">
              <strong className="text-slate-900">4. Collect Fees &amp; Download PDFs:</strong>{' '}
              Record payments with automatic receipt generation, then download or share PDF receipts
              from <strong>Receipts History</strong>.
            </li>
          </ol>
        ),
      },
      {
        id: 'fee-heads',
        title: '3. Fee Heads (Monthly vs. One-Time / Term / Annual)',
        subtitle: 'Recurring monthly heads vs. pay-on-demand heads',
        icon: Layers,
        content: (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-xs sm:text-sm">
            <div className="rounded-xl bg-slate-50 border border-slate-200/80 px-3.5 py-3 space-y-1">
              <p className="font-semibold text-slate-900">Monthly (Recurring)</p>
              <p className="text-xs text-slate-600">
                Billed every month (excluding Holiday / Non-Billing months). Examples:{' '}
                <strong>Tuition Fee</strong> (system default) and opt-in heads like{' '}
                <strong>Bus-Fee</strong> via Student Fee Overrides.
              </p>
            </div>
            <div className="rounded-xl bg-slate-50 border border-slate-200/80 px-3.5 py-3 space-y-1">
              <p className="font-semibold text-slate-900">
                One-Time / Term / Annual (Pay on Demand)
              </p>
              <p className="text-xs text-slate-600">
                Non-monthly heads collected when due with automatic duplicate-payment protection.
                Example: <strong>Annual Academic Fee — ₹55,000</strong>.
              </p>
            </div>
          </div>
        ),
      },
      {
        id: 'payment-options',
        title: '4. Full, Half, Term-Based & Custom Payments',
        subtitle: 'Example: Annual Academic Fee (₹55,000)',
        icon: IndianRupee,
        content: (
          <div className="space-y-2.5 text-xs sm:text-sm text-slate-700">
            <p className="text-xs text-slate-600">
              Collect the <strong>Annual Academic Fee (₹55,000)</strong> under the same{' '}
              <code className="font-mono text-xs bg-slate-200/70 px-1 rounded">fee_head</code> and
              starting{' '}
              <code className="font-mono text-xs bg-slate-200/70 px-1 rounded">fee_month</code>{' '}
              until the balance reaches <strong>₹0.00</strong>:
            </p>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
              <div className="rounded-xl bg-emerald-50/70 border border-emerald-200 px-3.5 py-2.5">
                <p className="font-semibold text-emerald-950">Full Payment</p>
                <p className="text-xs text-emerald-900/90 mt-0.5">
                  ₹55,000 → Status <strong>Paid</strong> (balance ₹0.00).
                </p>
              </div>
              <div className="rounded-xl bg-amber-50/70 border border-amber-200 px-3.5 py-2.5">
                <p className="font-semibold text-amber-950">Term-1 + Term-2</p>
                <p className="text-xs text-amber-900/90 mt-0.5">
                  ₹30,000 <strong>Partial</strong> (remark &ldquo;Term-1&rdquo;) + ₹25,000{' '}
                  <strong>Paid</strong> (remark &ldquo;Term-2&rdquo;).
                </p>
              </div>
              <div className="rounded-xl bg-slate-50 border border-slate-200 px-3.5 py-2.5">
                <p className="font-semibold text-slate-900">Custom Installments</p>
                <p className="text-xs text-slate-600 mt-0.5">
                  Any flexible partial amounts recorded against the same fee head and starting month
                  until balance reaches ₹0.00.
                </p>
              </div>
            </div>
          </div>
        ),
      },
      {
        id: 'ledger-reminders',
        title: '5. Filtering Fee Ledger & Reminders',
        subtitle: 'Switch Fee Heads and send pre-filled WhatsApp payment reminders',
        icon: Filter,
        content: (
          <div className="space-y-2 text-xs sm:text-sm text-slate-700">
            <div className="rounded-xl bg-slate-50 border border-slate-200/80 px-3.5 py-2.5">
              <strong className="text-slate-900">Fee Head Dropdown:</strong> In{' '}
              <strong>Fee Ledger &amp; Receipts</strong>, use the <strong>Fee Head</strong> dropdown
              to switch between active heads (e.g., <em>Tuition Fee</em>, <em>Bus-Fee</em>,{' '}
              <em>Annual Academic Fee</em>) and inspect each head&apos;s due, paid, and remaining
              amounts.
            </div>
            <div className="rounded-xl bg-slate-50 border border-slate-200/80 px-3.5 py-2.5">
              <strong className="text-slate-900">WhatsApp Reminders:</strong> Click{' '}
              <strong>Remind</strong> on any unpaid row to open a pre-filled WhatsApp message
              showing the fee head, month, exact balance due, and institute UPI ID.
            </div>
          </div>
        ),
      },
      {
        id: 'role-permissions',
        title: '6. Role Permissions Table',
        subtitle: `admin, operator, viewer, and ${terms.supervisor.toLowerCase()} access at a glance`,
        icon: ShieldCheck,
        content: (
          <div className="space-y-3">
            <div className="overflow-x-auto rounded-xl border border-slate-200">
              <table className="w-full text-left text-xs sm:text-sm min-w-[540px]">
                <thead className="bg-slate-50 border-b border-slate-200 text-xs uppercase text-slate-500">
                  <tr>
                    <th className="py-2.5 px-3">Feature / Action</th>
                    <th className="py-2.5 px-3 text-center">Admin</th>
                    <th className="py-2.5 px-3 text-center">Operator</th>
                    <th className="py-2.5 px-3 text-center">Viewer</th>
                    <th className="py-2.5 px-3 text-center">{terms.supervisor}</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  <tr>
                    <td className="py-2.5 px-3 font-medium text-slate-900">
                      Dashboard, Reports &amp; Audit Trail
                    </td>
                    <td className="py-2.5 px-3 text-center text-emerald-700 font-semibold">Full</td>
                    <td className="py-2.5 px-3 text-center text-slate-600">Dashboard &amp; Att.</td>
                    <td className="py-2.5 px-3 text-center text-amber-700 font-medium">Read-Only</td>
                    <td className="py-2.5 px-3 text-center text-slate-600">Assigned Only</td>
                  </tr>
                  <tr>
                    <td className="py-2.5 px-3 font-medium text-slate-900">
                      Manage {terms.batches}, Settings &amp; Staff
                    </td>
                    <td className="py-2.5 px-3 text-center text-emerald-700 font-semibold">Yes</td>
                    <td className="py-2.5 px-3 text-center text-slate-400">No</td>
                    <td className="py-2.5 px-3 text-center text-slate-400">No</td>
                    <td className="py-2.5 px-3 text-center text-slate-400">No</td>
                  </tr>
                  <tr>
                    <td className="py-2.5 px-3 font-medium text-slate-900">
                      Enroll Students &amp; Mark Attendance
                    </td>
                    <td className="py-2.5 px-3 text-center text-emerald-700 font-semibold">Yes</td>
                    <td className="py-2.5 px-3 text-center text-emerald-700 font-semibold">Yes</td>
                    <td className="py-2.5 px-3 text-center text-slate-400">Read-Only</td>
                    <td className="py-2.5 px-3 text-center text-indigo-700 font-medium">
                      Attendance &amp; Alerts*
                    </td>
                  </tr>
                  <tr>
                    <td className="py-2.5 px-3 font-medium text-slate-900">
                      Collect Fees &amp; Send WhatsApp Reminders
                    </td>
                    <td className="py-2.5 px-3 text-center text-emerald-700 font-semibold">Yes</td>
                    <td className="py-2.5 px-3 text-center text-emerald-700 font-semibold">Yes</td>
                    <td className="py-2.5 px-3 text-center text-slate-400">Read-Only</td>
                    <td className="py-2.5 px-3 text-center text-amber-700 font-medium">
                      Read-Only**
                    </td>
                  </tr>
                  <tr>
                    <td className="py-2.5 px-3 font-medium text-slate-900">
                      Void Fee Receipts &amp; Year-End Rollover
                    </td>
                    <td className="py-2.5 px-3 text-center text-emerald-700 font-semibold">Yes</td>
                    <td className="py-2.5 px-3 text-center text-slate-400">No</td>
                    <td className="py-2.5 px-3 text-center text-slate-400">No</td>
                    <td className="py-2.5 px-3 text-center text-slate-400">No</td>
                  </tr>
                  <tr>
                    <td className="py-2.5 px-3 font-medium text-slate-900">
                      Fee Heads &amp; Student Fee Overrides
                    </td>
                    <td className="py-2.5 px-3 text-center text-emerald-700 font-semibold">Yes</td>
                    <td className="py-2.5 px-3 text-center text-slate-400">No</td>
                    <td className="py-2.5 px-3 text-center text-slate-400">No</td>
                    <td className="py-2.5 px-3 text-center text-slate-400">No</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div className="rounded-xl bg-indigo-50/60 border border-indigo-200 px-3.5 py-2.5 text-xs text-indigo-950 space-y-1">
              <p>
                <strong>
                  {terms.supervisor} (<code className="font-mono">teacher</code>):
                </strong>{' '}
                Scoped strictly to their assigned {terms.batches.toLowerCase()}: views assigned
                students, marks/updates daily attendance, sends WhatsApp absent/late alerts, and
                views fee status.
              </p>
              <p className="text-indigo-900/80">
                * Cannot enroll students, record/void receipts, manage Fee Heads, or access
                institute-wide settings/users.
              </p>
            </div>
          </div>
        ),
      },
    ],
    [terms.batch, terms.batches, terms.isSchool, terms.modeLabel, terms.supervisor],
  );

  return (
    <div className="space-y-6 max-w-4xl">
      <div className="flex items-start gap-3">
        <div className="h-10 w-10 rounded-xl bg-brand-50 text-brand-700 flex items-center justify-center shrink-0 mt-0.5">
          <HelpCircle className="h-5 w-5" />
        </div>
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Help &amp; Quick Guide</h1>
          <p className="text-sm text-slate-600 mt-0.5">
            ClassPulse v3.0.0 workflow guide — {terms.modeLabel} ({terms.batch} /{' '}
            {terms.supervisor})
          </p>
        </div>
      </div>

      <div className="space-y-3">
        {sections.map((section) => {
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
                <div className="px-4 sm:px-5 pb-4 pt-3 border-t border-slate-100">
                  {section.content}
                </div>
              )}
            </div>
          );
        })}
      </div>

      <p className="text-xs text-slate-500 flex items-center gap-1.5">
        <BookOpen className="h-3.5 w-3.5 shrink-0" />
        Need additional help? Contact your institute administrator or platform support.
      </p>
    </div>
  );
}
