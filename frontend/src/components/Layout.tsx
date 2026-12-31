import React, { useState } from 'react';
import { NavLink, Outlet, useNavigate } from 'react-router-dom';
import {
  Archive,
  Award,
  BookOpen,
  Building2,
  CalendarCheck2,
  ClipboardList,
  FileBarChart2,
  HelpCircle,
  IndianRupee,
  Layers,
  LayoutDashboard,
  LogOut,
  Menu,
  MessageSquareText,
  Settings,
  ShieldCheck,
  UserCog,
  Users,
  X,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import type { UserRole } from '../types/api';
import { getTerms } from '../utils/terminology';
import { TenantLockoutBanner } from './TenantLockoutBanner';
import { StatusBadge } from './ViewStates';

interface NavItem {
  to: string;
  label: string;
  shortLabel?: string;
  icon: React.ComponentType<{ className?: string }>;
  roles: UserRole[];
  end?: boolean;
}

const NAV_ITEMS: NavItem[] = [
  {
    to: '/super-admin',
    label: 'Super Admin Portal',
    shortLabel: 'Institutes',
    icon: Building2,
    roles: ['super_admin'],
  },
  {
    to: '/dashboard',
    label: 'Dashboard',
    shortLabel: 'Home',
    icon: LayoutDashboard,
    roles: ['admin', 'operator', 'viewer'],
  },
  {
    to: '/teacher',
    label: 'Teacher Portal',
    shortLabel: 'Home',
    icon: LayoutDashboard,
    roles: ['teacher'],
    end: true,
  },
  {
    to: '/teacher/students',
    label: 'My Students',
    shortLabel: 'Students',
    icon: Users,
    roles: ['teacher'],
  },
  {
    to: '/attendance',
    label: 'Attendance',
    shortLabel: 'Attend',
    icon: CalendarCheck2,
    roles: ['admin', 'operator', 'viewer', 'teacher'],
  },
  {
    to: '/students',
    label: 'Students',
    shortLabel: 'Students',
    icon: Users,
    roles: ['admin', 'operator', 'viewer'],
  },
  {
    to: '/fees',
    label: 'Fee Ledger & Receipts',
    shortLabel: 'Fees',
    icon: IndianRupee,
    roles: ['admin', 'operator', 'viewer'],
  },
  {
    to: '/fee-heads',
    label: 'Fee Heads & Overrides',
    icon: Layers,
    roles: ['admin'],
  },
  {
    to: '/batches',
    label: 'Batches & Classes',
    icon: BookOpen,
    roles: ['admin', 'operator', 'viewer'],
  },
  {
    to: '/messages',
    label: 'Messages',
    shortLabel: 'Messages',
    icon: MessageSquareText,
    roles: ['admin', 'operator', 'viewer'],
  },
  {
    to: '/tests-and-marks',
    label: 'Tests & Marks',
    shortLabel: 'Marks',
    icon: Award,
    roles: ['admin', 'operator', 'viewer'],
  },
  {
    to: '/reports',
    label: 'Reports & Exports',
    icon: FileBarChart2,
    roles: ['admin', 'operator', 'viewer'],
  },
  {
    to: '/users',
    label: 'Staff Accounts',
    icon: UserCog,
    roles: ['admin'],
  },
  {
    to: '/audit-logs',
    label: 'Audit Trail',
    icon: ClipboardList,
    roles: ['admin'],
  },
  {
    to: '/archived',
    label: 'Archived',
    icon: Archive,
    roles: ['admin', 'operator', 'viewer'],
  },
  {
    to: '/help',
    label: 'Help Guide',
    icon: HelpCircle,
    roles: ['admin', 'operator', 'viewer', 'teacher'],
  },
  {
    to: '/settings',
    label: 'Institute Settings',
    icon: Settings,
    roles: ['admin', 'operator', 'viewer'],
  },
];

export function Layout() {
  const { user, logout, lockout } = useAuth();
  const navigate = useNavigate();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const terms = getTerms(user?.institute_type);
  const visibleNav = NAV_ITEMS.filter((item) => (user ? item.roles.includes(user.role) : false)).map(
    (item) => {
      if (item.to === '/batches') {
        return {
          ...item,
          label: terms.isSchool ? 'Classes & Sections' : 'Batches & Classes',
        };
      }
      if (item.to === '/teacher') {
        return { ...item, label: `${terms.supervisor} Home` };
      }
      return item;
    },
  );
  const bottomQuickNav = visibleNav.slice(0, 4);

  const handleLogout = () => {
    logout();
    navigate('/login', { replace: true });
  };

  const renderNavLinks = (onNavigate?: () => void) => (
    <nav className="space-y-1" aria-label="Primary navigation">
      {visibleNav.map((item) => {
        const Icon = item.icon;
        return (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            onClick={onNavigate}
            className={({ isActive }) =>
              `flex items-center gap-3 rounded-xl px-3.5 min-h-[44px] text-sm font-medium transition-colors ${
                isActive
                  ? 'bg-brand-600 text-white shadow-sm'
                  : 'text-slate-700 hover:bg-slate-100 hover:text-slate-900'
              }`
            }
          >
            <Icon className="h-5 w-5 shrink-0" />
            <span className="truncate">{item.label}</span>
          </NavLink>
        );
      })}
    </nav>
  );

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col lg:flex-row">
      {/* Desktop Sidebar */}
      <aside className="hidden lg:flex lg:w-64 lg:flex-col lg:fixed lg:inset-y-0 border-r border-slate-200 bg-white z-30">
        <div className="flex items-center gap-2.5 px-5 h-16 border-b border-slate-200">
          <div className="h-9 w-9 rounded-xl bg-brand-600 text-white flex items-center justify-center font-bold shadow-sm">
            CP
          </div>
          <div className="min-w-0">
            <p className="text-base font-bold text-slate-900 leading-tight truncate">ClassPulse</p>
            <p className="text-[11px] text-slate-500 truncate">
              {user?.role === 'super_admin'
                ? 'Platform Super Admin'
                : user?.institute_name || 'Tuition & Fee Manager'}
            </p>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto p-3">{renderNavLinks()}</div>

        {user && (
          <div className="p-3 border-t border-slate-200 bg-slate-50/70 space-y-2.5">
            <div className="flex items-start justify-between gap-2 px-2">
              <div className="min-w-0">
                <p className="text-sm font-semibold text-slate-900 truncate">{user.full_name}</p>
                <p className="text-xs text-slate-500 truncate">{user.email}</p>
              </div>
              <StatusBadge value={user.role} />
            </div>
            <button
              type="button"
              onClick={handleLogout}
              className="w-full inline-flex items-center justify-center gap-2 rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm font-medium text-slate-700 hover:bg-slate-100 transition-colors"
            >
              <LogOut className="h-4 w-4" />
              Sign Out
            </button>
          </div>
        )}
      </aside>

      {/* Mobile / Tablet Top Bar */}
      <header className="lg:hidden sticky top-0 z-30 bg-white border-b border-slate-200 px-3 h-14 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <button
            type="button"
            onClick={() => setMobileMenuOpen(true)}
            aria-label="Open navigation menu"
            className="inline-flex items-center justify-center rounded-xl text-slate-700 hover:bg-slate-100 min-h-[44px] min-w-[44px]"
          >
            <Menu className="h-6 w-6" />
          </button>
          <div className="flex items-center gap-2 min-w-0">
            <div className="h-8 w-8 rounded-lg bg-brand-600 text-white flex items-center justify-center text-xs font-bold shrink-0">
              CP
            </div>
            <span className="font-bold text-slate-900 truncate">ClassPulse</span>
          </div>
        </div>

        {user && (
          <div className="flex items-center gap-2 shrink-0">
            <StatusBadge value={user.role} />
            <button
              type="button"
              onClick={handleLogout}
              aria-label="Sign out"
              className="inline-flex items-center justify-center rounded-xl text-slate-600 hover:bg-slate-100 min-h-[44px] min-w-[44px]"
            >
              <LogOut className="h-5 w-5" />
            </button>
          </div>
        )}
      </header>

      {/* Mobile Slide-Out Drawer */}
      {mobileMenuOpen && (
        <div
          className="lg:hidden fixed inset-0 z-50 flex"
          role="dialog"
          aria-modal="true"
          aria-label="Mobile navigation drawer"
        >
          <div
            className="fixed inset-0 bg-slate-900/50 backdrop-blur-xs"
            onClick={() => setMobileMenuOpen(false)}
          />
          <div className="relative w-72 max-w-[85vw] bg-white h-full shadow-xl flex flex-col z-10">
            <div className="flex items-center justify-between px-4 h-14 border-b border-slate-200">
              <div className="flex items-center gap-2">
                <div className="h-8 w-8 rounded-lg bg-brand-600 text-white flex items-center justify-center text-xs font-bold">
                  CP
                </div>
                <span className="font-bold text-slate-900">ClassPulse</span>
              </div>
              <button
                type="button"
                onClick={() => setMobileMenuOpen(false)}
                aria-label="Close navigation menu"
                className="inline-flex items-center justify-center rounded-xl text-slate-500 hover:bg-slate-100 min-h-[44px] min-w-[44px]"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <div className="flex-1 overflow-y-auto p-3">
              {renderNavLinks(() => setMobileMenuOpen(false))}
            </div>
            {user && (
              <div className="p-4 border-t border-slate-200 bg-slate-50 space-y-3">
                <div className="flex items-center gap-2">
                  <ShieldCheck className="h-4 w-4 text-brand-600 shrink-0" />
                  <div className="min-w-0">
                    <p className="text-sm font-semibold text-slate-900 truncate">
                      {user.full_name}
                    </p>
                    <p className="text-xs text-slate-500 truncate">{user.email}</p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={handleLogout}
                  className="w-full inline-flex items-center justify-center gap-2 rounded-xl border border-slate-300 bg-white px-3 min-h-[44px] text-sm font-medium text-slate-700 hover:bg-slate-100"
                >
                  <LogOut className="h-4 w-4" />
                  Sign Out
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Main Content */}
      <main className={`flex-1 lg:pl-64 ${bottomQuickNav.length > 1 ? 'pb-20' : 'pb-6'} lg:pb-8 min-w-0`}>
        <div className="max-w-7xl mx-auto px-3 sm:px-6 lg:px-8 py-4 sm:py-6 space-y-4">
          {lockout ? (
            <TenantLockoutBanner lockout={lockout} onSignOut={handleLogout} />
          ) : (
            <Outlet />
          )}
        </div>
      </main>

      {/* Mobile Bottom Quick Nav */}
      {bottomQuickNav.length > 1 && (
        <nav
          aria-label="Mobile quick navigation"
          className="lg:hidden fixed bottom-0 inset-x-0 z-30 bg-white border-t border-slate-200 grid grid-cols-4 h-16 px-1"
        >
          {bottomQuickNav.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                className={({ isActive }) =>
                  `flex flex-col items-center justify-center gap-0.5 text-[11px] font-medium min-h-[44px] rounded-lg mx-0.5 my-1 transition-colors ${
                    isActive ? 'text-brand-700 bg-brand-50' : 'text-slate-600 hover:text-slate-900'
                  }`
                }
              >
                <Icon className="h-5 w-5" />
                <span className="truncate max-w-full px-1">{item.shortLabel ?? item.label}</span>
              </NavLink>
            );
          })}
        </nav>
      )}
    </div>
  );
}
