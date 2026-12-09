import React from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { ShieldAlert } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import type { UserRole } from '../types/api';
import { LoadingSkeleton } from './ViewStates';

export function ProtectedRoute({
  children,
  allowedRoles,
}: {
  children: React.ReactNode;
  allowedRoles?: UserRole[];
}) {
  const { isLoading, isAuthenticated, user } = useAuth();
  const location = useLocation();

  if (isLoading) {
    return (
      <div className="min-h-screen bg-slate-50 p-4 sm:p-8 max-w-6xl mx-auto">
        <LoadingSkeleton rows={6} cards={4} />
      </div>
    );
  }

  if (!isAuthenticated || !user) {
    return <Navigate to="/login" state={{ from: location }} replace />;
  }

  if (allowedRoles && !allowedRoles.includes(user.role)) {
    return (
      <div className="rounded-xl border border-amber-200 bg-amber-50 p-6 text-amber-950 flex flex-col items-center text-center gap-3">
        <div className="h-12 w-12 rounded-full bg-amber-100 flex items-center justify-center text-amber-700">
          <ShieldAlert className="h-6 w-6" />
        </div>
        <h2 className="text-lg font-semibold">Access Restricted</h2>
        <p className="text-sm text-amber-900 max-w-md">
          Your role (<span className="font-semibold capitalize">{user.role}</span>) does not have
          permission to access this section.
        </p>
      </div>
    );
  }

  return <>{children}</>;
}
