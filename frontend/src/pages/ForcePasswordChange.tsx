import { useState, type FormEvent } from "react";
import { apiPost, type AuthResponse } from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, PageHeader } from "../components/ui";
import { Button } from "../components/Button";

/** شاشة إلزامية: كلمة المرور مؤقتة (وضعها المدير) ولا يُفتح النظام قبل تغييرها. */
export default function ForcePasswordChange() {
  const { applyAuth, logout } = useAuth();
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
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
      const res = await apiPost<AuthResponse>("/auth/change-password/", {
        current_password: currentPassword,
        new_password: newPassword,
        confirm_password: confirmPassword,
      });
      applyAuth(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تغيير كلمة المرور");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth-wrap">
      <Card>
        <PageHeader title="ERP-v3" subtitle="كلمة المرور الحالية مؤقتة، غيّرها للمتابعة" />
        <form className="form-col" onSubmit={submit}>
          <label className="field">
            <span>كلمة المرور المؤقتة</span>
            <input
              type="password"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              required
              autoComplete="current-password"
            />
          </label>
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
          <Button variant="primary" className="w-100" type="submit" disabled={busy}>
            {busy ? "جارٍ الحفظ…" : "تغيير كلمة المرور"}
          </Button>
          <p className="muted center">
            <a
              href="/login"
              onClick={(e) => {
                e.preventDefault();
                logout();
              }}
            >
              تسجيل الخروج
            </a>
          </p>
        </form>
      </Card>
    </div>
  );
}
