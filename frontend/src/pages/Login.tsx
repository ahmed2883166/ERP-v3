import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { apiPost } from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, PageHeader } from "../components/ui";

export default function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [forgot, setForgot] = useState(false);
  const [identifier, setIdentifier] = useState("");
  const [forgotMsg, setForgotMsg] = useState<string | null>(null);

  const submitForgot = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setForgotMsg(null);
    setBusy(true);
    try {
      const res = await apiPost<{ detail: string }>("/auth/forgot-password/", { identifier });
      setForgotMsg(res.detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر إرسال طلب إعادة التعيين");
    } finally {
      setBusy(false);
    }
  };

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
        <PageHeader
          title="ERP-v3"
          subtitle={forgot ? "إعادة تعيين كلمة المرور" : "تسجيل الدخول إلى النظام"}
        />
        {forgot ? (
          <form className="form-col" onSubmit={submitForgot}>
            <label className="field">
              <span>اسم المستخدم أو البريد الإلكتروني</span>
              <input
                type="text"
                value={identifier}
                onChange={(e) => setIdentifier(e.target.value)}
                required
                autoComplete="username"
              />
            </label>
            {forgotMsg && <div className="success-box">{forgotMsg}</div>}
            <ErrorBox message={error} />
            <button className="btn btn-primary w-100" type="submit" disabled={busy}>
              {busy ? "جارٍ الإرسال…" : "إرسال رابط إعادة التعيين"}
            </button>
            <p className="muted center">
              <a
                href="/login"
                onClick={(e) => {
                  e.preventDefault();
                  setForgot(false);
                  setForgotMsg(null);
                  setError(null);
                }}
              >
                العودة لتسجيل الدخول
              </a>
            </p>
          </form>
        ) : (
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
          <button className="btn btn-primary w-100" type="submit" disabled={busy}>
            {busy ? "جارٍ تسجيل الدخول…" : "دخول"}
          </button>
          <p className="muted center">
            <a
              href="/login"
              onClick={(e) => {
                e.preventDefault();
                setForgot(true);
                setError(null);
              }}
            >
              نسيت كلمة المرور؟
            </a>
          </p>
        </form>
        )}
        <p className="muted center">
          ليس لديك شركة بعد؟{" "}
          <a href="/setup">ابدأ إعداد شركة جديدة</a>
        </p>
      </Card>
    </div>
  );
}
