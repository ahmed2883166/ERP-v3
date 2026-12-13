import { useState, type FormEvent } from "react";
import {
  apiGet,
  apiPatch,
  apiPost,
  companyIdOf,
  type Activity,
  type Branch,
  type Company,
  type CompanySetupResult,
  type EligibleManager,
} from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad } from "../components/ui";

/** العملات المعروضة في نموذج الشركة — نفس قائمة الإعداد الأولي. */
const CURRENCIES = [
  { code: "EGP", label: "جنيه مصري (EGP)" },
  { code: "SAR", label: "ريال سعودي (SAR)" },
  { code: "AED", label: "درهم إماراتي (AED)" },
  { code: "USD", label: "دولار أمريكي (USD)" },
  { code: "EUR", label: "يورو (EUR)" },
  { code: "KWD", label: "دينار كويتي (KWD)" },
];

const COUNTRIES = [
  { code: "EG", label: "مصر" },
  { code: "SA", label: "السعودية" },
];

/**
 * نموذج «إضافة شركة جديدة» — يطلب من الخادم الإعداد الكامل في معاملة
 * واحدة (شركة + فرع رئيسي + سنة مالية + دليل حسابات + موديولات + مدير)،
 * فلا تُنشأ شركة يتيمة بلا بنيتها.
 */
