import React, { useEffect, useState } from 'react';
import { Link, Navigate, useNavigate } from 'react-router-dom';
import {
  AlertCircle,
  ArrowLeft,
  Building2,
  CheckCircle2,
  Eye,
  EyeOff,
  KeyRound,
  Lock,
  Mail,
  MapPin,
  Phone,
  RefreshCw,
  ShieldCheck,
  User,
  Wallet,
} from 'lucide-react';
import { ApiError } from '../api/client';
import { authApi } from '../api/endpoints';
import { useToast } from '../components/Toast';
import { useAuth } from '../context/AuthContext';
import { EMAIL_REGEX, PHONE_CONTACT_REGEX, UPI_ID_REGEX } from '../utils/format';

export function RegisterInstitutePage() {
  const { isAuthenticated, isLoading, user, setSession } = useAuth();
  const { showToast } = useToast();
  const navigate = useNavigate();

  const [step, setStep] = useState<1 | 2>(1);
  const [email, setEmail] = useState('');
  const [otp, setOtp] = useState('');
  const [instituteName, setInstituteName] = useState('');
  const [address, setAddress] = useState('');
  const [phone, setPhone] = useState('');
  const [upiId, setUpiId] = useState('');
  const [fullName, setFullName] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);

  const [cooldownSeconds, setCooldownSeconds] = useState(0);
  const [sendingOtp, setSendingOtp] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [errorCode, setErrorCode] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [otpStatusMsg, setOtpStatusMsg] = useState<string | null>(null);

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
      setErrorMsg('Please enter a valid admin email address.');
      setErrorCode(null);
      return;
    }

    setSendingOtp(true);
    setErrorMsg(null);
    setErrorCode(null);
    setFieldErrors({});
    try {
      const res = await authApi.registerInstituteSendOtp({ email: trimmedEmail });
      setEmail(res.email || trimmedEmail);
      setCooldownSeconds(res.cooldown_seconds || 60);
      setOtpStatusMsg(res.message || `6-digit OTP sent to ${res.email || trimmedEmail}.`);
      setStep(2);
      showToast('OTP sent to your email.', 'success');
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorMsg(err.message);
        setErrorCode(err.errorCode ?? null);
        setFieldErrors(err.fieldErrors);
        if (err.status === 429 && cooldownSeconds === 0) {
          setCooldownSeconds(60);
        }
      } else {
        setErrorMsg('Unable to send OTP right now. Please try again.');
      }
    } finally {
      setSendingOtp(false);
    }
  };

  const handleVerifySubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedEmail = email.trim().toLowerCase();
    const cleanOtp = otp.trim();
    const cleanInstName = instituteName.trim();
    const cleanAddress = address.trim();
    const cleanPhone = phone.trim();
    const cleanUpi = upiId.trim();
    const cleanFullName = fullName.trim();

    const errors: Record<string, string> = {};
    if (!/^[0-9]{6}$/.test(cleanOtp)) {
      errors.otp = 'Enter the 6-digit numeric OTP sent to your email.';
    }
    if (cleanInstName.length < 2 || cleanInstName.length > 150) {
      errors.institute_name = 'Institute name must be 2 to 150 characters.';
    }
    if (cleanAddress.length < 2 || cleanAddress.length > 500) {
      errors.address = 'Address must be 2 to 500 characters.';
    }
    if (!PHONE_CONTACT_REGEX.test(cleanPhone)) {
      errors.phone = 'Phone must be 7 to 20 characters (digits, +, -, spaces, parentheses).';
    }
    if (cleanUpi.length < 3 || cleanUpi.length > 120 || !UPI_ID_REGEX.test(cleanUpi)) {
      errors.upi_id = 'Enter a valid UPI ID (e.g. institute@oksbi).';
    }
    if (cleanFullName.length < 2 || cleanFullName.length > 120) {
      errors.full_name = 'Admin full name must be 2 to 120 characters.';
    }
    if (password.length < 8 || password.length > 128) {
      errors.password = 'Password must be 8 to 128 characters.';
    }

    if (Object.keys(errors).length > 0) {
      setFieldErrors(errors);
      setErrorMsg('Please fix the highlighted fields before continuing.');
      setErrorCode(null);
      return;
    }

    setVerifying(true);
    setErrorMsg(null);
    setErrorCode(null);
    setFieldErrors({});
    try {
      const res = await authApi.registerInstituteVerify({
        email: trimmedEmail,
        otp: cleanOtp,
        institute_name: cleanInstName,
        address: cleanAddress,
        phone: cleanPhone,
        upi_id: cleanUpi,
        full_name: cleanFullName,
        password,
      });

      setSession(res.access_token, {
        ...res.user,
        institute_name: res.institute.institute_name,
        plan_status: res.institute.plan_status,
        trial_ends_at: res.institute.trial_ends_at,
      });
      showToast('Welcome to ClassPulse! Your 14-day free trial is active.', 'success');
      navigate('/dashboard', { replace: true });
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorMsg(err.message);
        setErrorCode(err.errorCode ?? null);
        setFieldErrors(err.fieldErrors);
      } else {
        setErrorMsg('Registration verification failed. Please try again.');
      }
    } finally {
      setVerifying(false);
    }
  };

  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-50 via-indigo-50/40 to-slate-100 flex items-center justify-center p-3 sm:p-6">
      <div className="w-full max-w-2xl bg-white rounded-2xl shadow-xl border border-slate-200 p-5 sm:p-8 space-y-6">
        <div className="flex items-center justify-between gap-2">
          <Link
            to="/login"
            className="inline-flex items-center gap-1.5 text-sm font-medium text-slate-600 hover:text-slate-900 min-h-[44px] px-2 -ml-2 rounded-lg"
          >
            <ArrowLeft className="h-4 w-4" />
            Back to Sign In
          </Link>
          <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-50 border border-amber-200 px-3 py-1 text-xs font-semibold text-amber-800">
            <ShieldCheck className="h-3.5 w-3.5" />
            14-Day Free Trial
          </span>
        </div>

        <div className="space-y-1.5">
          <div className="flex items-center gap-2.5">
            <div className="h-10 w-10 rounded-xl bg-brand-600 text-white flex items-center justify-center text-sm font-bold shadow-sm shrink-0">
              CP
            </div>
            <div>
              <h1 className="text-xl sm:text-2xl font-bold text-slate-900">
                Register Your Institute
              </h1>
              <p className="text-xs sm:text-sm text-slate-600">
                Start managing batches, attendance, and fee receipts in under 2 minutes.
              </p>
            </div>
          </div>
        </div>

        {/* Step Indicator */}
        <div className="grid grid-cols-2 gap-2 rounded-xl bg-slate-100 p-1">
          <div
            className={`rounded-lg px-3 py-2 text-xs sm:text-sm font-semibold text-center transition-colors ${
              step === 1 ? 'bg-white text-brand-700 shadow-sm' : 'text-slate-600'
            }`}
          >
            1. Verify Admin Email
          </div>
          <div
            className={`rounded-lg px-3 py-2 text-xs sm:text-sm font-semibold text-center transition-colors ${
              step === 2 ? 'bg-white text-brand-700 shadow-sm' : 'text-slate-600'
            }`}
          >
            2. Institute &amp; Account Setup
          </div>
        </div>

        {errorMsg && (
          <div
            role="alert"
            className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800 flex items-start gap-2.5"
          >
            <AlertCircle className="h-5 w-5 text-rose-600 shrink-0 mt-0.5" />
            <div className="space-y-0.5 min-w-0">
              <p className="break-words">{errorMsg}</p>
              {errorCode && (
                <p className="text-xs font-mono text-rose-700/80">Code: {errorCode}</p>
              )}
            </div>
          </div>
        )}

        {step === 1 ? (
          <form onSubmit={handleSendOtp} className="space-y-4" noValidate>
            <div>
              <label
                htmlFor="reg-email"
                className="block text-sm font-medium text-slate-700 mb-1"
              >
                Admin Email Address <span className="text-rose-600">*</span>
              </label>
              <div className="relative">
                <Mail className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                <input
                  id="reg-email"
                  type="email"
                  autoComplete="email"
                  required
                  maxLength={255}
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="principal@yourinstitute.com"
                  className="w-full rounded-xl border border-slate-300 pl-10 pr-3.5 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
                />
              </div>
              <p className="mt-1.5 text-xs text-slate-500">
                We will send a 6-digit verification code (valid for 10 minutes) to this email.
              </p>
            </div>

            <button
              type="submit"
              disabled={sendingOtp || cooldownSeconds > 0}
              className="w-full rounded-xl bg-brand-600 px-4 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 focus:outline-none focus:ring-2 focus:ring-brand-600/40 disabled:opacity-60 transition-colors"
            >
              {sendingOtp
                ? 'Sending Verification Code...'
                : cooldownSeconds > 0
                  ? `Wait ${cooldownSeconds}s to Resend`
                  : 'Send 6-Digit OTP'}
            </button>
          </form>
        ) : (
          <form onSubmit={handleVerifySubmit} className="space-y-5" noValidate>
            {otpStatusMsg && (
              <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                <div className="flex items-start gap-2 min-w-0">
                  <CheckCircle2 className="h-5 w-5 text-emerald-600 shrink-0 mt-0.5" />
                  <div className="min-w-0">
                    <p className="font-medium break-words">{otpStatusMsg}</p>
                    <p className="text-xs text-emerald-800 truncate">Email: {email}</p>
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <button
                    type="button"
                    onClick={() => {
                      setStep(1);
                      setErrorMsg(null);
                      setErrorCode(null);
                    }}
                    className="inline-flex items-center justify-center rounded-lg border border-emerald-300 bg-white px-3 min-h-[44px] text-xs font-medium text-emerald-800 hover:bg-emerald-100"
                  >
                    Change Email
                  </button>
                  <button
                    type="button"
                    disabled={sendingOtp || cooldownSeconds > 0}
                    onClick={() => void handleSendOtp()}
                    className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-emerald-300 bg-white px-3 min-h-[44px] text-xs font-semibold text-emerald-800 hover:bg-emerald-100 disabled:opacity-60"
                  >
                    <RefreshCw className={`h-3.5 w-3.5 ${sendingOtp ? 'animate-spin' : ''}`} />
                    {cooldownSeconds > 0 ? `Resend (${cooldownSeconds}s)` : 'Resend OTP'}
                  </button>
                </div>
              </div>
            )}

            {/* OTP Input */}
            <div>
              <label htmlFor="reg-otp" className="block text-sm font-medium text-slate-700 mb-1">
                6-Digit Email OTP <span className="text-rose-600">*</span>
              </label>
              <div className="relative">
                <KeyRound className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                <input
                  id="reg-otp"
                  type="text"
                  inputMode="numeric"
                  maxLength={6}
                  required
                  value={otp}
                  onChange={(e) => setOtp(e.target.value.replace(/\D/g, '').slice(0, 6))}
                  placeholder="Enter 6-digit code"
                  className="w-full rounded-xl border border-slate-300 pl-10 pr-3.5 min-h-[44px] text-sm font-mono tracking-widest focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
                />
              </div>
              {fieldErrors.otp && (
                <p className="mt-1 text-xs text-rose-600">{fieldErrors.otp}</p>
              )}
            </div>

            {/* Institute Details */}
            <div className="space-y-4 pt-2 border-t border-slate-200">
              <h2 className="text-sm font-semibold text-slate-900">Institute Details</h2>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div className="sm:col-span-2">
                  <label
                    htmlFor="reg-inst-name"
                    className="block text-sm font-medium text-slate-700 mb-1"
                  >
                    Institute Name <span className="text-rose-600">*</span>
                  </label>
                  <div className="relative">
                    <Building2 className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                    <input
                      id="reg-inst-name"
                      type="text"
                      required
                      maxLength={150}
                      value={instituteName}
                      onChange={(e) => setInstituteName(e.target.value)}
                      placeholder="e.g., Bright Future Coaching Academy"
                      className="w-full rounded-xl border border-slate-300 pl-10 pr-3.5 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
                    />
                  </div>
                  {fieldErrors.institute_name && (
                    <p className="mt-1 text-xs text-rose-600">{fieldErrors.institute_name}</p>
                  )}
                </div>

                <div>
                  <label
                    htmlFor="reg-phone"
                    className="block text-sm font-medium text-slate-700 mb-1"
                  >
                    Institute Phone <span className="text-rose-600">*</span>
                  </label>
                  <div className="relative">
                    <Phone className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                    <input
                      id="reg-phone"
                      type="tel"
                      required
                      maxLength={20}
                      value={phone}
                      onChange={(e) => setPhone(e.target.value)}
                      placeholder="9876543210"
                      className="w-full rounded-xl border border-slate-300 pl-10 pr-3.5 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
                    />
                  </div>
                  {fieldErrors.phone && (
                    <p className="mt-1 text-xs text-rose-600">{fieldErrors.phone}</p>
                  )}
                </div>

                <div>
                  <label
                    htmlFor="reg-upi"
                    className="block text-sm font-medium text-slate-700 mb-1"
                  >
                    Institute UPI ID <span className="text-rose-600">*</span>
                  </label>
                  <div className="relative">
                    <Wallet className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                    <input
                      id="reg-upi"
                      type="text"
                      required
                      maxLength={120}
                      value={upiId}
                      onChange={(e) => setUpiId(e.target.value)}
                      placeholder="institute@oksbi"
                      className="w-full rounded-xl border border-slate-300 pl-10 pr-3.5 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
                    />
                  </div>
                  {fieldErrors.upi_id && (
                    <p className="mt-1 text-xs text-rose-600">{fieldErrors.upi_id}</p>
                  )}
                </div>

                <div className="sm:col-span-2">
                  <label
                    htmlFor="reg-address"
                    className="block text-sm font-medium text-slate-700 mb-1"
                  >
                    Institute Address <span className="text-rose-600">*</span>
                  </label>
                  <div className="relative">
                    <MapPin className="h-4 w-4 text-slate-400 absolute left-3.5 top-3.5 pointer-events-none" />
                    <textarea
                      id="reg-address"
                      rows={2}
                      required
                      maxLength={500}
                      value={address}
                      onChange={(e) => setAddress(e.target.value)}
                      placeholder="2nd Floor, MG Road, Bengaluru - 560001"
                      className="w-full rounded-xl border border-slate-300 pl-10 pr-3.5 py-2.5 text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
                    />
                  </div>
                  {fieldErrors.address && (
                    <p className="mt-1 text-xs text-rose-600">{fieldErrors.address}</p>
                  )}
                </div>
              </div>
            </div>

            {/* Admin Account Details */}
            <div className="space-y-4 pt-2 border-t border-slate-200">
              <h2 className="text-sm font-semibold text-slate-900">Admin Account Details</h2>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label
                    htmlFor="reg-fullname"
                    className="block text-sm font-medium text-slate-700 mb-1"
                  >
                    Admin Full Name <span className="text-rose-600">*</span>
                  </label>
                  <div className="relative">
                    <User className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                    <input
                      id="reg-fullname"
                      type="text"
                      required
                      maxLength={120}
                      value={fullName}
                      onChange={(e) => setFullName(e.target.value)}
                      placeholder="e.g., Ramesh Sharma"
                      className="w-full rounded-xl border border-slate-300 pl-10 pr-3.5 min-h-[44px] text-sm focus:border-brand-600 focus:outline-none focus:ring-2 focus:ring-brand-600/20"
                    />
                  </div>
                  {fieldErrors.full_name && (
                    <p className="mt-1 text-xs text-rose-600">{fieldErrors.full_name}</p>
                  )}
                </div>

                <div>
                  <label
                    htmlFor="reg-password"
                    className="block text-sm font-medium text-slate-700 mb-1"
                  >
                    Password (min 8 chars) <span className="text-rose-600">*</span>
                  </label>
                  <div className="relative">
                    <Lock className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                    <input
                      id="reg-password"
                      type={showPassword ? 'text' : 'password'}
                      autoComplete="new-password"
                      required
                      minLength={8}
                      maxLength={128}
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      placeholder="Min 8 characters"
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
                  {fieldErrors.password && (
                    <p className="mt-1 text-xs text-rose-600">{fieldErrors.password}</p>
                  )}
                </div>
              </div>
            </div>

            <button
              type="submit"
              disabled={verifying}
              className="w-full rounded-xl bg-brand-600 px-4 min-h-[44px] text-sm font-semibold text-white hover:bg-brand-700 focus:outline-none focus:ring-2 focus:ring-brand-600/40 disabled:opacity-60 transition-colors"
            >
              {verifying ? 'Creating Your Institute...' : 'Verify OTP & Start 14-Day Free Trial'}
            </button>
          </form>
        )}
      </div>
    </div>
  );
}
