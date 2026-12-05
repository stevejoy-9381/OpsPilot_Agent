import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from 'react';
import {
  getMe,
  login as apiLogin,
  logout as apiLogout,
  setSessionExpiredHandler,
} from '../api/client';
import type { MeResponse } from '../api/types';

interface AuthContextValue {
  user: MeResponse | null;
  loading: boolean;
  canDecide: boolean;
  sessionExpired: boolean;
  signIn: (email: string, password: string) => Promise<void>;
  signOut: () => Promise<void>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export const AuthProvider: React.FC<{
  children: React.ReactNode;
  onSessionExpired?: () => void;
}> = ({ children, onSessionExpired }) => {
  const [user, setUser] = useState<MeResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [sessionExpired, setSessionExpired] = useState<boolean>(false);

  const refreshUser = useCallback(async () => {
    try {
      const me = await getMe();
      setUser(me);
      setSessionExpired(false);
    } catch {
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshUser();
  }, [refreshUser]);

  useEffect(() => {
    setSessionExpiredHandler(() => {
      setUser(null);
      setSessionExpired(true);
      onSessionExpired?.();
    });
    return () => setSessionExpiredHandler(null);
  }, [onSessionExpired]);

  const signIn = useCallback(async (email: string, password: string) => {
    const res = await apiLogin({ email, password });
    setSessionExpired(false);
    setUser({
      user_id: res.user_id,
      tenant_id: res.tenant_id,
      role: res.role,
      is_service: false,
    });
  }, []);

  const signOut = useCallback(async () => {
    try {
      await apiLogout();
    } finally {
      setUser(null);
    }
  }, []);

  const canDecide = useMemo(
    () => user !== null && (user.role === 'reviewer' || user.role === 'admin'),
    [user]
  );

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      loading,
      canDecide,
      sessionExpired,
      signIn,
      signOut,
      refreshUser,
    }),
    [user, loading, canDecide, sessionExpired, signIn, signOut, refreshUser]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
};

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside AuthProvider');
  }
  return ctx;
}

export function useRole(): string | null {
  const { user } = useAuth();
  return user?.role ?? null;
}

/**
 * Display-only role guard. Never treat this as authorization;
 * the backend API (require_role, ApprovalService, RLS) is the sole authority.
 */
export const RequireRole: React.FC<{
  roles: string[];
  fallback?: React.ReactNode;
  children: React.ReactNode;
}> = ({ roles, fallback = null, children }) => {
  const role = useRole();
  if (!role || !roles.includes(role)) {
    return <>{fallback}</>;
  }
  return <>{children}</>;
};
