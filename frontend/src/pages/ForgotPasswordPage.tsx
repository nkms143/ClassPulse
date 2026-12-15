import React, { useEffect, useState } from 'react';
import { Link, Navigate, useNavigate } from 'react-router-dom';
import {
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  Eye,
  EyeOff,
  KeyRound,
  Lock,
  Mail,
  RefreshCw,
} from 'lucide-react';
import { ApiError } from '../api/client';
import { authApi } from '../api/endpoints';
import { useToast } from '../components/Toast';
import { useAuth } from '../context/AuthContext';
import { EMAIL_REGEX } from '../utils/format';

export function ForgotPasswordPage() {
  const { isAuthenticated, isLoading, user } = useAuth();
  const { showToast } = useToast();
  const navigate = useNavigate();

  const [step, setStep] = useState<1 | 2>(1);
  const [email, setEmail] = useState('');
  const [otp, setOtp] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showNewPassword, setShowNewPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);

  const [cooldownSeconds, setCooldownSeconds] = useState(0);
  const [sendingOtp, setSendingOtp] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  useEffect(() => {
    if (cooldownSeconds <= 0) return;
    const timer = window.setInterval(() => {
      setCooldownSeconds((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [cooldownSeconds]);

  if (!isLoading && isAuthenticated && user) {
    return (
      <Navigate
        to={user.role === 'super_admin' ? '/super-admin' : '/dashboard'}
        replace
      />
    );
  }

  const handleSendOtp = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    const trimmedEmail = email.trim().toLowerCase();

    if (trimmedEmail.length < 5 || trimmedEmail.length > 255 || !EMAIL_REGEX.test(trimmedEmail)) {
      setErrorMsg('Please enter a valid email address.');
      setFieldErrors({ email: 'Enter a valid email address (5–255 characters).' });
      return;
    }

    setSendingOtp(true);
    setErrorMsg(null);
    setFieldErrors({});
    try {
      const res = await authApi.forgotPasswordSendOtp({ email: trimmedEmail });
      setEmail(trimmedEmail);
      setCooldownSeconds(60);
      setStatusMsg(
        res.message || 'If an active account exists for this email, a 6-digit verification code has been sent.',
      );
      setStep(2);
      showToast('Verification code sent. Please check your email.', 'success');
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorMsg(err.message);
        setFieldErrors(err.fieldErrors);
        if (err.status === 429 && cooldownSeconds === 0) {
          setCooldownSeconds(60);
        }
      } else {
        setErrorMsg('Unable to send verification code right now. Please try again.');
      }
    } finally {
      setSendingOtp(false);
    }
  };

  const handleResetPassword = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedEmail = email.trim().toLowerCase();
    const cleanOtp = otp.trim();

    const errors: Record<string, string> = {};
    if (trimmedEmail.length < 5 || trimmedEmail.length > 255 || !EMAIL_REGEX.test(trimmedEmail)) {
      errors.email = 'Enter a valid email address.';
    }
    if (!/^[0-9]{6}$/.test(cleanOtp)) {
      errors.otp = 'Enter the 6-digit numeric OTP sent to your email.';
    }
    if (newPassword.length < 8 || newPassword.length > 128) {
      errors.new_password = 'New password must be 8 to 128 characters.';
    }
    if (confirmPassword !== newPassword) {
      errors.confirm_password = 'Passwords do not match.';
    }

    if (Object.keys(errors).length > 0) {
      setFieldErrors(errors);
      setErrorMsg('Please fix the highlighted fields before continuing.');
      return;
    }

    setResetting(true);
    setErrorMsg(null);
    setFieldErrors({});
    try {
      const res = await authApi.forgotPasswordReset({
        email: trimmedEmail,
        otp: cleanOtp,
        new_password: newPassword,
      });
      showToast(
        res.message || 'Password reset successfully. Please sign in with your new password.',
        'success',
      );
      navigate('/login', { replace: true });
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorMsg(err.message);
        setFieldErrors(err.fieldErrors);
      } else {
        setErrorMsg('Unable to reset password. Please try again.');
      }
    } finally {
      setResetting(false);
    }
  };

  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-50 via-indigo-50/40 to-slate-100 flex items-center justify-center p-4">
      <div className="w-full max-w-md bg-white rounded-2xl shadow-xl border border-slate-200 p-6 sm:p-8 space-y-6">
        <div className="text-center space-y-2">
          <div className="mx-auto h-12 w-12 rounded-2xl bg-brand-600 text-white flex items-center justify-center text-lg font-bold shadow-md">
            CP
          </div>
          <h1 className="text-2xl font-bold text-slate-900">Reset Password</h1>
          <p className="text-sm text-slate-600">
            {step === 1
              ? 'Enter your staff email to receive a 6-digit verification code'
              : `Enter the 6-digit OTP sent to ${email} and choose a new password`}
          </p>
        </div>

        {/* Step Indicator */}
        <div className="flex items-center gap-2 text-xs font-semibold">
          <div
            className={`flex-1 rounded-lg py-2 px-3 text-center border ${
              step === 1
                ? 'bg-brand-50 border-brand-200 text-brand-700'
                : 'bg-emerald-50 border-emerald-200 text-emerald-700'
            }`}
          >
            1. Request OTP
          </div>
          <div
            className={`flex-1 rounded-lg py-2 px-3 text-center border ${
              step === 2
                ? 'bg-brand-50 border-brand-200 text-brand-700'
                : 'bg-slate-50 border-slate-200 text-slate-500'
            }`}
          >
            2. Reset Password
          </div>
        </div>

        {statusMsg && step === 2 && (
          <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800 flex items-start gap-2.5">
            <CheckCircle2 className="h-5 w-5 text-emerald-600 shrink-0 mt-0.5" />
            <span>{statusMsg}</span>
          </div>
        )}

        {errorMsg && (
          <div
            role="alert"
            className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800 flex items-start gap-2.5"
          >
            <AlertCircle className="h-5 w-5 text-rose-600 shrink-0 mt-0.5" />
            <span>{errorMsg}</span>
          </div>
        )}

        {step === 1 ? (
          <form onSubmit={handleSendOtp} className="space-y-4" noValidate>
            <div>
              <label htmlFor="fp-email" className="block text-sm font-medium text-slate-700 mb-1">
                Staff Email
              </label>
              <div className="relative">
                <Mail className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                <input
                  id="fp-email"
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
              {fieldErrors.email && (
                <p className="text-xs text-rose-600 mt-1">{fieldErrors.email}</p>
              )}
            </div>

            <button
              type="submit"
              disabled={sendingOtp || cooldownSeconds > 0}
              className="w-full rounded-xl bg-brand-600 px-4 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 focus:outline-none focus:ring-2 focus:ring-brand-600/40 disabled:opacity-60 transition-colors"
            >
              {sendingOtp
                ? 'Sending OTP...'
                : cooldownSeconds > 0
                  ? `Resend available in ${cooldownSeconds}s`
                  : 'Send 6-Digit OTP'}
            </button>
          </form>
        ) : (
          <form onSubmit={handleResetPassword} className="space-y-4" noValidate>
            <div>
              <div className="flex items-center justify-between mb-1">
                <label htmlFor="fp-otp" className="block text-sm font-medium text-slate-700">
                  6-Digit Verification Code
                </label>
                <button
                  type="button"
                  disabled={sendingOtp || cooldownSeconds > 0}
                  onClick={() => void handleSendOtp()}
                  className="inline-flex items-center gap-1 text-xs font-semibold text-brand-600 hover:text-brand-700 disabled:text-slate-400"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${sendingOtp ? 'animate-spin' : ''}`} />
                  {cooldownSeconds > 0 ? `Resend in ${cooldownSeconds}s` : 'Resend OTP'}
                </button>
              </div>
              <div className="relative">
                <KeyRound className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                <input
                  id="fp-otp"
                  type="text"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  maxLength={6}
                  required
                  value={otp}
                  onChange={(e) => setOtp(e.target.value.replace(/\D/g, '').slice(0, 6))}
                  placeholder="123456"
                  className="w-full rounded-xl border border-slate-300 pl-10 pr-3.5 min-h-[44px] text-sm font-mono tracking-widest focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
                />
              </div>
              {fieldErrors.otp && (
                <p className="text-xs text-rose-600 mt-1">{fieldErrors.otp}</p>
              )}
            </div>

            <div>
              <label htmlFor="fp-new-password" className="block text-sm font-medium text-slate-700 mb-1">
                New Password
              </label>
              <div className="relative">
                <Lock className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                <input
                  id="fp-new-password"
                  type={showNewPassword ? 'text' : 'password'}
                  autoComplete="new-password"
                  required
                  minLength={8}
                  maxLength={128}
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  placeholder="Minimum 8 characters"
                  className="w-full rounded-xl border border-slate-300 pl-10 pr-12 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
                />
                <button
                  type="button"
                  onClick={() => setShowNewPassword((prev) => !prev)}
                  aria-label={showNewPassword ? 'Hide password' : 'Show password'}
                  className="absolute right-1 top-1/2 -translate-y-1/2 min-h-[40px] min-w-[40px] flex items-center justify-center text-slate-400 hover:text-slate-600 rounded-lg"
                >
                  {showNewPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
              {fieldErrors.new_password && (
                <p className="text-xs text-rose-600 mt-1">{fieldErrors.new_password}</p>
              )}
            </div>

            <div>
              <label
                htmlFor="fp-confirm-password"
                className="block text-sm font-medium text-slate-700 mb-1"
              >
                Confirm New Password
              </label>
              <div className="relative">
                <Lock className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                <input
                  id="fp-confirm-password"
                  type={showConfirmPassword ? 'text' : 'password'}
                  autoComplete="new-password"
                  required
                  minLength={8}
                  maxLength={128}
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  placeholder="Re-enter new password"
                  className="w-full rounded-xl border border-slate-300 pl-10 pr-12 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
                />
                <button
                  type="button"
                  onClick={() => setShowConfirmPassword((prev) => !prev)}
                  aria-label={showConfirmPassword ? 'Hide password' : 'Show password'}
                  className="absolute right-1 top-1/2 -translate-y-1/2 min-h-[40px] min-w-[40px] flex items-center justify-center text-slate-400 hover:text-slate-600 rounded-lg"
                >
                  {showConfirmPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
              {fieldErrors.confirm_password && (
                <p className="text-xs text-rose-600 mt-1">{fieldErrors.confirm_password}</p>
              )}
            </div>

            <div className="flex flex-col sm:flex-row gap-2.5">
              <button
                type="button"
                onClick={() => {
                  setStep(1);
                  setErrorMsg(null);
                  setFieldErrors({});
                }}
                className="sm:w-1/3 rounded-xl border border-slate-300 bg-white px-4 min-h-[44px] text-sm font-semibold text-slate-700 hover:bg-slate-50 transition-colors"
              >
                Change Email
              </button>
              <button
                type="submit"
                disabled={resetting}
                className="sm:w-2/3 rounded-xl bg-brand-600 px-4 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 focus:outline-none focus:ring-2 focus:ring-brand-600/40 disabled:opacity-60 transition-colors"
              >
                {resetting ? 'Resetting Password...' : 'Reset Password'}
              </button>
            </div>
          </form>
        )}

        <div className="pt-2 border-t border-slate-200 text-center">
          <Link
            to="/login"
            className="inline-flex items-center justify-center gap-1.5 text-sm font-semibold text-slate-600 hover:text-slate-900 min-h-[44px] px-3"
          >
            <ArrowLeft className="h-4 w-4" />
            Back to Sign In
          </Link>
        </div>
      </div>
    </div>
  );
}
