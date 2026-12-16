import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { api, getTokens, onSessionEnded, setTokens, type Tokens } from "./api";
import type { User } from "./types";

interface AuthState {
  user: User | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (email: string, name: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(Boolean(getTokens()));

  const loadProfile = useCallback(async () => {
    const tokens = getTokens();
    if (!tokens) {
      setUser(null);
      return;
    }
    try {
      setUser(await api.get<User>(`/users/${tokens.user_id}`));
    } catch {
      setTokens(null);
      setUser(null);
    }
  }, []);

  useEffect(() => {
    onSessionEnded(() => setUser(null));
    loadProfile().finally(() => setLoading(false));
  }, [loadProfile]);

  const login = useCallback(async (email: string, password: string) => {
    setTokens(await api.post<Tokens>("/auth/login", { email, password }, { auth: false }));
    await loadProfile();
  }, [loadProfile]);

  const register = useCallback(async (email: string, name: string, password: string) => {
    await api.post("/auth/register", { email, name, password }, { auth: false });
    await login(email, password);
  }, [login]);

  const logout = useCallback(async () => {
    const tokens = getTokens();
    if (tokens) {
      try {
        await api.post("/auth/logout", { refresh_token: tokens.refresh_token }, { auth: false });
      } catch {
        // already invalid: nothing to undo
      }
    }
    setTokens(null);
    setUser(null);
  }, []);

  const value = useMemo(() => ({ user, loading, login, register, logout }), [user, loading, login, register, logout]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used inside AuthProvider");
  return context;
}

export function RequireAuth({ children, admin = false }: { children: ReactNode; admin?: boolean }) {
  const { user, loading } = useAuth();
  const location = useLocation();
  if (loading) return <p className="muted center">Loading…</p>;
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  if (admin && user.role !== "admin") return <Navigate to="/" replace />;
  return <>{children}</>;
}
