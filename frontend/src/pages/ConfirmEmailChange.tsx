import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { apiPost } from "../api";
import { Card, ErrorBox, Loading, PageHeader } from "../components/ui";

/** تأكيد البريد الجديد من رابط الرسالة — يعمل بلا تسجيل دخول. */
function readToken(): string {
  const fromHash = new URLSearchParams(window.location.hash.replace(/^#/, "")).get("token");
  if (fromHash) return fromHash;
  return new URLSearchParams(window.location.search).get("token") ?? "";
}

function stripTokenFromAddress(): void {
  if (window.location.hash || window.location.search) {
    window.history.replaceState({}, "", window.location.pathname);
  }
}

export default function ConfirmEmailChangePage() {
  const [busy, setBusy] = useState(true);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const token = readToken();
    stripTokenFromAddress();
    if (!token) {
      setBusy(false);
      setError(
        "الرابط ناقص أو نُزع منه الرمز (بعض التطبيقات تقطع الجزء بعد # عند اللصق). " +
          "اطلب رابط تأكيد جديدًا من صفحة حسابك، أو اطلب من مدير النظام إلغاء التغيير المعلّق.",
      );
      return;
    }
    apiPost<{ detail: string }>("/auth/confirm-email-change/", { token })
      .then((res) => setMessage(res.detail))
      .catch((err) => setError(err instanceof Error ? err.message : "تعذّر تأكيد البريد."))
      .finally(() => setBusy(false));
  }, []);

  return (
    <div className="auth-wrap">
      <Card>
        <PageHeader title="ERP-v3" subtitle="تأكيد البريد الإلكتروني" />
        {busy ? (
          <Loading label="جارٍ تأكيد البريد…" />
        ) : error ? (
          <ErrorBox message={error} />
        ) : (
          <div className="success-box">{message}</div>
        )}
        <p className="muted center">
          <Link to="/login">العودة لتسجيل الدخول</Link>
        </p>
      </Card>
    </div>
  );
}
