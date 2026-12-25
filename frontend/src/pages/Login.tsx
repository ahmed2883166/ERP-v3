import { useState, type FormEvent } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { apiPost } from "../api";
import { useAuth } from "../auth";
import MfaEnrollment, { type MfaEnableResult } from "../components/MfaEnrollment";
import { Card, ErrorBox, PageHeader } from "../components/ui";
import { Button } from "../components/Button";
import { Logo } from "../components/Logo";

type Step =
  | { kind: "credentials" }
  | { kind: "mfa"; challengeToken: string }
  | { kind: "enroll"; enrollmentToken: string };

export default function LoginPage() {
  const { login, completeMfa, loginWithToken } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [step, setStep] = useState<Step>({ kind: "credentials" });
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [useRecovery, setUseRecovery] = useState(false);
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

  // الرابط العميق كان يضيع بعد الدخول (دائمًا "/"): نرجع لما طلبه المستخدم.
  const target = (() => {
    const from = (location.state as
      | { from?: { pathname?: string; search?: string } }
      | null)?.from;
    if (from?.pathname && from.pathname !== "/login") {
      return `${from.pathname}${from.search ?? ""}`;
    }
    return "/";
  })();

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const outcome = await login(username, password);
      if (outcome.kind === "mfa") {
        setStep({ kind: "mfa", challengeToken: outcome.challengeToken });
        setCode("");
        return;
      }
      if (outcome.kind === "enroll") {
        setStep({ kind: "enroll", enrollmentToken: outcome.enrollmentToken });
        return;
      }
      navigate(target, { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تسجيل الدخول");
    } finally {
      setBusy(false);
    }
  };

  const submitCode = async (e: FormEvent) => {
    e.preventDefault();
    if (step.kind !== "mfa") return;
    setError(null);
    setBusy(true);
    try {
      await completeMfa(step.challengeToken, code.trim(), useRecovery ? "recovery" : "totp");
      navigate(target, { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر التحقق من الكود");
    } finally {
      setBusy(false);
    }
  };

  const finishEnrollment = (result: MfaEnableResult) => {
    // التسجيل عبر صفحة الدخول يرجع اعتمادًا جاهزًا: رمزًا في وضع الرمز،
    // أو جلسة كوكي فقط (بلا رمز) في الوضع الافتراضي.
    if (result.user) loginWithToken(result.token, result.user);
    navigate(target, { replace: true });
  };

  const header = () => {
    if (step.kind === "mfa") return "التحقق بخطوتين";
    if (step.kind === "enroll") return "تسجيل جهاز المصادقة الثنائية";
    return forgot ? "إعادة تعيين كلمة المرور" : "تسجيل الدخول إلى النظام";
  };

  return (
    <div className="auth-wrap">
      <Card>
        <PageHeader title={<Logo height={38} />} subtitle={header()} />
        {step.kind === "enroll" ? (
          <MfaEnrollment enrollmentToken={step.enrollmentToken} onDone={finishEnrollment} />
        ) : step.kind === "mfa" ? (
          <form className="form-col" onSubmit={submitCode}>
            <p className="muted">
              {useRecovery
                ? "أدخل أحد رموز الاسترجاع التي حفظتها عند تسجيل الجهاز."
                : "أدخل الكود الحالي من تطبيق المصادقة على تليفونك."}
            </p>
            <label className="field">
              <span>{useRecovery ? "رمز الاسترجاع" : "كود المصادقة (٦ أرقام)"}</span>
              <input
                type="text"
                dir="ltr"
                inputMode={useRecovery ? "text" : "numeric"}
                autoComplete="one-time-code"
                value={code}
                onChange={(e) => setCode(e.target.value)}
                required
                autoFocus
              />
            </label>
            <ErrorBox message={error} />
            <Button variant="primary" className="w-100" type="submit" disabled={busy || !code.trim()}>
              {busy ? "جارٍ التحقق…" : "تحقق ودخول"}
            </Button>
            <p className="muted center">
              <a
                href="/login"
                onClick={(e) => {
                  e.preventDefault();
                  setUseRecovery((v) => !v);
                  setCode("");
                  setError(null);
                }}
              >
                {useRecovery ? "استخدام كود التطبيق بدلًا من ذلك" : "فقدت الجهاز؟ استخدم رمز استرجاع"}
              </a>
            </p>
            <p className="muted center">
              <a
                href="/login"
                onClick={(e) => {
                  e.preventDefault();
                  setStep({ kind: "credentials" });
                  setCode("");
                  setError(null);
                  setUseRecovery(false);
                }}
              >
                العودة لتسجيل الدخول من جديد
              </a>
            </p>
          </form>
        ) : forgot ? (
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
            <Button variant="primary" className="w-100" type="submit" disabled={busy}>
              {busy ? "جارٍ الإرسال…" : "إرسال رابط إعادة التعيين"}
            </Button>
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
            <Button variant="primary" className="w-100" type="submit" disabled={busy}>
              {busy ? "جارٍ تسجيل الدخول…" : "دخول"}
            </Button>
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
        {step.kind === "credentials" && !forgot && (
          <p className="muted center">
            ليس لديك شركة بعد؟ <a href="/setup">ابدأ إعداد شركة جديدة</a>
          </p>
        )}
      </Card>
    </div>
  );
}
