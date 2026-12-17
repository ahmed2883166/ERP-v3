import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import {
  apiExchangeSession,
  apiGet,
  apiPost,
  apiPostNoBody,
  ensureCsrfCookie,
  getActiveBranch,
  getToken,
  setActiveBranch,
  type AuthResponse,
  type User,
} from "./api";
import { applyTheme, cachedTheme, isThemeName } from "./theme";

const USER_KEY = "erp_user";
const TOKEN_KEY = "erp_token";
// علامة غير سرية تعني «هذا المتصفح دخل بجلسة كوكي». لا تحمل أي بيان
// اعتماد (الجلسة نفسها في كوكي HttpOnly لا يقرأه JavaScript)، لكنها تمنع
// طلب /auth/me/ عند كل زيارة من زائر لم يسجّل الدخول.
const SESSION_HINT = "erp_session";

/**
 * نتيجة الخطوة الأولى من الدخول:
 * - ok: دخل مباشرة (بلا مصادقة ثانية).
 * - mfa: كلمة المرور صحيحة، والخطوة التالية كود الجهاز.
 * - enroll: مشرف عام بلا جهاز — لا جلسة قبل تسجيل الجهاز.
 */
export type LoginOutcome =
  | { kind: "ok" }
  | { kind: "mfa"; challengeToken: string }
  | { kind: "enroll"; enrollmentToken: string; user: User };

/** رد الدخول: قد يطلب خطوة ثانية، أو يحمل جلسة (بلا رمز) أو رمزًا. */
interface LoginResponse extends AuthResponse {
  mfa_required?: boolean;
  challenge_token?: string;
  mfa_enrollment_required?: boolean;
  enrollment_token?: string;
}

