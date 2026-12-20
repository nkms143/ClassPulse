import React, { useState } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { AlertCircle, Eye, EyeOff, Lock, Mail, Sparkles } from 'lucide-react';
import { ApiError } from '../api/client';
import { TenantLockoutBanner } from '../components/TenantLockoutBanner';
import { useAuth } from '../context/AuthContext';
import { EMAIL_REGEX } from '../utils/format';

export function LoginPage() {
  const { isAuthenticated, isLoading, user, login, lockout, clearLockout } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const rawFrom = (location.state as { from?: { pathname?: string } } | null)?.from?.pathname;
  const tenantDefault = rawFrom && rawFrom !== '/super-admin' && rawFrom !== '/login' ? rawFrom : '/dashboard';

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  if (!isLoading && isAuthenticated && user) {
    const dest =
      user.role === 'super_admin'
        ? '/super-admin'
        : user.role === 'teacher'
          ? '/teacher'
          : tenantDefault;
    return <Navigate to={dest} replace />;
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedEmail = email.trim();

    if (trimmedEmail.length < 5 || trimmedEmail.length > 255 || !EMAIL_REGEX.test(trimmedEmail)) {
      setErrorMsg('Please enter a valid email address.');
      return;
    }
    if (!password || password.length > 128) {
      setErrorMsg('Please enter your password.');
      return;
    }

    setSubmitting(true);
    setErrorMsg(null);
    clearLockout();
    try {
      const loggedInUser = await login(trimmedEmail, password);
      const dest =
        loggedInUser.role === 'super_admin'
          ? '/super-admin'
          : loggedInUser.role === 'teacher'
            ? '/teacher'
            : tenantDefault;
      navigate(dest, { replace: true });
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.errorCode !== 'TRIAL_EXPIRED' && err.errorCode !== 'INSTITUTE_SUSPENDED') {
          setErrorMsg(err.message);
        }
      } else {
        setErrorMsg('Unable to sign in. Please try again.');
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-50 via-indigo-50/40 to-slate-100 flex items-center justify-center p-4">
      <div className="w-full max-w-md bg-white rounded-2xl shadow-xl border border-slate-200 p-6 sm:p-8 space-y-6">
        <div className="text-center space-y-2">
          <div className="mx-auto h-12 w-12 rounded-2xl bg-brand-600 text-white flex items-center justify-center text-lg font-bold shadow-md">
            CP
          </div>
          <h1 className="text-2xl font-bold text-slate-900">ClassPulse</h1>
          <p className="text-sm text-slate-600">
            Tuition Fee &amp; Attendance Manager — Staff Portal
          </p>
        </div>

        {lockout && <TenantLockoutBanner lockout={lockout} onDismiss={clearLockout} />}

        {errorMsg && !lockout && (
          <div
            role="alert"
            className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800 flex items-start gap-2.5"
          >
            <AlertCircle className="h-5 w-5 text-rose-600 shrink-0 mt-0.5" />
            <span>{errorMsg}</span>
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4" noValidate>
          <div>
            <label htmlFor="login-email" className="block text-sm font-medium text-slate-700 mb-1">
              Staff Email
            </label>
            <div className="relative">
              <Mail className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                id="login-email"
                type="email"
                autoComplete="email"
                required
                maxLength={255}
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="name@institute.com"
                className="w-full rounded-xl border border-slate-300 pl-10 pr-3.5 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
              />
            </div>
          </div>

          <div>
            <div className="flex items-center justify-between mb-1">
              <label
                htmlFor="login-password"
                className="block text-sm font-medium text-slate-700"
              >
                Password
              </label>
              <Link
                to="/forgot-password"
                className="text-xs font-semibold text-brand-600 hover:text-brand-700 hover:underline py-1"
              >
                Forgot password?
              </Link>
            </div>
            <div className="relative">
              <Lock className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                id="login-password"
                type={showPassword ? 'text' : 'password'}
                autoComplete="current-password"
                required
                maxLength={128}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter your password"
                className="w-full rounded-xl border border-slate-300 pl-10 pr-12 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
              />
              <button
                type="button"
                onClick={() => setShowPassword((prev) => !prev)}
                aria-label={showPassword ? 'Hide password' : 'Show password'}
                className="absolute right-1 top-1/2 -translate-y-1/2 min-h-[40px] min-w-[40px] flex items-center justify-center text-slate-400 hover:text-slate-600 rounded-lg"
              >
                {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
              </button>
            </div>
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="w-full rounded-xl bg-brand-600 px-4 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 focus:outline-none focus:ring-2 focus:ring-brand-600/40 disabled:opacity-60 transition-colors"
          >
            {submitting ? 'Signing in...' : 'Sign In'}
          </button>
        </form>

        <div className="pt-2 border-t border-slate-200 space-y-3 text-center">
          <Link
            to="/register-institute"
            className="w-full inline-flex items-center justify-center gap-2 rounded-xl border border-brand-200 bg-brand-50/70 px-4 min-h-[44px] text-sm font-semibold text-brand-700 hover:bg-brand-100/70 transition-colors"
          >
            <Sparkles className="h-4 w-4 shrink-0" />
            Register Your Institute — 14-Day Free Trial
          </Link>
          <p className="text-xs text-slate-500">
            Authorized personnel only (Super Admin, Admin, Operator, Viewer).
          </p>
        </div>
      </div>
    </div>
  );
}
