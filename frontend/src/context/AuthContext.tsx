import React, { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { authApi } from '../api/endpoints';
import {
  getStoredToken,
  registerTenantLockoutHandler,
  registerUnauthorizedHandler,
  setStoredToken,
  type TenantLockoutInfo,
} from '../api/client';
import type { AuthUser, UserRole } from '../types/api';

interface AuthContextValue {
  user: AuthUser | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  lockout: TenantLockoutInfo | null;
  clearLockout: () => void;
  login: (email: string, password: string) => Promise<AuthUser>;
  setSession: (accessToken: string, authUser: AuthUser) => void;
  logout: () => void;
  hasRole: (...roles: UserRole[]) => boolean;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [lockout, setLockout] = useState<TenantLockoutInfo | null>(null);

  const clearLockout = useCallback(() => {
    setLockout(null);
  }, []);

  const logout = useCallback(() => {
    setStoredToken(null);
    setUser(null);
    setLockout(null);
  }, []);

  useEffect(() => {
    registerUnauthorizedHandler(() => {
      setUser(null);
    });
    registerTenantLockoutHandler((info) => {
      setLockout(info);
    });
  }, []);

  useEffect(() => {
    let active = true;
    const token = getStoredToken();
    if (!token) {
      setIsLoading(false);
      return;
    }

    authApi
      .me()
      .then((me) => {
        if (active) {
          setUser(me);
        }
      })
      .catch(() => {
        if (active) {
          setStoredToken(null);
          setUser(null);
        }
      })
      .finally(() => {
        if (active) {
          setIsLoading(false);
        }
      });

    return () => {
      active = false;
    };
  }, []);

  const login = useCallback(async (email: string, password: string): Promise<AuthUser> => {
    setLockout(null);
    const res = await authApi.login({ email: email.trim(), password });
    setStoredToken(res.access_token);
    setUser(res.user);
    try {
      const me = await authApi.me();
      setUser(me);
      return me;
    } catch {
      return res.user;
    }
  }, []);

  const setSession = useCallback((accessToken: string, authUser: AuthUser) => {
    setLockout(null);
    setStoredToken(accessToken);
    setUser(authUser);
    void authApi
      .me()
      .then((me) => setUser(me))
      .catch(() => {});
  }, []);

  const hasRole = useCallback(
    (...roles: UserRole[]) => {
      if (!user) return false;
      return roles.includes(user.role);
    },
    [user],
  );

  return (
    <AuthContext.Provider
      value={{
        user,
        isLoading,
        isAuthenticated: Boolean(user),
        lockout,
        clearLockout,
        login,
        setSession,
        logout,
        hasRole,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside AuthProvider');
  }
  return ctx;
}
