import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  apiGet,
  apiPatch,
  apiPost,
  companyIdOf,
  type AuthResponse,
  type Branch,
  type Company,
  type MenuItem,
  type User,
} from "../api";
import { applyTheme, THEMES, type ThemeName } from "../theme";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { groupMenus, isMenuVisible, MODULE_LABELS } from "../nav";
import { Card, ErrorBox, Loading, PageHeader } from "../components/ui";
import MfaEnrollment from "../components/MfaEnrollment";

import { fmtDateTimeDMY } from "../dates";

/** الترجمة العربية لأفعال الصلاحيات كما تأتي من الخادم "module:action". */
const ACTION_LABELS: Record<string, string> = {
  view: "عرض",
  create: "إنشاء",
  edit: "تعديل",
  delete: "حذف",
  post: "ترحيل",
  reverse: "عكس",
  approve: "اعتماد",
  manage: "إدارة",
};

interface MfaStatus {
  enrolled: boolean;
  required: boolean;
  device: string;
  last_used_at: string | null;
  recovery_codes_left: number;
}

/**
 * لوحة المستخدم — "لوحتي": بيانات الحساب والدور والشركة والفروع،
 * واختصارات سريعة حسب الدور (نفس قوائم القائمة الجانبية بعد تصفية
 * الصلاحيات)، وملخص الصلاحيات مجمّعة حسب الموديول.
 */
