import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { apiPost } from "../api";
import { Card, ErrorBox, Loading, PageHeader } from "../components/ui";
import { Button } from "../components/Button";

// الجلسة في sessionStorage: تنجو من إعادة تحميل الصفحة داخل نفس التبويب،
// وتنتهي وحدها على السيرفر بعد دقائق.
const SESSION_KEY = "erp_reset_session";

/** الرمز يصل في جزء العنوان (#token=) أو في استعلام قديم (?token=). */
function readToken(): string {
  const fromHash = new URLSearchParams(window.location.hash.replace(/^#/, "")).get("token");
  if (fromHash) return fromHash;
  return new URLSearchParams(window.location.search).get("token") ?? "";
}

/** يمسح الرمز من شريط العنوان فلا يبقى في السجل ولا في نسخة الرابط. */
function stripTokenFromAddress(): void {
  if (window.location.hash || window.location.search) {
    window.history.replaceState({}, "", window.location.pathname);
  }
}

export default function ResetPasswordPage() {
  const [resetSession, setResetSession] = useState("");
  const [exchanging, setExchanging] = useState(true);
  const [linkError, setLinkError] = useState<string | null>(null);
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const started = useRef(false);

  // الرمز يُصرف مرة واحدة مقابل جلسة قصيرة على السيرفر، ثم يُمسح من العنوان.
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const token = readToken();
    stripTokenFromAddress();
    if (!token) {
      const saved = sessionStorage.getItem(SESSION_KEY) ?? "";
      if (saved) {
        setResetSession(saved);
        setExchanging(false);
        return;
      }
      setExchanging(false);
      setLinkError(
        "الرابط ناقص أو نُزع منه الرمز (بعض التطبيقات تقطع الجزء بعد # عند اللصق). " +
          "اطلب رابطًا جديدًا من صفحة الدخول أو راجع مدير النظام.",
      );
      return;
    }
    apiPost<{ reset_session: string }>("/auth/reset-session/", { token })
      .then((res) => {
        sessionStorage.setItem(SESSION_KEY, res.reset_session);
        setResetSession(res.reset_session);
      })
      .catch((err) => {
        setLinkError(err instanceof Error ? err.message : "الرابط غير صالح أو منتهي الصلاحية.");
      })
      .finally(() => setExchanging(false));
  }, []);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (newPassword.length < 6) {
      setError("كلمة المرور الجديدة 6 أحرف فأكثر.");
      return;
    }
    if (newPassword !== confirmPassword) {
      setError("تأكيد كلمة المرور غير مطابق.");
      return;
    }
    setBusy(true);
    try {
      const res = await apiPost<{ detail: string }>("/auth/reset-password/", {
        reset_session: resetSession,
        new_password: newPassword,
        confirm_password: confirmPassword,
      });
      sessionStorage.removeItem(SESSION_KEY);
      setResetSession("");
      setDone(res.detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تعيين كلمة المرور");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth-wrap">
      <Card>
        <PageHeader title="ERP-v3" subtitle="تعيين كلمة مرور جديدة" />
        {done ? (
          <>
            <div className="success-box">{done}</div>
            <p className="muted center">
              <Link to="/login">العودة لتسجيل الدخول</Link>
            </p>
          </>
        ) : exchanging ? (
          <Loading label="جارٍ التحقق من الرابط…" />
        ) : linkError ? (
          <>
            <ErrorBox message={linkError} />
            <p className="muted center">
              <Link to="/login">طلب رابط جديد من صفحة الدخول</Link>
            </p>
          </>
        ) : (
          <form className="form-col" onSubmit={submit}>
            <label className="field">
              <span>كلمة المرور الجديدة</span>
              <input
                type="password"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                required
                autoComplete="new-password"
              />
            </label>
            <label className="field">
              <span>تأكيد كلمة المرور الجديدة</span>
              <input
                type="password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                required
                autoComplete="new-password"
              />
            </label>
            <ErrorBox message={error} />
            <Button variant="primary" className="w-100" type="submit" disabled={busy || !resetSession}>
              {busy ? "جارٍ الحفظ…" : "حفظ كلمة المرور"}
            </Button>
          </form>
        )}
      </Card>
    </div>
  );
}
