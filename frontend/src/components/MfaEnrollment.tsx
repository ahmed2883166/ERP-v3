import { useEffect, useState } from "react";
import { apiPost, type User } from "../api";
import { Card, ErrorBox, Loading } from "./ui";

export interface MfaSetupInfo {
  username: string;
  issuer: string;
  secret: string;
  otpauth_uri: string;
  qr_svg: string;
  digits?: number;
  period?: number;
}

export interface MfaEnableResult {
  enrolled: boolean;
  recovery_codes: string[];
  recovery_codes_note?: string;
  token?: string;
  user?: User;
}

/**
 * تسجيل جهاز مصادقة ثنائية (TOTP) — يستخدمه مساران:
 * - صفحة الدخول: مشرف عام ملزَم بالتسجيل (برمز تسجيل مؤقت، بلا جلسة).
 * - لوحة المستخدم: من يريد تفعيلها بجلسة قائمة.
 * في الحالتين يعرض مفتاحًا ورمز QR ثم يؤكد بكود من التطبيق، ويعرض رموز
 * الاسترجاع مرة واحدة قبل المتابعة.
 */
export default function MfaEnrollment({
  enrollmentToken,
  onDone,
}: {
  enrollmentToken?: string;
  onDone: (result: MfaEnableResult) => void;
}) {
  const [info, setInfo] = useState<MfaSetupInfo | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [pending, setPending] = useState<MfaEnableResult | null>(null);
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const res = await apiPost<MfaSetupInfo>(
          "/auth/mfa/setup/",
          enrollmentToken ? { enrollment_token: enrollmentToken } : {},
        );
        if (alive) setInfo(res);
      } catch (e) {
        if (alive) setError(e instanceof Error ? e.message : "تعذّر بدء تسجيل الجهاز");
      }
    })();
    return () => {
      alive = false;
    };
  }, [enrollmentToken]);

  const confirm = async () => {
    setError(null);
    setBusy(true);
    try {
      const res = await apiPost<MfaEnableResult>("/auth/mfa/enable/", {
        ...(enrollmentToken ? { enrollment_token: enrollmentToken } : {}),
        code: code.trim(),
      });
      setPending(res);
      setCodes(res.recovery_codes);
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر تأكيد الجهاز");
    } finally {
      setBusy(false);
    }
  };

  if (codes && pending) {
    return (
      <Card title="رموز الاسترجاع">
        <p className="muted">
          احفظ هذه الرموز الآن — تُعرض مرة واحدة فقط، وكل رمز يعمل مرة واحدة عند
          فقدان الجهاز.
        </p>
        <ul className="mfa-codes" dir="ltr">
          {codes.map((c) => (
            <li key={c}>
              <code>{c}</code>
            </li>
          ))}
        </ul>
        <div className="form-actions">
          <button type="button" className="btn btn-primary" onClick={() => onDone(pending)}>
            حفظت الرموز — متابعة
          </button>
        </div>
      </Card>
    );
  }

  if (!info) {
    return (
      <Card title="تسجيل جهاز المصادقة الثنائية">
        {error ? <ErrorBox message={error} /> : <Loading label="جارٍ تحضير مفتاح الجهاز…" />}
      </Card>
    );
  }

  return (
    <Card title="تسجيل جهاز المصادقة الثنائية">
      <p className="muted">
        افتح تطبيق مصادقة على تليفونك (Google Authenticator أو أي تطبيق TOTP)،
        وامسح رمز QR، أو أدخل المفتاح يدويًا.
      </p>
      <div className="mfa-qr" dangerouslySetInnerHTML={{ __html: info.qr_svg }} />
      <p className="muted small">
        المفتاح اليدوي:{" "}
        <code dir="ltr">{info.secret}</code>
      </p>
      <label className="field">
        <span>الكود من التطبيق (٦ أرقام)</span>
        <input
          type="text"
          inputMode="numeric"
          autoComplete="one-time-code"
          dir="ltr"
          value={code}
          onChange={(e) => setCode(e.target.value)}
        />
      </label>
      <ErrorBox message={error} />
      <div className="form-actions">
        <button
          type="button"
          className="btn btn-primary"
          disabled={busy || code.trim().length < 6}
          onClick={() => void confirm()}
        >
          {busy ? "جارٍ التأكيد…" : "تفعيل المصادقة الثنائية"}
        </button>
      </div>
    </Card>
  );
}