export default function UserPanelPage() {
  const { user, applyAuth, updateUser, refreshMe } = useAuth();
  const { roles, permissions, hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const [companyName, setCompanyName] = useState("");
  const [branches, setBranches] = useState<Branch[]>([]);
  const [menus, setMenus] = useState<MenuItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [passwordMsg, setPasswordMsg] = useState<string | null>(null);
  const [passwordError, setPasswordError] = useState<string | null>(null);
  const [passwordBusy, setPasswordBusy] = useState(false);
  const [themeMsg, setThemeMsg] = useState<string | null>(null);
  const [themeError, setThemeError] = useState<string | null>(null);
  const [newEmail, setNewEmail] = useState("");
  const [emailPassword, setEmailPassword] = useState("");
  const [emailMsg, setEmailMsg] = useState<string | null>(null);
  const [emailError, setEmailError] = useState<string | null>(null);
  const [emailBusy, setEmailBusy] = useState(false);
  const [pendingEmail, setPendingEmail] = useState<string>(user?.pending_email ?? "");
  const [mfa, setMfa] = useState<MfaStatus | null>(null);
  const [mfaError, setMfaError] = useState<string | null>(null);
  const [mfaMsg, setMfaMsg] = useState<string | null>(null);
  const [mfaCodes, setMfaCodes] = useState<string[] | null>(null);
  const [mfaPassword, setMfaPassword] = useState("");
  const [mfaCode, setMfaCode] = useState("");
  const [mfaBusy, setMfaBusy] = useState(false);

  const loadMfa = useCallback(async () => {
    try {
      const status = await apiGet<MfaStatus>("/auth/mfa/status/");
      setMfa(status);
      setMfaError(null);
    } catch (e) {
      setMfaError(e instanceof Error ? e.message : "تعذّر تحميل حالة المصادقة الثنائية");
    }
  }, []);

  useEffect(() => {
    void loadMfa();
  }, [loadMfa]);

  const mfaAction = async (path: string) => {
    setMfaError(null);
    setMfaMsg(null);
    setMfaCodes(null);
    setMfaBusy(true);
    try {
      const res = await apiPost<{ detail?: string; recovery_codes?: string[] }>(path, {
        password: mfaPassword,
        code: mfaCode.trim(),
      });
      setMfaMsg(res.detail ?? "تم.");
      if (res.recovery_codes) setMfaCodes(res.recovery_codes);
      setMfaPassword("");
      setMfaCode("");
      await loadMfa();
      // تحديث بطاقة المستخدم (mfa_enrolled) حتى تعكس الشاشات الحالة الجديدة.
      await refreshMe();
    } catch (e) {
      setMfaError(e instanceof Error ? e.message : "تعذّر تنفيذ الطلب");
    } finally {
      setMfaBusy(false);
    }
  };

  const changePassword = async () => {
    setPasswordMsg(null);
    setPasswordError(null);
    if (newPassword.length < 6) {
      setPasswordError("كلمة المرور الجديدة 6 أحرف فأكثر.");
      return;
    }
    if (newPassword !== confirmPassword) {
      setPasswordError("تأكيد كلمة المرور غير مطابق.");
      return;
    }
    setPasswordBusy(true);
    try {
      const res = await apiPost<AuthResponse>("/auth/change-password/", {
        current_password: currentPassword,
        new_password: newPassword,
        confirm_password: confirmPassword,
      });
      applyAuth(res);
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setPasswordMsg("تم تغيير كلمة المرور، وجلستك الحالية مستمرة.");
    } catch (e) {
      setPasswordError(e instanceof Error ? e.message : "تعذّر تغيير كلمة المرور");
    } finally {
      setPasswordBusy(false);
    }
  };

  const changeEmail = async () => {
    setEmailMsg(null);
    setEmailError(null);
    setEmailBusy(true);
    try {
      const res = await apiPost<{ detail: string; pending_email: string }>("/auth/change-email/", {
        email: newEmail.trim(),
        current_password: emailPassword,
      });
      setPendingEmail(res.pending_email);
      setNewEmail("");
      setEmailPassword("");
      setEmailMsg(res.detail);
    } catch (e) {
      setEmailError(e instanceof Error ? e.message : "تعذّر طلب تغيير البريد");
    } finally {
      setEmailBusy(false);
    }
  };

  const pickTheme = async (theme: ThemeName) => {
    setThemeMsg(null);
    setThemeError(null);
    const previous = user?.theme ?? "light";
    applyTheme(theme);
    try {
      const updated = await apiPatch<User>("/auth/theme/", { theme });
      updateUser(updated);
      setThemeMsg("تم حفظ الثيم، وسيظهر على أي جهاز تسجّل دخولك منه.");
    } catch (e) {
      applyTheme(previous);
      setThemeError(e instanceof Error ? e.message : "تعذّر حفظ الثيم");
    }
  };

  useEffect(() => {
    if (!companyId) return;
    let alive = true;
    (async () => {
      setLoading(true);
      try {
        const [companies, branchList, menuList] = await Promise.all([
          apiGet<Company[]>(`/core/companies/`),
          apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
          apiGet<MenuItem[]>(`/modules/my-menus/?company=${companyId}`),
        ]);
        if (!alive) return;
        const hit = companies.find((c) => c.id === companyId);
        setCompanyName(
          hit?.name ??
            (typeof user?.company === "object" ? (user.company?.name ?? "") : ""),
        );
        setBranches(branchList);
        setMenus(menuList);
        setError(null);
      } catch (e) {
        if (alive)
          setError(e instanceof Error ? e.message : "تعذّر تحميل بيانات المستخدم");
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, [companyId, user]);

  const visibleMenus = useMemo(
    () => menus.filter((m) => isMenuVisible(m, hasPerm)),
    [menus, hasPerm],
  );
  const groups = useMemo(() => groupMenus(visibleMenus), [visibleMenus]);

  /** الصلاحيات مجمّعة حسب الموديول: "retail:view" → المبيعات: عرض. */
  const permGroups = useMemo(() => {
    const map = new Map<string, string[]>();
    for (const p of permissions) {
      const [mod, act] = p.split(":");
      if (!mod) continue;
      if (!map.has(mod)) map.set(mod, []);
      map.get(mod)!.push(act ?? "");
    }
    return [...map.entries()].sort((a, b) => a[0].localeCompare(b[0], "ar"));
  }, [permissions]);

  const displayName = user?.first_name || user?.username || "مستخدم";

  return (
    <div>
      <PageHeader
        title="لوحتي"
        subtitle={`مرحبًا ${displayName} — بيانات حسابك وصلاحياتك واختصاراتك حسب دورك`}
      />
      <ErrorBox message={error} />
      {loading ? (
        <Loading />
      ) : (
        <>
          <Card title="بيانات المستخدم">
            <div className="user-profile">
              <span className="user-avatar user-avatar-lg" aria-hidden="true">
                {displayName.trim().charAt(0)}
              </span>
              <div>
                <div className="user-profile-name">{displayName}</div>
                <div className="muted">@{user?.username}</div>
                <div className="tag-list">
                  {(roles.length > 0 ? roles : [user?.role ?? "مستخدم"]).map(
                    (r) => (
                      <span key={r} className="tag">
                        {r}
                      </span>
                    ),
                  )}
                </div>
                <div className="muted small">
                  الشركة: {companyName || "—"}
                </div>
                <div className="muted small">
                  الفروع:{" "}
                  {branches.length > 0
                    ? branches.map((b) => b.name).join("، ")
                    : "—"}
                </div>
              </div>
            </div>
          </Card>

          <Card title="الثيم">
            <div className="theme-picker" role="radiogroup" aria-label="اختيار الثيم">
              {THEMES.map((t) => (
                <button
                  key={t.value}
                  type="button"
                  role="radio"
                  aria-checked={(user?.theme ?? "light") === t.value}
                  className={`theme-option${(user?.theme ?? "light") === t.value ? " selected" : ""}`}
                  onClick={() => void pickTheme(t.value)}
                >
                  <span className="theme-swatch" style={{ background: t.swatch }} aria-hidden="true" />
                  {t.label}
                </button>
              ))}
            </div>
            {themeMsg && <div className="success-box">{themeMsg}</div>}
            <ErrorBox message={themeError} />
          </Card>

          <Card title="تغيير كلمة المرور">
            <div className="form-grid">
              <label className="field">
                <span>كلمة المرور الحالية</span>
                <input
                  type="password"
                  value={currentPassword}
                  onChange={(e) => setCurrentPassword(e.target.value)}
                  autoComplete="current-password"
                />
              </label>
              <label className="field">
                <span>كلمة المرور الجديدة</span>
                <input
                  type="password"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  autoComplete="new-password"
                />
              </label>
              <label className="field">
                <span>تأكيد كلمة المرور الجديدة</span>
                <input
                  type="password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  autoComplete="new-password"
                />
              </label>
              <div className="form-actions">
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={passwordBusy || !currentPassword || !newPassword}
                  onClick={() => void changePassword()}
                >
                  تغيير كلمة المرور
                </button>
              </div>
            </div>
            {passwordMsg && <div className="success-box">{passwordMsg}</div>}
            <ErrorBox message={passwordError} />
          </Card>

          <Card title="تغيير البريد الإلكتروني">
            <p className="muted">
              البريد الحالي: <span dir="ltr">{user?.email || "لا يوجد"}</span>
              {" — "}
              لا يتغيّر إلا بعد فتح رابط التأكيد الذي يصل البريد الجديد، ويظل الحالي هو
              الذي تصله رسائل استعادة كلمة المرور حتى ذلك الحين.
            </p>
            {pendingEmail && (
              <div className="alert alert-warning">
                بانتظار التأكيد: <span dir="ltr">{pendingEmail}</span> — إن كان العنوان خطأ
                فاطلب من مدير النظام إلغاء التغيير المعلّق.
              </div>
            )}
            <div className="form-grid">
              <label className="field">
                <span>البريد الإلكتروني الجديد</span>
                <input
                  type="email"
                  dir="ltr"
                  value={newEmail}
                  onChange={(e) => setNewEmail(e.target.value)}
                  autoComplete="email"
                />
              </label>
              <label className="field">
                <span>كلمة المرور الحالية</span>
                <input
                  type="password"
                  value={emailPassword}
                  onChange={(e) => setEmailPassword(e.target.value)}
                  autoComplete="current-password"
                />
              </label>
              <div className="form-actions">
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={emailBusy || !newEmail.trim() || !emailPassword}
                  onClick={() => void changeEmail()}
                >
                  إرسال رابط التأكيد
                </button>
              </div>
            </div>
            {emailMsg && <div className="success-box">{emailMsg}</div>}
            <ErrorBox message={emailError} />
          </Card>

          <Card title="المصادقة الثنائية (TOTP)">
            {!mfa ? (
              <Loading label="جارٍ تحميل حالة المصادقة الثنائية…" />
            ) : mfa.enrolled ? (
              <>
                <p className="muted">
                  مفعّلة على: <strong>{mfa.device || "جهاز"}</strong>
                  {" — "}رموز استرجاع متاحة: <strong>{mfa.recovery_codes_left}</strong>
                  {mfa.last_used_at ? ` — آخر استخدام: ${fmtDateTimeDMY(mfa.last_used_at)}` : ""}
                </p>
                <div className="form-grid">
                  <label className="field">
                    <span>كلمة المرور الحالية</span>
                    <input
                      type="password"
                      value={mfaPassword}
                      onChange={(e) => setMfaPassword(e.target.value)}
                      autoComplete="current-password"
                    />
                  </label>
                  <label className="field">
                    <span>الكود الحالي من التطبيق</span>
                    <input
                      type="text"
                      dir="ltr"
                      inputMode="numeric"
                      value={mfaCode}
                      onChange={(e) => setMfaCode(e.target.value)}
                      autoComplete="one-time-code"
                    />
                  </label>
                  <div className="form-actions">
                    <button
                      type="button"
                      className="btn btn-outline-primary"
                      disabled={mfaBusy || !mfaPassword || mfaCode.trim().length < 6}
                      onClick={() => void mfaAction("/auth/mfa/recovery-codes/")}
                    >
                      رموز استرجاع جديدة
                    </button>
                    <button
                      type="button"
                      className="btn btn-outline-danger"
                      disabled={mfaBusy || !mfaPassword || mfaCode.trim().length < 6}
                      onClick={() => void mfaAction("/auth/mfa/disable/")}
                    >
                      تعطيل المصادقة الثنائية
                    </button>
                  </div>
                </div>
                {mfa.required && (
                  <p className="muted small">
                    المصادقة الثنائية إلزامية للمشرف العام: بعد التعطيل يعيدك النظام إلى
                    شاشة تسجيل جهاز مباشرة.
                  </p>
                )}
              </>
            ) : (
              <>
                <p className="muted">
                  فعّلها لتصبح كلمة المرور وحدها غير كافية للدخول: يُطلب كود من تطبيق
                  المصادقة على تليفونك في كل دخول، ولك رموز استرجاع لمرة واحدة عند فقدان
                  الجهاز.
                </p>
                <MfaEnrollment
                  onDone={() => {
                    void loadMfa();
                    void refreshMe();
                  }}
                />
              </>
            )}
            {mfaCodes && (
              <div className="alert alert-success">
                <p>رموز الاسترجاع الجديدة — احفظها الآن، لن تُعرض مرة أخرى:</p>
                <ul className="mfa-codes" dir="ltr">
                  {mfaCodes.map((c) => (
                    <li key={c}>
                      <code>{c}</code>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {mfaMsg && <div className="success-box">{mfaMsg}</div>}
            <ErrorBox message={mfaError} />
          </Card>

          <Card title="اختصارات سريعة حسب دوري">
            {groups.length === 0 ? (
              <p className="muted">لا توجد شاشات متاحة لدورك بعد.</p>
            ) : (
              groups.map((g) => (
                <div key={g.key} className="quick-group">
                  <h3 className="sub-title">{g.label}</h3>
                  <div className="row-actions">
                    {g.items.map((m) => (
                      <Link
                        key={m.key}
                        to={m.path}
                        className="btn btn-outline-primary btn-sm"
                      >
                        {m.label_ar}
                      </Link>
                    ))}
                  </div>
                </div>
              ))
            )}
          </Card>

          <Card title="صلاحياتي">
            {permGroups.length === 0 ? (
              <p className="muted">لا توجد صلاحيات مسجلة.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>الموديول</th>
                      <th>الإجراءات المسموحة</th>
                    </tr>
                  </thead>
                  <tbody>
                    {permGroups.map(([mod, acts]) => (
                      <tr key={mod}>
                        <td>{MODULE_LABELS[mod] ?? mod}</td>
                        <td>
                          <div className="tag-list">
                            {acts.map((a) => (
                              <span key={a} className="tag">
                                {ACTION_LABELS[a] ?? a}
                              </span>
                            ))}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </>
      )}
    </div>
  );
}
