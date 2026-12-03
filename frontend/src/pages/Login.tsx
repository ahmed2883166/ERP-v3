import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../auth";
import { Card, ErrorBox, PageHeader } from "../components/ui";

export default function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await login(username, password);
      navigate("/", { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تسجيل الدخول");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth-wrap">
      <Card>
        <PageHeader title="ERP-v3" subtitle="تسجيل الدخول إلى النظام" />
        <form className="form-col" onSubmit={submit}>
          <label className="field">
            <span>اسم المستخدم</span>
            <input
              type="text"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              required
              autoComplete="username"
            />
          </label>
          <label className="field">
            <span>كلمة المرور</span>
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
              autoComplete="current-password"
            />
          </label>
          <ErrorBox message={error} />
          <button className="btn btn-primary btn-block" type="submit" disabled={busy}>
            {busy ? "جارٍ تسجيل الدخول…" : "دخول"}
          </button>
        </form>
        <p className="muted center">
          ليس لديك شركة بعد؟{" "}
          <a href="/setup">ابدأ إعداد شركة جديدة</a>
        </p>
      </Card>
    </div>
  );
}
