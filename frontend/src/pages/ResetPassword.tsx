import { useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { apiPost } from "../api";
import { Card, ErrorBox, PageHeader } from "../components/ui";

export default function ResetPasswordPage() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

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
        token,
        new_password: newPassword,
        confirm_password: confirmPassword,
      });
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
            <button className="btn btn-primary w-100" type="submit" disabled={busy || !token}>
              {busy ? "جارٍ الحفظ…" : "حفظ كلمة المرور"}
            </button>
            {!token && (
              <p className="muted center">
                الرابط ناقص. اطلب رابطًا جديدًا من صفحة الدخول أو راجع مدير النظام.
              </p>
            )}
          </form>
        )}
      </Card>
    </div>
  );
}