interface AuthState {
  user: User | null;
  /** هل هناك اعتماد قائم (جلسة كوكي أو رمز في وضع التراجع)؟ */
  authed: boolean;
  loading: boolean;
  login: (username: string, password: string) => Promise<LoginOutcome>;
  completeMfa: (
    challengeToken: string,
    code: string,
    mode?: "totp" | "recovery",
  ) => Promise<void>;
  /**
   * يعتمد ردًا يحمل رمزًا (مسار قديم) أو جلسة كوكي (حين لا يرد الخادم رمزًا).
   * غياب الرمز = الوضع الآمن: الجلسة في كوكي HttpOnly.
   */
  loginWithToken: (token: string | undefined, user: User) => void;
  updateSession: (token: string | undefined, user: User) => void;
  /** يعتمد رد دخول/تحقق ثانٍ/تغيير كلمة مرور/إعداد شركة كما هو. */
  applyAuth: (res: AuthResponse) => void;
  updateUser: (user: User) => void;
  logout: () => void;
  refreshMe: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

function sessionHint(): boolean {
  return localStorage.getItem(SESSION_HINT) === "1";
}

function cachedUser(): User | null {
  try {
    const raw = localStorage.getItem(USER_KEY);
    return raw ? (JSON.parse(raw) as User) : null;
  } catch {
    return null;
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  useState(() => {
    applyTheme(cachedTheme());
    return null;
  });
  const [user, setUser] = useState<User | null>(cachedUser);
  // بلا رمز ولا علامة جلسة: زائر غير مسجّل — لا نطلب /auth/me/ أصلًا.
  const [authed, setAuthed] = useState<boolean>(
    () => !!getToken() || sessionHint(),
  );
  const [loading, setLoading] = useState<boolean>(
    () => !!getToken() || sessionHint(),
  );

  const storeUser = useCallback((u: User) => {
    if (isThemeName(u.theme)) applyTheme(u.theme);
    localStorage.setItem(USER_KEY, JSON.stringify(u));
    setUser(u);
  }, []);

  const clearLocal = useCallback(() => {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
    localStorage.removeItem(SESSION_HINT);
    // الفرع النشط كان يبقى بعد الخروج فيرثه المستخدم التالي على نفس المتصفح
    // (ولو كان «كل الفروع» بلا صلاحية core:branch_all يبقى مرسَلًا في X-Branch).
    localStorage.removeItem("erp_branch");
    setUser(null);
    setAuthed(false);
  }, []);

  const applyAuth = useCallback(
    (res: AuthResponse) => {
      if (res.auth_mode === "session") {
        // الجلسة في كوكي HttpOnly: لا رمز يُخزَّن في المتصفح إطلاقًا.
        localStorage.removeItem(TOKEN_KEY);
      } else if (res.token) {
        localStorage.setItem(TOKEN_KEY, res.token);
      }
      localStorage.setItem(SESSION_HINT, "1");
      storeUser(res.user);
      // الفرع النشط يُحسم مع بدء الجلسة: بدونه يبدأ PermissionsProvider
      // بنداء /permissions/me/ على «بلا فرع»، ثم يعيده App بعد حسم الفرع
      // من قائمة الفروع — طلبان لكل دخول (بند ٧/٨).
      if (!getActiveBranch() && res.user?.branch != null) {
        setActiveBranch(String(res.user.branch));
      }
      setAuthed(true);
      setLoading(false);
    },
    [storeUser],
  );

  const refreshMe = useCallback(async () => {
    try {
      const me = await apiGet<User>("/auth/me/");
      localStorage.setItem(SESSION_HINT, "1");
      storeUser(me);
      setAuthed(true);
    } catch {
      // الجلسة/الرمز غير صالح: نُنهي الجلسة محليًا ونعيد المستخدم للدخول.
      clearLocal();
    } finally {
      setLoading(false);
    }
  }, [storeUser, clearLocal]);

  useEffect(() => {
    let alive = true;
    const boot = async () => {
      // ترحيل صامت: من ما زال يحمل رمزًا في localStorage يُبدَّل له بجلسة
      // كوكي، ولا يُمحى الرمز إلا بعد إثبات أن الكوكي يعمل فعلًا — فإن
      // مُنعت الكوكيز بقي داخل النظام بالرمز كما كان.
      if (getToken()) {
        try {
          const res = await apiExchangeSession();
          if (res.auth_mode === "session") {
            const me = await apiGet<User>("/auth/me/", { auth: false });
            if (!alive) return;
            localStorage.removeItem(TOKEN_KEY);
            localStorage.setItem(SESSION_HINT, "1");
            storeUser(me);
            setAuthed(true);
            setLoading(false);
            return;
          }
        } catch {
          // رمز منتهٍ أو المفتاح مغلق: نكمل بالمسار العادي أدناه.
        }
      }
      if (!alive) return;
      if (!getToken() && !sessionHint()) {
        setLoading(false);
        return;
      }
      await refreshMe();
    };
    void boot();
    return () => {
      alive = false;
    };
    // مرة واحدة عند التحميل: refreshMe/storeUser مستقرتان.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const loginWithToken = useCallback(
    (t: string | undefined, u: User) => {
      applyAuth({ user: u, token: t, auth_mode: t ? "token" : "session" });
    },
    [applyAuth],
  );

  const login = useCallback(
    async (username: string, password: string): Promise<LoginOutcome> => {
      // كوكي CSRF أولًا: الدخول نفسه طلب غير آمن ولا يُقبل بلا شهادته.
      await ensureCsrfCookie();
      const res = await apiPost<LoginResponse>("/auth/login/", {
        username,
        password,
      });
      // الخادم لا يصدر اعتمادًا قبل إتمام المصادقة الثانية (أو تسجيل جهاز
      // المشرف العام الملزَم) — لا نخزّن جلسة ناقصة.
      if (res.mfa_required && res.challenge_token) {
        return { kind: "mfa", challengeToken: res.challenge_token };
      }
      if (res.mfa_enrollment_required && res.enrollment_token) {
        return {
          kind: "enroll",
          enrollmentToken: res.enrollment_token,
          user: res.user,
        };
      }
      if (!res.user) throw new Error("لم يرجع الخادم بيانات الجلسة.");
      applyAuth(res);
      return { kind: "ok" };
    },
    [applyAuth],
  );

  const completeMfa = useCallback(
    async (
      challengeToken: string,
      code: string,
      mode: "totp" | "recovery" = "totp",
    ) => {
      const path =
        mode === "recovery" ? "/auth/mfa/recovery/" : "/auth/mfa/verify/";
      const res = await apiPost<AuthResponse>(path, {
        challenge_token: challengeToken,
        code,
      });
      applyAuth(res);
    },
    [applyAuth],
  );

  const updateUser = useCallback(
    (u: User) => {
      storeUser(u);
    },
    [storeUser],
  );

  const logout = useCallback(() => {
    // إنهاء الجلسة على السيرفر (best-effort): المسح المحلي يتم دائمًا.
    void apiPostNoBody("/auth/logout/").catch(() => undefined);
    clearLocal();
  }, [clearLocal]);

  const value = useMemo<AuthState>(
    () => ({
      user,
      authed,
      loading,
      login,
      completeMfa,
      loginWithToken,
      updateSession: loginWithToken,
      applyAuth,
      updateUser,
      logout,
      refreshMe,
    }),
    [
      user,
      authed,
      loading,
      login,
      completeMfa,
      loginWithToken,
      applyAuth,
      updateUser,
      logout,
      refreshMe,
    ],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