function NewCompanyForm({ onCreated }: { onCreated: (result: CompanySetupResult) => void }) {
  const [name, setName] = useState("");
  const [currencyCode, setCurrencyCode] = useState("EGP");
  const [country, setCountry] = useState("EG");
  const [taxNumber, setTaxNumber] = useState("");
  const [phone, setPhone] = useState("");
  const [email, setEmail] = useState("");
  const [address, setAddress] = useState("");
  const [preventSelfApproval, setPreventSelfApproval] = useState(true);
  const [selected, setSelected] = useState<string[]>([]);
  const [managerMode, setManagerMode] = useState<"new" | "existing">("new");
  const [managerUsername, setManagerUsername] = useState("");
  const [managerPassword, setManagerPassword] = useState("");
  const [managerFirstName, setManagerFirstName] = useState("");
  const [managerUserId, setManagerUserId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const activities = useLoad<Activity[]>(() => apiGet<Activity[]>("/modules/activities/"), []);
  const candidates = useLoad<EligibleManager[]>(
    () => apiGet<EligibleManager[]>("/core/companies/eligible-managers/"),
    [],
  );

  const toggleActivity = (code: string) =>
    setSelected((prev) => (prev.includes(code) ? prev.filter((c) => c !== code) : [...prev, code]));

  const managerReady =
    managerMode === "existing"
      ? managerUserId !== ""
      : managerUsername.trim() !== "" && managerPassword !== "";

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const body: Record<string, unknown> = {
        name: name.trim(),
        currency_code: currencyCode,
        country,
        tax_number: taxNumber.trim(),
        phone: phone.trim(),
        email: email.trim(),
        address: address.trim(),
        activities: selected,
        prevent_self_approval: preventSelfApproval,
      };
      if (managerMode === "existing") {
        body.manager = { user_id: Number(managerUserId) };
      } else {
        body.manager_data = {
          username: managerUsername.trim(),
          password: managerPassword,
          first_name: managerFirstName.trim(),
        };
      }
      const result = await apiPost<CompanySetupResult>("/core/companies/create-with-setup/", body);
      onCreated(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر إنشاء الشركة");
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="form-col" onSubmit={submit}>
      <label className="field">
        <span>اسم الشركة *</span>
        <input value={name} onChange={(e) => setName(e.target.value)} required />
      </label>
      <label className="field">
        <span>العملة *</span>
        <select value={currencyCode} onChange={(e) => setCurrencyCode(e.target.value)}>
          {CURRENCIES.map((c) => (
            <option key={c.code} value={c.code}>
              {c.label}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        <span>البلد *</span>
        <select value={country} onChange={(e) => setCountry(e.target.value)}>
          {COUNTRIES.map((c) => (
            <option key={c.code} value={c.code}>
              {c.label}
            </option>
          ))}
        </select>
      </label>
      <p className="muted small">
        بلد الشركة يحدد حزمة الضرائب والتأمينات في المرتبات، ولا يتغيّر بعد أول قيد مرحّل.
      </p>
      <label className="field">
        <span>الرقم الضريبي</span>
        <input value={taxNumber} onChange={(e) => setTaxNumber(e.target.value)} inputMode="numeric" />
      </label>
      <p className="muted small">مصر: 9 أرقام، السعودية: 15 رقمًا.</p>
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

      <label className="checkbox-item">
        <input
          type="checkbox"
          checked={preventSelfApproval}
          onChange={(e) => setPreventSelfApproval(e.target.checked)}
        />
        <span>منع اعتماد المنشئ لمستنده (فصل الأدوار) — مفعّل افتراضيًا</span>
      </label>

      <fieldset className="field">
        <span>مدير الشركة *</span>
        <label className="checkbox-item">
          <input
            type="radio"
            name="manager-mode"
            checked={managerMode === "new"}
            onChange={() => setManagerMode("new")}
          />
          <span>حساب مدير جديد</span>
        </label>
        <label className="checkbox-item">
          <input
            type="radio"
            name="manager-mode"
            checked={managerMode === "existing"}
            onChange={() => setManagerMode("existing")}
          />
          <span>مستخدم موجود بلا شركة</span>
        </label>
      </fieldset>

      {managerMode === "new" ? (
        <>
          <label className="field">
            <span>اسم المستخدم *</span>
            <input value={managerUsername} onChange={(e) => setManagerUsername(e.target.value)} />
          </label>
          <label className="field">
            <span>كلمة المرور *</span>
            <input
              type="password"
              value={managerPassword}
              onChange={(e) => setManagerPassword(e.target.value)}
              autoComplete="new-password"
            />
          </label>
          <label className="field">
            <span>الاسم الأول</span>
            <input value={managerFirstName} onChange={(e) => setManagerFirstName(e.target.value)} />
          </label>
        </>
      ) : candidates.loading ? (
        <Loading />
      ) : candidates.error ? (
        <ErrorBox message={candidates.error} />
      ) : (candidates.data ?? []).length === 0 ? (
        <p className="muted">لا يوجد مستخدم بلا شركة — أنشئ حساب مدير جديد.</p>
      ) : (
        <label className="field">
          <span>المستخدم *</span>
          <select value={managerUserId} onChange={(e) => setManagerUserId(e.target.value)}>
            <option value="">— اختر مستخدمًا —</option>
            {(candidates.data ?? []).map((u) => (
              <option key={u.id} value={u.id}>
                {u.username}
                {u.first_name ? ` — ${u.first_name}` : ""}
              </option>
            ))}
          </select>
        </label>
      )}

      <fieldset className="field">
        <span>الأنشطة</span>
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
        <p className="muted small">
          بدون اختيار نشاط تُفعَّل موديولات النواة فقط، ويمكن تفعيل الأنشطة لاحقًا من صفحة الوحدات.
        </p>
      </fieldset>

      <ErrorBox message={error} />
      <div className="row-between">
        <span className="muted small">
          الإنشاء يبني الشركة كاملة: فرع رئيسي، سنة مالية، دليل حسابات، موديولات، وأدوار.
        </span>
        <button type="submit" className="btn btn-primary" disabled={busy || !name.trim() || !managerReady}>
          {busy ? "جارٍ الإنشاء…" : "إنشاء الشركة كاملة"}
        </button>
      </div>
    </form>
  );
}

/** ملخص ما أُنشئ فعليًا بعد نجاح الإضافة. */
function CreatedSummary({ result }: { result: CompanySetupResult }) {
  return (
    <div>
      <p>
        تم إنشاء الشركة <strong>{result.company.name}</strong> بإعدادها الكامل.
      </p>
      <ul className="muted small">
        {result.branch ? <li>الفرع الرئيسي: {result.branch.name}</li> : null}
        {result.fiscal_year ? (
          <li>
            السنة المالية: {result.fiscal_year.name} ({result.fiscal_year.periods} فترة)
          </li>
        ) : null}
        <li>دليل الحسابات: {result.accounts} حسابًا</li>
        <li>الموديولات المفعّلة: {result.modules.length}</li>
        <li>
          المدير: {result.manager.username} {result.manager.created ? "(حساب جديد)" : "(مستخدم مربوط)"}
        </li>
      </ul>
      {result.warnings.map((w) => (
        <p key={w} className="muted small">
          {w}
        </p>
      ))}
    </div>
  );
}

/** الشركات والفروع — عرض بسيط من واجهتي /core/companies/ و/core/branches/ الموجودتين. */
export default function CompaniesPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const companies = useLoad<Company[]>(() => apiGet<Company[]>("/core/companies/"), []);
  const branches = useLoad<Branch[]>(
    () => apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [showNewCompany, setShowNewCompany] = useState(false);
  const [created, setCreated] = useState<CompanySetupResult | null>(null);
  const current = (companies.data ?? []).find((c) => c.id === companyId);
  const toggleSelfApproval = async (prevent: boolean) => {
    if (!current) return;
    setSaving(true);
    setSaveError(null);
    try {
      await apiPatch(`/core/companies/${current.id}/`, { prevent_self_approval: prevent });
      companies.setData((companies.data ?? []).map((c) => (c.id === current.id ? { ...c, prevent_self_approval: prevent } : c)));
    } catch (e) {
      setSaveError(e instanceof Error ? e.message : "تعذر حفظ الإعداد.");
    } finally {
      setSaving(false);
    }
  };
  const loading = companies.loading || branches.loading;
  const error = companies.error ?? branches.error;

  return (
    <div>
      <PageHeader title="الشركات والفروع" subtitle="بيانات الشركة الحالية وفروعها" />
      {loading ? (
        <Loading />
      ) : error ? (
        <ErrorBox message={error} />
      ) : (
        <>
          {user?.is_superuser ? (
            <Card title="إضافة شركة جديدة">
              {created ? (
                <>
                  <CreatedSummary result={created} />
                  <button
                    type="button"
                    className="btn btn-outline-secondary"
                    onClick={() => setCreated(null)}
                  >
                    إضافة شركة أخرى
                  </button>
                </>
              ) : showNewCompany ? (
                <NewCompanyForm
                  onCreated={(result) => {
                    setCreated(result);
                    setShowNewCompany(false);
                    companies.setData((prev) => [...(prev ?? []), result.company]);
                  }}
                />
              ) : (
                <>
                  <p className="muted">
                    إضافة شركة تنشئها كاملة في خطوة واحدة: فرع رئيسي، سنة مالية وفتراتها، دليل
                    حسابات، موديولات النواة والأنشطة، مدير الشركة وأدواره.
                  </p>
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => setShowNewCompany(true)}
                  >
                    + شركة جديدة
                  </button>
                </>
              )}
            </Card>
          ) : null}
          <Card title={`الشركات (${(companies.data ?? []).length})`}>
            {(companies.data ?? []).length === 0 ? (
              <p className="muted">لا توجد شركات.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr><th>الشركة</th><th>الرقم الضريبي</th><th>الهاتف</th><th>البريد</th><th>العملة</th><th>الدولة</th><th>العنوان</th></tr>
                  </thead>
                  <tbody>
                    {(companies.data ?? []).map((c) => (
                      <tr key={c.id}>
                        <td>{c.name}{c.id === companyId ? " (الحالية)" : ""}</td>
                        <td>{c.tax_number || "—"}</td>
                        <td>{c.phone || "—"}</td>
                        <td>{c.email || "—"}</td>
                        <td>{c.currency_code || "—"}</td>
                        <td>{c.country || "—"}</td>
                        <td>{c.address || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
          {current ? (
            <Card title="إعدادات الاعتماد">
              {user?.is_superuser ? (
                <>
                  <label>
                    <input
                      type="checkbox"
                      checked={current.prevent_self_approval ?? true}
                      disabled={saving}
                      onChange={(e) => void toggleSelfApproval(e.target.checked)}
                    />{" "}
                    منع اعتماد المنشئ لمستنده (فصل الأدوار)
                  </label>
                  <p className="muted">
                    {current.prevent_self_approval ?? true
                      ? "مفعّل: لا يعتمد منشئ المستند مستنده بنفسه، فيلزم مستخدم ثانٍ بصلاحية الاعتماد قبل أول اعتماد."
                      : "موقوف: يستطيع منشئ المستند اعتماده بنفسه — مناسب إن كان المحاسب واحدًا."}
                  </p>
                  {saveError ? <ErrorBox message={saveError} /> : null}
                </>
              ) : (
                <p className="muted">
                  منع اعتماد المنشئ لمستنده:{" "}
                  <strong>{current.prevent_self_approval ?? true ? "مفعّل" : "موقوف"}</strong>
                  {" — "}
                  يغيّره المشرف العام للنظام وحده، ولو غيّره غيره يرفضه الخادم.
                </p>
              )}
            </Card>
          ) : null}
          <Card title={`الفروع (${(branches.data ?? []).length})`}>
            {(branches.data ?? []).length === 0 ? (
              <p className="muted">لا توجد فروع للشركة الحالية.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr><th>الفرع</th><th>النوع</th><th>الهاتف</th><th>العنوان</th></tr>
                  </thead>
                  <tbody>
                    {(branches.data ?? []).map((b) => (
                      <tr key={b.id}>
                        <td>{b.name}</td>
                        <td>
                          <StatusBadge tone={b.is_main ? "blue" : "grey"}>
                            {b.is_main ? "رئيسي" : "فرع"}
                          </StatusBadge>
                        </td>
                        <td>{b.phone || "—"}</td>
                        <td>{b.address || "—"}</td>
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
