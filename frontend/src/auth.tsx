import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { apiGet, apiPost, apiPostNoBody, type User } from "./api";
import { applyTheme, cachedTheme, isThemeName } from "./theme";

interface AuthState {
  user: User | null;
  token: string | null;
  loading: boolean;
  login: (username: string, password: string) => Promise<void>;
  loginWithToken: (token: string, user: User) => void;
  updateSession: (token: string, user: User) => void;
  updateUser: (user: User) => void;
  logout: () => void;
  refreshMe: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  useState(() => {
    applyTheme(cachedTheme());
    return null;
  });
  const [user, setUser] = useState<User | null>(() => {
    try {
      const raw = localStorage.getItem("erp_user");
      return raw ? (JSON.parse(raw) as User) : null;
    } catch {
      return null;
    }
  });
  const [token, setToken] = useState<string | null>(() =>
    localStorage.getItem("erp_token"),
  );
  const [loading, setLoading] = useState<boolean>(!!localStorage.getItem("erp_token"));

  const refreshMe = useCallback(async () => {
    try {
      const me = await apiGet<User>("/auth/me/");
      if (isThemeName(me.theme)) applyTheme(me.theme);
      setUser(me);
      localStorage.setItem("erp_user", JSON.stringify(me));
    } catch {
      // Token invalid/expired: clear session.
      setUser(null);
      setToken(null);
      localStorage.removeItem("erp_token");
      localStorage.removeItem("erp_user");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (token) void refreshMe();
    else setLoading(false);
  }, [token, refreshMe]);

  const login = useCallback(async (username: string, password: string) => {
    const res = await apiPost<{ token: string; user: User }>("/auth/login/", {
      username,
      password,
    });
    if (isThemeName(res.user.theme)) applyTheme(res.user.theme);
    localStorage.setItem("erp_token", res.token);
    localStorage.setItem("erp_user", JSON.stringify(res.user));
    setToken(res.token);
    setUser(res.user);
  }, []);

  const loginWithToken = useCallback((t: string, u: User) => {
    if (isThemeName(u.theme)) applyTheme(u.theme);
    localStorage.setItem("erp_token", t);
    localStorage.setItem("erp_user", JSON.stringify(u));
    setToken(t);
    setUser(u);
  }, []);

  const updateUser = useCallback((u: User) => {
    if (isThemeName(u.theme)) applyTheme(u.theme);
    localStorage.setItem("erp_user", JSON.stringify(u));
    setUser(u);
  }, []);

  const logout = useCallback(() => {
    // إبطال التوكن على السيرفر (best-effort): المسح المحلي يتم دائمًا.
    void apiPostNoBody("/auth/logout/").catch(() => undefined);
    localStorage.removeItem("erp_token");
    localStorage.removeItem("erp_user");
    setToken(null);
    setUser(null);
  }, []);

  const value = useMemo<AuthState>(
    () => ({
      user,
      token,
      loading,
      login,
      loginWithToken,
      updateSession: loginWithToken,
      updateUser,
      logout,
      refreshMe,
    }),
    [user, token, loading, login, loginWithToken, updateUser, logout, refreshMe],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
