import { useEffect, useState, type FormEvent } from "react";
import {
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  apiUploadForm,
  companyIdOf,
  type Activity,
  type Branch,
  type Company,
  type CompanySetupResult,
  type EligibleManager,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { DataTable, type DataTableColumn, Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad } from "../components/ui";
import { Button } from "../components/Button";
import { useCompanyHeader } from "../components/PrintPreview";
import { EmptyState } from "../components/EmptyState";

/**
 * قوائم الاحتياط للنموذج: تُستخدم فقط إن لم يرجع الخادم قائمة (شبكة/صلاحية).
 * المصدر الحقيقي هو `/api/core/currencies/` و`/api/countries/options/`:
 * البلد يظهر هناك إذا كان متاحًا وله حزمة ضرائب ومرتبات، فلا تكتب الشاشة
 * قائمة بلدانها بنفسها.
 */
const CURRENCY_FALLBACK = [
  { code: "EGP", label: "جنيه مصري (EGP)" },
  { code: "SAR", label: "ريال سعودي (SAR)" },
  { code: "AED", label: "درهم إماراتي (AED)" },
  { code: "USD", label: "دولار أمريكي (USD)" },
  { code: "EUR", label: "يورو (EUR)" },
  { code: "KWD", label: "دينار كويتي (KWD)" },
];

const COUNTRY_FALLBACK = [
  { code: "EG", label: "مصر" },
  { code: "SA", label: "السعودية" },
];

/** خيار بلد كما يرجعه الخادم (countries.CountryOptionSerializer). */
type CountryOption = { code: string; name_ar: string; name_en?: string; currency_code?: string };
/** خيار عملة كما يرجعه الخادم (core.CurrencySerializer). */
type CurrencyOption = { code: string; name_ar: string };

/** شهور بداية السنة المالية — يناير افتراضيًا، ويوليو لسنة ١/٧–٣٠/٦. */
const FISCAL_START_MONTHS = [
  { value: 1, label: "يناير (١/١ – ٣١/١٢)" },
  { value: 2, label: "فبراير" },
  { value: 3, label: "مارس" },
  { value: 4, label: "أبريل" },
  { value: 5, label: "مايو" },
  { value: 6, label: "يونيو" },
  { value: 7, label: "يوليو (١/٧ – ٣٠/٦)" },
  { value: 8, label: "أغسطس" },
  { value: 9, label: "سبتمبر" },
  { value: 10, label: "أكتوبر" },
  { value: 11, label: "نوفمبر" },
  { value: 12, label: "ديسمبر" },
];

const COUNTRY_LABELS: Record<string, string> = Object.fromEntries(
  COUNTRY_FALLBACK.map((c) => [c.code, c.label]),
);
const CURRENCY_LABELS: Record<string, string> = Object.fromEntries(
  CURRENCY_FALLBACK.map((c) => [c.code, c.label.replace(/\s*\([A-Z]{3}\)$/, "")]),
);

/** اسم البلد بالعربية بدل الكود — «مصر» لا «EG». */
function countryLabel(code?: string | null): string {
  if (!code) return "—";
  return COUNTRY_LABELS[code] ?? code;
}

/** اسم العملة بالعربية بدل الكود — «جنيه مصري» لا «EGP». */
function currencyLabel(code?: string | null): string {
  if (!code) return "—";
  return CURRENCY_LABELS[code] ?? code;
}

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
  // شهر بداية السنة المالية: تُبنى به السنة الأولى للشركة وفتراتها، فلا
  // تُزرع سنة ميلادية تتعارض مع سنة ١/٧–٣٠/٦ يريدها العميل.
  const [fiscalYearStartMonth, setFiscalYearStartMonth] = useState(1);
  const [selected, setSelected] = useState<string[]>([]);
  const [managerMode, setManagerMode] = useState<"new" | "existing">("new");
  const [managerUsername, setManagerUsername] = useState("");
  const [managerPassword, setManagerPassword] = useState("");
  const [managerFirstName, setManagerFirstName] = useState("");
  const [managerUserId, setManagerUserId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const activities = useLoad<Activity[]>(() => apiGet<Activity[]>("/modules/activities/"), [], "/modules/activities/");
  // البلدان من الخادم: متاح + له حزمة قواعد. والعملات من جدول العملات.
  const countryOptions = useLoad<CountryOption[]>(
    () => apiGet<CountryOption[]>("/countries/options/"),
    [],
    "/countries/options/",
  );
  const currencyOptions = useLoad<CurrencyOption[]>(
    () => apiGet<CurrencyOption[]>("/core/currencies/"),
    [],
    "/core/currencies/",
  );
  const countries =
    countryOptions.data && countryOptions.data.length > 0
      ? countryOptions.data.map((c) => ({ code: c.code, label: c.name_ar }))
      : COUNTRY_FALLBACK;
  const currencies =
    currencyOptions.data && currencyOptions.data.length > 0
      ? currencyOptions.data.map((c) => ({ code: c.code, label: `${c.name_ar} (${c.code})` }))
      : CURRENCY_FALLBACK;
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
        fiscal_year_start_month: fiscalYearStartMonth,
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
        بلد الشركة يحدد حزمة الضرائب والتأمينات في المرتبات، ولا يتغيّر بعد أول قيد مرحّل.
      </p>
      <label className="field">
        <span>شهر بداية السنة المالية *</span>
        <select
          value={fiscalYearStartMonth}
          onChange={(e) => setFiscalYearStartMonth(Number(e.target.value))}
        >
          {FISCAL_START_MONTHS.map((m) => (
            <option key={m.value} value={m.value}>
              {m.label}
            </option>
          ))}
        </select>
      </label>
      <p className="muted small">
        أول سنة مالية تُبنى على الشهر ده وتغطي تاريخ الإنشاء (اختيار يوليو في ديسمبر ⇒ ١/٧ من
        نفس السنة – ٣٠/٦ من السنة اللي بعدها). باقي السنوات تتضاف وتتعدّل من شاشة «السنوات المالية».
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
                <span>{a.name_ar}</span>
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
        <Button variant="primary" type="submit" disabled={busy || !name.trim() || !managerReady}>
          {busy ? "جارٍ الإنشاء…" : "إنشاء الشركة كاملة"}
        </Button>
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
  const { hasPerm, hasCompanyPerm } = usePermissions();
  const canEditCompany = Boolean(user?.is_superuser) || (hasPerm("core:manage") && hasCompanyPerm("core:manage"));
  const companyId = companyIdOf(user);
  const companies = useLoad<Company[]>(() => apiGet<Company[]>("/core/companies/"), [], "/core/companies/");
  const branches = useLoad<Branch[]>(
    () => apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  // خطأ «طريقة التقييم» منفصل عن خطأ بقية الإعدادات: كل كارت يعرض خطأه مرة
  // واحدة، بدل ما تظهر رسالة واحدة في كارتين معًا.
  const [costError, setCostError] = useState<string | null>(null);
  const [showNewCompany, setShowNewCompany] = useState(false);
  const [created, setCreated] = useState<CompanySetupResult | null>(null);
  const current = (companies.data ?? []).find((c) => c.id === companyId);
  const toggleInvoiceApproval = async (required: boolean) => {
    if (!current || !canEditCompany) return;
    setSaving(true);
    setSaveError(null);
    try {
      await apiPatch(`/core/companies/${current.id}/`, { sales_invoice_approval_required: required });
      companies.setData(
        (companies.data ?? []).map((c) =>
          c.id === current.id ? { ...c, sales_invoice_approval_required: required } : c,
        ),
      );
    } catch (e) {
      setSaveError(e instanceof Error ? e.message : "تعذر حفظ الإعداد.");
    } finally {
      setSaving(false);
    }
  };
  const toggleSelfApproval = async (prevent: boolean) => {
    if (!current || !canEditCompany) return;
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
  // بند ٨٧: إلزام مركز التكلفة إعداد شركة. مطفّي افتراضيًا، ولا يمنع حفظ أي
  // مستند ما دام موقوفًا.
  const toggleRequireCostCenter = async (require: boolean) => {
    if (!current || !canEditCompany) return;
    setSaving(true);
    setSaveError(null);
    try {
      await apiPatch(`/core/companies/${current.id}/`, { require_cost_center_on_expense: require });
      companies.setData(
        (companies.data ?? []).map((c) =>
          c.id === current.id ? { ...c, require_cost_center_on_expense: require } : c,
        ),
      );
    } catch (e) {
      setSaveError(e instanceof Error ? e.message : "تعذر حفظ الإعداد.");
    } finally {
      setSaving(false);
    }
  };
  // مفتاح ترحيل الشيكات المؤجلة يظهر لمدير الشركة ويُحفظ عبر PATCH.
  const togglePostDatedCheques = async (enabled: boolean) => {
    if (!current || !canEditCompany) return;
    setSaving(true);
    setSaveError(null);
    try {
      await apiPatch(`/core/companies/${current.id}/`, { post_dated_cheques_enabled: enabled });
      companies.setData(
        (companies.data ?? []).map((c) =>
          c.id === current.id ? { ...c, post_dated_cheques_enabled: enabled } : c,
        ),
      );
    } catch (e) {
      setSaveError(e instanceof Error ? e.message : "تعذر حفظ الإعداد.");
    } finally {
      setSaving(false);
    }
  };
  // طريقة التقييم الافتراضية للشركة: الحقل كان في الموديل والـserializer وبلا
  // شاشة، فما كانش في سبيل لتغييره غير صنف صنف. الرفض (أصناف وارثة لها مخزون
  // قائم) يجي من الـserializer بنصه العربي ويُعرض كما هو في `saveError`.
  const changeDefaultCostMethod = async (value: string) => {
    if (!current || !canEditCompany) return;
    setSaving(true);
    setCostError(null);
    try {
      await apiPatch(`/core/companies/${current.id}/`, { default_cost_method: value });
      companies.setData(
        (companies.data ?? []).map((c) =>
          c.id === current.id ? { ...c, default_cost_method: value } : c,
        ),
      );
    } catch (e) {
      setCostError(e instanceof Error ? e.message : "تعذر حفظ طريقة التقييم.");
    } finally {
      setSaving(false);
    }
  };
  // بيانات الشركة التي تظهر في ترويسة كل مطبوع + شعارها. الشعار يُرفع من
  // مسار الشركة نفسه (POST core/companies/<id>/logo/، الحقل file) ويُقرأ
  // في الطباعة من الخادم base64 — فلا رابط عام ولا صلاحية ملف إضافية.
  const [brand, setBrand] = useState({ name: "", tax_number: "", phone: "", email: "", address: "" });
  const [brandError, setBrandError] = useState<string | null>(null);
  const [brandSaving, setBrandSaving] = useState(false);
  const [logoBusy, setLogoBusy] = useState(false);
  // معاينة الشعار من نفس مصدر الطباعة (ترويسة الشركة base64) لا من رابط
  // /media/ — فما يراه المستخدم هنا هو ما يُطبع حرفيًا.
  const [logoPreview, setLogoPreview] = useState<string>("");
  const printHeader = useCompanyHeader(true);
  useEffect(() => {
    setLogoPreview(printHeader?.logo ?? "");
  }, [printHeader?.logo]);
  useEffect(() => {
    if (!current) return;
    setBrand({
      name: current.name ?? "",
      tax_number: current.tax_number ?? "",
      phone: current.phone ?? "",
      email: current.email ?? "",
      address: current.address ?? "",
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [current?.id]);

  const saveBrand = async () => {
    if (!current || !canEditCompany) return;
    setBrandSaving(true);
    setBrandError(null);
    try {
      const updated = await apiPatch<Company>(`/core/companies/${current.id}/`, {
        name: brand.name.trim(),
        tax_number: brand.tax_number.trim(),
        phone: brand.phone.trim(),
        email: brand.email.trim(),
        address: brand.address.trim(),
      });
      companies.setData((prev) => (prev ?? []).map((c) => (c.id === current.id ? { ...c, ...updated } : c)));
    } catch (e) {
      setBrandError(e instanceof Error ? e.message : "تعذر حفظ بيانات الشركة.");
    } finally {
      setBrandSaving(false);
    }
  };

  const uploadLogo = async (file: File) => {
    if (!current || !canEditCompany) return;
    setLogoBusy(true);
    setBrandError(null);
    try {
      const form = new FormData();
      form.append("file", file);
      const result = await apiUploadForm<{ logo: string | null }>(`/core/companies/${current.id}/logo/`, form);
      companies.setData((prev) => (prev ?? []).map((c) => (c.id === current.id ? { ...c, logo: result.logo ?? "" } : c)));
      // المعاينة تُقرأ من ترويسة الطباعة بعد الرفع مباشرة.
      const header = await apiGet<{ logo?: string }>(`/printing/company-header/?company=${current.id}`);
      setLogoPreview(header.logo ?? "");
    } catch (e) {
      setBrandError(e instanceof Error ? e.message : "تعذر رفع الشعار.");
    } finally {
      setLogoBusy(false);
    }
  };

  const clearLogo = async () => {
    if (!current || !canEditCompany) return;
    setLogoBusy(true);
    setBrandError(null);
    try {
      await apiDelete(`/core/companies/${current.id}/logo/`);
      companies.setData((prev) => (prev ?? []).map((c) => (c.id === current.id ? { ...c, logo: "" } : c)));
      setLogoPreview("");
    } catch (e) {
      setBrandError(e instanceof Error ? e.message : "تعذر مسح الشعار.");
    } finally {
      setLogoBusy(false);
    }
  };

  const canManageAllBranches = hasPerm("core:branch_all");
  const canCreateBranch = canManageAllBranches && hasPerm("core:create");
  const canEditBranch = canManageAllBranches && hasPerm("core:edit");
  const [branchForm, setBranchForm] = useState<{ id: number; name: string; phone: string; address: string }>({
    id: 0,
    name: "",
    phone: "",
    address: "",
  });
  const [branchError, setBranchError] = useState<string | null>(null);
  const [branchSaving, setBranchSaving] = useState(false);

  const saveBranch = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId || (branchForm.id ? !canEditBranch : !canCreateBranch)) return;
    if (!branchForm.name.trim()) {
      setBranchError("اسم الفرع مطلوب.");
      return;
    }
    setBranchSaving(true);
    setBranchError(null);
    try {
      const body = {
        company: companyId,
        name: branchForm.name.trim(),
        phone: branchForm.phone.trim(),
        address: branchForm.address.trim(),
      };
      if (branchForm.id) await apiPatch(`/core/branches/${branchForm.id}/`, body);
      else await apiPost("/core/branches/", body);
      branches.setData(await apiGet<Branch[]>(`/core/branches/?company=${companyId}`));
      setBranchForm({ id: 0, name: "", phone: "", address: "" });
    } catch (err) {
      setBranchError(err instanceof Error ? err.message : "تعذّر حفظ الفرع.");
    } finally {
      setBranchSaving(false);
    }
  };

  const loading = companies.loading || branches.loading;
  const error = companies.error ?? branches.error;
  // قاعدة العرض: عمود كل خلاياه فارغة لا يُعرض، فلا يمتلئ الجدول بشرطات.
  const hasAny = (values: (string | null | undefined)[]) =>
    values.some((v) => (v ?? "").trim() !== "");
  const companyRows = companies.data ?? [];
  const branchRows = branches.data ?? [];
  const showCompanyTax = hasAny(companyRows.map((c) => c.tax_number));
  const showCompanyPhone = hasAny(companyRows.map((c) => c.phone));
  const showCompanyEmail = hasAny(companyRows.map((c) => c.email));
  const showCompanyAddress = hasAny(companyRows.map((c) => c.address));
  const showBranchPhone = hasAny(branchRows.map((b) => b.phone));
  const showBranchAddress = hasAny(branchRows.map((b) => b.address));

  // نفس أعمدة الجدولين وبنفس الترتيب، مع إخفاء حقول الإعدادات غير المفعّلة.
  type CompanyRow = (typeof companyRows)[number];
  type BranchRow = (typeof branchRows)[number];
  const companyColumns: DataTableColumn<CompanyRow>[] = [
    {
      key: "name",
      header: "الشركة",
      emphasis: "name",
      render: (c) => `${c.name}${c.id === companyId ? " (الحالية)" : ""}`,
    },
    ...(showCompanyTax
      ? [
          {
            key: "tax_number",
            header: "الرقم الضريبي",
            width: "8rem",
            render: (c: CompanyRow) => c.tax_number || "—",
          },
        ]
      : []),
    ...(showCompanyPhone
      ? [
          {
            key: "phone",
            header: "الهاتف",
            width: "8rem",
            render: (c: CompanyRow) => c.phone || "—",
          },
        ]
      : []),
    ...(showCompanyEmail
      ? [
          {
            key: "email",
            header: "البريد",
            width: "10rem",
            render: (c: CompanyRow) => c.email || "—",
          },
        ]
      : []),
    {
      key: "currency_code",
      header: "العملة",
      width: "7rem",
      render: (c) => currencyLabel(c.currency_code),
    },
    { key: "country", header: "الدولة", width: "7rem", render: (c) => countryLabel(c.country) },
    ...(showCompanyAddress
      ? [
          {
            key: "address",
            header: "العنوان",
            text: true,
            render: (c: CompanyRow) => c.address || "—",
          },
        ]
      : []),
  ];
  const branchColumns: DataTableColumn<BranchRow>[] = [
    { key: "name", header: "الفرع", text: true, render: (b) => b.name },
    {
      key: "is_main",
      header: "النوع",
      width: "7rem",
      render: (b) => (
        <StatusBadge tone={b.is_main ? "blue" : "grey"}>{b.is_main ? "رئيسي" : "فرع"}</StatusBadge>
      ),
    },
    ...(showBranchPhone
      ? [
          {
            key: "phone",
            header: "الهاتف",
            width: "8rem",
            render: (b: BranchRow) => b.phone || "—",
          },
        ]
      : []),
    ...(showBranchAddress
      ? [
          {
            key: "address",
            header: "العنوان",
            text: true,
            render: (b: BranchRow) => b.address || "—",
          },
        ]
      : []),
    ...(canEditBranch
      ? [
          {
            key: "actions",
            header: "إجراءات",
            render: (b: BranchRow) => (
              <Button
                variant="outline-secondary"
                size="sm"
                type="button"
                onClick={() =>
                  setBranchForm({
                    id: b.id,
                    name: b.name ?? "",
                    phone: b.phone ?? "",
                    address: b.address ?? "",
                  })
                }
              >
                تعديل
              </Button>
            ),
          },
        ]
      : []),
  ];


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
                  <div className="form-actions">
                    <Button variant="outline-secondary" type="button" onClick={() => setCreated(null)}
                    >
                      إضافة شركة أخرى
                    </Button>
                  </div>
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
                  <div className="form-actions">
                    <Button variant="primary" type="button" onClick={() => setShowNewCompany(true)}
                    >
                      + شركة جديدة
                    </Button>
                  </div>
                </>
              )}
            </Card>
          ) : null}
          <Card title={`الشركات (${(companies.data ?? []).length})`}>
            {(companies.data ?? []).length === 0 ? (
              <EmptyState title="لا توجد شركات." />
            ) : (
              <DataTable columns={companyColumns} rows={companyRows} rowKey={(c) => c.id} />
            )}
          </Card>
          {current ? (
            <>
            <Card title="بيانات الشركة في المطبوعات">
              <p className="muted">
                تُطبع في ترويسة كل مستند وتقرير: اسم الشركة والشعار والرقم الضريبي والهاتف والعنوان
                والفرع والفترة. غياب الشعار لا يمنع الطباعة.
              </p>
              <div className="form-grid">
                <label className="field">
                  <span>اسم الشركة</span>
                  <input
                    value={brand.name}
                    disabled={!canEditCompany || brandSaving}
                    onChange={(e) => setBrand({ ...brand, name: e.target.value })}
                  />
                </label>
                <label className="field">
                  <span>الرقم الضريبي</span>
                  <input
                    value={brand.tax_number}
                    disabled={!canEditCompany || brandSaving}
                    onChange={(e) => setBrand({ ...brand, tax_number: e.target.value })}
                  />
                </label>
                <label className="field">
                  <span>الهاتف</span>
                  <input
                    value={brand.phone}
                    disabled={!canEditCompany || brandSaving}
                    onChange={(e) => setBrand({ ...brand, phone: e.target.value })}
                  />
                </label>
                <label className="field">
                  <span>البريد الإلكتروني</span>
                  <input
                    value={brand.email}
                    disabled={!canEditCompany || brandSaving}
                    onChange={(e) => setBrand({ ...brand, email: e.target.value })}
                  />
                </label>
                <label className="field" style={{ gridColumn: "1 / -1" }}>
                  <span>العنوان</span>
                  <input
                    value={brand.address}
                    disabled={!canEditCompany || brandSaving}
                    onChange={(e) => setBrand({ ...brand, address: e.target.value })}
                  />
                </label>
              </div>
              <div className="logo-field">
                {logoPreview ? (
                  <img className="logo-preview" src={logoPreview} alt={`شعار ${current.name}`} />
                ) : (
                  <span className="muted">لا يوجد شعار بعد — الطباعة تعمل بدونه.</span>
                )}
                <div className="form-actions">
                  <label className="btn btn-outline-secondary">
                    رفع شعار
                    <input
                      type="file"
                      accept="image/png,image/jpeg,image/webp"
                      hidden
                      disabled={!canEditCompany || logoBusy}
                      onChange={(e) => {
                        const file = e.target.files?.[0];
                        if (file) void uploadLogo(file);
                        e.target.value = "";
                      }}
                    />
                  </label>
                  {logoPreview && (
                    <Button type="button" variant="outline-secondary" disabled={logoBusy} onClick={() => void clearLogo()}>
                      مسح الشعار
                    </Button>
                  )}
                </div>
              </div>
              <p className="muted small">PNG أو JPG أو WEBP، بحد أقصى 1 ميجابايت.</p>
              <ErrorBox message={brandError} />
              <div className="form-actions">
                <Button variant="primary" type="button" disabled={!canEditCompany || brandSaving} onClick={() => void saveBrand()}>
                  حفظ بيانات الشركة
                </Button>
              </div>
            </Card>
            <Card title="إعدادات الاعتماد">
              {canEditCompany ? (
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
                  <label style={{ marginTop: "0.75rem" }}>
                    <input
                      type="checkbox"
                      checked={current.sales_invoice_approval_required === true}
                      disabled={saving}
                      onChange={(e) => void toggleInvoiceApproval(e.target.checked)}
                    />{" "}
                    فاتورة البيع تحتاج إرسال واعتماد قبل الترحيل
                  </label>
                  <p className="muted">
                    {current.sales_invoice_approval_required === true
                      ? "مفعّل: الفاتورة تمشي مسودة ← إرسال للاعتماد ← اعتماد ← ترحيل."
                      : "موقوف (الافتراضي): مسودة ← ترحيل مباشرة — بدون خطوة اعتماد."}
                  </p>
                  <label style={{ marginTop: "0.75rem" }}>
                    <input
                      type="checkbox"
                      checked={current.require_cost_center_on_expense === true}
                      disabled={saving}
                      onChange={(e) => void toggleRequireCostCenter(e.target.checked)}
                    />{" "}
                    إلزام مركز التكلفة على مستندات المصروف
                  </label>
                  <p className="muted">
                    {current.require_cost_center_on_expense === true
                      ? "مفعّل: مستندات المصروف (المصروف المباشر، النثريات، تسوية العهد) ترفض الحفظ بلا مركز تكلفة، ويُورَّث مركز المشروع إن لم يُختر مركز."
                      : "موقوف (الافتراضي): مركز التكلفة اختياري ولا يمنع الحفظ — وجود مراكز نشطة وحده لا يُلزم بشيء."}
                  </p>
                  <label style={{ marginTop: "0.75rem" }}>
                    <input
                      type="checkbox"
                      checked={current.post_dated_cheques_enabled === true}
                      disabled={saving}
                      onChange={(e) => void togglePostDatedCheques(e.target.checked)}
                    />{" "}
                    ترحيل الشيكات المؤجلة عند الإصدار/الاستلام
                  </label>
                  <p className="muted">
                    {current.post_dated_cheques_enabled === true
                      ? "مفعّل: الشيك الصادر المؤجل يُرحَّل عند الإصدار (مدين المورّد / دائن ٢١٠٥ «شيكات صادرة مستحقة»)، والشيك الوارد المؤجل يُرحَّل عند الاستلام (مدين أوراق قبض / دائن العميل) فتخرج الذمة من حساب العميل حتى التحصيل."
                      : "موقوف: الشيك المؤجل يُسجّل بلا قيد — الوارد تبقى ذمته على العميل (لا أوراق قبض) والصادر تبقى ذمة المورّد — والقيد عند التحصيل/الصرف فقط. شاشة الشيكات تُظهر تحذيرًا صريحًا على كل شيك مؤجل بلا قيد."}
                  </p>
                  <p className="muted">
                    لا أثر رجعي: الشيكات المسجلة قبل التفعيل لا تتغير، والقيد يُكتب للشيك الجديد وحده.
                  </p>
                  {saveError ? <ErrorBox message={saveError} /> : null}
                </>
              ) : (
                <p className="muted">
                  منع اعتماد المنشئ لمستنده:{" "}
                  <strong>{current.prevent_self_approval ?? true ? "مفعّل" : "موقوف"}</strong>
                  {" — "}
                  يغيّره مدير الشركة لشركته من هذه الصفحة.
                </p>
              )}
            </Card>
            <Card title="تقييم المخزون">
              <label className="field">
                <span>طريقة تقييم المخزون الافتراضية</span>
                <select
                  value={current.default_cost_method ?? "FIFO"}
                  disabled={!canEditCompany || saving}
                  onChange={(e) => void changeDefaultCostMethod(e.target.value)}
                >
                  <option value="FIFO">الوارد أولًا يُصرف أولًا (FIFO)</option>
                  <option value="AVG">المتوسط المرجح المتحرك</option>
                  <option value="STD">التكلفة المعيارية</option>
                </select>
              </label>
              <p className="muted">
                تُطبَّق على كل صنف بلا طريقة خاصة به لحظة كل حركة مخزون. الصنف الذي
                له طريقة صريحة لا يتأثر بهذا الاختيار.
              </p>
              <p className="muted">
                لا تُغيَّر وأمامها أصناف بلا طريقة خاصة لها مخزون قائم: دفتر مخزونها
                بُني بالطريقة الحالية وقيمته هي رصيد ١٢٠٠ — اضبط طريقة الصنف صراحةً
                أو صفّر مخزونه أولًا.
              </p>
              {costError ? <ErrorBox message={costError} /> : null}
            </Card>
            </>
          ) : null}
          <Card title={`الفروع (${(branches.data ?? []).length})`}>
            {(branchForm.id ? canEditBranch : canCreateBranch) && (
              <form className="form-grid" onSubmit={saveBranch} style={{ marginBottom: "0.75rem" }}>
                <label className="field">
                  <span>اسم الفرع *</span>
                  <input value={branchForm.name} onChange={(e) => setBranchForm({ ...branchForm, name: e.target.value })} required />
                </label>
                <label className="field">
                  <span>الهاتف</span>
                  <input value={branchForm.phone} onChange={(e) => setBranchForm({ ...branchForm, phone: e.target.value })} />
                </label>
                <label className="field">
                  <span>العنوان</span>
                  <input value={branchForm.address} onChange={(e) => setBranchForm({ ...branchForm, address: e.target.value })} />
                </label>
                <div className="form-actions">
                  <Button variant="primary" type="submit" disabled={branchSaving}>
                    {branchSaving ? "جارٍ الحفظ…" : branchForm.id ? "حفظ تعديل الفرع" : "+ إضافة فرع"}
                  </Button>
                  {branchForm.id ? (
                    <Button variant="outline-secondary" type="button" onClick={() => setBranchForm({ id: 0, name: "", phone: "", address: "" })}
                    >
                      إلغاء التعديل
                    </Button>
                  ) : null}
                </div>
                <ErrorBox message={branchError} />
              </form>
            )}
            {(branches.data ?? []).length === 0 ? (
              <EmptyState title="لا توجد فروع للشركة الحالية." />
            ) : (
              <DataTable columns={branchColumns} rows={branchRows} rowKey={(b) => b.id} />
            )}
          </Card>
        </>
      )}
    </div>
  );
}
