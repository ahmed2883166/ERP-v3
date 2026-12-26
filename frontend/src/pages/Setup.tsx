import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { apiGet, apiPost, type Activity, type User } from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { Button } from "../components/Button";

interface SetupResponse {
  /** في وضع الجلسة لا يُرسل الخادم رمزًا إطلاقًا. */
  token?: string;
  auth_mode?: "session" | "token";
  company: { id: number; name: string; prevent_self_approval?: boolean };
  user: User;
  warnings?: string[];
}

/** خيار بلد/عملة كما يرجعه `/api/setup/` قبل تسجيل الدخول. */
interface SetupOptions {
  countries: { code: string; name_ar: string; name_en?: string; currency_code?: string }[];
  currencies: { code: string; name_ar: string; symbol?: string }[];
}

/**
 * احتياط المعالج: يُستخدم فقط إن لم ترجع حمولة `/api/setup/` قوائم
 * (خادم أقدم أو شبكة). المصدر هو الحمولة، وفيها البلدان التي لها حزمة
 * ضرائب ومرتبات فقط.
 */
const COUNTRY_FALLBACK = [
  { code: "EG", label: "مصر" },
  { code: "SA", label: "السعودية" },
];
const CURRENCY_FALLBACK = [
  { code: "EGP", label: "جنيه مصري (EGP)" },
  { code: "SAR", label: "ريال سعودي (SAR)" },
  { code: "AED", label: "درهم إماراتي (AED)" },
  { code: "USD", label: "دولار أمريكي (USD)" },
  { code: "EUR", label: "يورو (EUR)" },
];

export default function SetupPage() {
  const { applyAuth, user: currentUser } = useAuth();
  const navigate = useNavigate();
  const [step, setStep] = useState(1);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Step 1 — company
  const [companyName, setCompanyName] = useState("");
  const [taxNumber, setTaxNumber] = useState("");
  const [phone, setPhone] = useState("");
  const [email, setEmail] = useState("");
  const [address, setAddress] = useState("");
  const [currencyCode, setCurrencyCode] = useState("EGP");
  const [country, setCountry] = useState("EG");
  // Step 2 — admin
  const [adminUsername, setAdminUsername] = useState("");
  const [adminPassword, setAdminPassword] = useState("");
  const [adminFirstName, setAdminFirstName] = useState("");
  // فصل الأدوار مفعّل افتراضيًا — يحتاج مستخدمًا ثانيًا للاعتماد.
  const [preventSelfApproval, setPreventSelfApproval] = useState(true);
  // Step 3 — activities
  const [selected, setSelected] = useState<string[]>(["retail"]);
  // مفتاح الترخيص: يطلبه المورّد مرة واحدة عند إنشاء الشركة على نسخة مرخّصة.
  const [licenseKey, setLicenseKey] = useState("");

  const activities = useLoad<Activity[]>(() => apiGet<Activity[]>("/modules/activities/"));
  // المعالج قبل تسجيل الدخول: الحمولة العامة الوحيدة المتاحة هي /api/setup/.
  const options = useLoad<SetupOptions>(() => apiGet<SetupOptions>("/setup/", { auth: false }), [], "/setup/");
  const countries =
    options.data?.countries && options.data.countries.length > 0
      ? options.data.countries.map((c) => ({ code: c.code, label: c.name_ar }))
      : COUNTRY_FALLBACK;
  const currencies =
    options.data?.currencies && options.data.currencies.length > 0
      ? options.data.currencies.map((c) => ({ code: c.code, label: `${c.name_ar} (${c.code})` }))
      : CURRENCY_FALLBACK;

  const toggleActivity = (code: string) =>
    setSelected((prev) =>
      prev.includes(code) ? prev.filter((c) => c !== code) : [...prev, code],
    );

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const res = await apiPost<SetupResponse>("/setup/", {
        company: {
          name: companyName,
          tax_number: taxNumber,
          phone,
          email,
          address,
          currency_code: currencyCode,
          country,
          prevent_self_approval: preventSelfApproval,
        },
        // بعد التصفير يبقى حساب المدير مسجلًا دخوله بلا شركة — يُرسل
        // admin فارغًا فينشئ الشركة بحسابه الحالي.
        admin: currentUser
          ? {}
          : {
              username: adminUsername,
              password: adminPassword,
              first_name: adminFirstName,
            },
        activities: selected,
        // لا يُرسل الحقل فارغًا: غيابه هو ما يعني «بلا ترخيص» في الخادم.
        ...(licenseKey.trim() ? { license: licenseKey.trim() } : {}),
      });
      applyAuth({ user: res.user, token: res.token, auth_mode: res.auth_mode });
      navigate("/", { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر إنشاء الشركة");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth-wrap wide">
      <Card>
        <PageHeader title="إعداد شركة جديدة" subtitle="ثلاث خطوات لإنشاء شركتك وبدء العمل" />
        <div className="steps">
          <span className={step >= 1 ? "step active" : "step"}>1 — بيانات الشركة</span>
          <span className={step >= 2 ? "step active" : "step"}>2 — المستخدم المسؤول</span>
          <span className={step >= 3 ? "step active" : "step"}>3 — الأنشطة</span>
        </div>
        <form className="form-col" onSubmit={submit}>
          {step === 1 && (
            <>
              <label className="field">
                <span>اسم الشركة *</span>
                <input value={companyName} onChange={(e) => setCompanyName(e.target.value)} required />
              </label>
              <label className="field">
                <span>الرقم الضريبي</span>
                <input value={taxNumber} onChange={(e) => setTaxNumber(e.target.value)} />
              </label>
              <label className="field">
                <span>الهاتف</span>
                <input value={phone} onChange={(e) => setPhone(e.target.value)} />
              </label>
              <label className="field">
                <span>البريد الإلكتروني</span>
                <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
              </label>
              <label className="field">
                <span>العنوان</span>
                <input value={address} onChange={(e) => setAddress(e.target.value)} />
              </label>
              <label className="field">
                <span>العملة</span>
                <select value={currencyCode} onChange={(e) => setCurrencyCode(e.target.value)}>
                  {currencies.map((c) => (
                    <option key={c.code} value={c.code}>
                      {c.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>البلد *</span>
                <select value={country} onChange={(e) => setCountry(e.target.value)}>
                  {countries.map((c) => (
                    <option key={c.code} value={c.code}>
                      {c.label}
                    </option>
                  ))}
                </select>
              </label>
              <p className="muted small">
                بلد الشركة يحدد حزمة الضرائب والتأمينات في المرتبات — مصر:
                قانون 7 لسنة 2024 للضريبة + التأمينات الاجتماعية، السعودية:
                لا ضريبة دخل على الرواتب، التأمينات الاجتماعية (GOSI) فقط.
              </p>
              <Button variant="primary" className="w-100" type="button" disabled={!companyName.trim()} onClick={() => setStep(2)}
              >
                التالي
              </Button>
            </>
          )}
          {step === 2 && (
            <>
              {currentUser ? (
                <p className="muted">
                  سيتم استخدام حسابك الحالي (
                  <strong>{currentUser.username}</strong>) كمدير للشركة الجديدة
                  — لا حاجة لإنشاء مستخدم جديد.
                </p>
              ) : (
                <>
                  <label className="field">
                    <span>اسم المستخدم *</span>
                    <input value={adminUsername} onChange={(e) => setAdminUsername(e.target.value)} required />
                  </label>
                  <label className="field">
                    <span>كلمة المرور *</span>
                    <input
                      type="password"
                      value={adminPassword}
                      onChange={(e) => setAdminPassword(e.target.value)}
                      required
                      autoComplete="new-password"
                    />
                  </label>
                  <label className="field">
                    <span>الاسم الأول</span>
                    <input value={adminFirstName} onChange={(e) => setAdminFirstName(e.target.value)} />
                  </label>
                </>
              )}
              <label className="checkbox-item">
                <input
                  type="checkbox"
                  checked={preventSelfApproval}
                  onChange={(e) => setPreventSelfApproval(e.target.checked)}
                />
                <span>منع اعتماد المنشئ لمستنده (فصل الأدوار) — مفعّل افتراضيًا</span>
              </label>
              <p className="muted small">
                {preventSelfApproval
                  ? "بهذا الإعداد لا يستطيع من أنشأ المستند اعتماده بنفسه، فستحتاج مستخدمًا ثانيًا بصلاحية الاعتماد من اليوم الأول — أنشئه بعد الإعداد مباشرة وقبل أول اعتماد."
                  : "بإيقافه يستطيع منشئ المستند اعتماده بنفسه، وهو مناسب إن كان المحاسب واحدًا. يمكنك تفعيله لاحقًا من صفحة الشركات والفروع."}
              </p>
              <div className="row-between">
                <Button variant="outline-secondary" type="button" onClick={() => setStep(1)}>
                  رجوع
                </Button>
                <Button variant="primary" type="button" disabled={!currentUser && (!adminUsername.trim() || !adminPassword)} onClick={() => setStep(3)}
                >
                  التالي
                </Button>
              </div>
            </>
          )}
          {step === 3 && (
            <>
              <p className="muted">اختر الأنشطة التي تعمل بها شركتك — يمكنك تفعيل وحدات إضافية لاحقًا من صفحة الوحدات.</p>
              {activities.loading ? (
                <Loading />
              ) : activities.error ? (
                <ErrorBox message={activities.error} />
              ) : (
                <div className="checkbox-list">
                  {(activities.data ?? []).map((a) => (
                    <label key={a.code} className="checkbox-item">
                      <input
                        type="checkbox"
                        checked={selected.includes(a.code)}
                        onChange={() => toggleActivity(a.code)}
                      />
                      <span>
                        {a.name_ar} <span className="muted">({a.name_en})</span>
                      </span>
                    </label>
                  ))}
                </div>
              )}
              <label className="field">
                <span>مفتاح الترخيص</span>
                <textarea
                  value={licenseKey}
                  onChange={(e) => setLicenseKey(e.target.value)}
                  rows={3}
                  placeholder="الصق مفتاح الترخيص الذي وصلك من المورّد"
                />
              </label>
              <p className="muted">
                إن كانت نسختك تحتاج ترخيصًا فلن تكتمل الخطوة بدونه — اطلبه من المورّد.
              </p>
              <ErrorBox message={error} />
              <div className="row-between">
                <Button variant="outline-secondary" type="button" onClick={() => setStep(2)}>
                  رجوع
                </Button>
                <Button variant="primary" type="submit" disabled={busy}>
                  {busy ? "جارٍ الإنشاء…" : "إنشاء الشركة وبدء العمل"}
                </Button>
              </div>
            </>
          )}
          {step !== 3 && <ErrorBox message={error} />}
        </form>
      </Card>
    </div>
  );
}
