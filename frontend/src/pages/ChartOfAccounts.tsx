import { useMemo, useState } from "react";
import { apiGet, apiPatch, companyIdOf, type Account } from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad } from "../components/ui";

type AccountSettings = {
  id: number;
  unbilled_revenue_account: number | null;
  unbilled_receivable_account: number | null;
  transport_cost_account: number | null;
  owner_payable_account: number | null;
  accrued_expense_account: number | null;
  trip_expense_account: number | null;
};

/** الربطات التي تعتمدها عمليات النقل — الحساب يأتي من الدليل لا من الكود. */
const LINK_FIELDS: { key: keyof AccountSettings & string; label: string; kind: string }[] = [
  { key: "unbilled_revenue_account", label: "الإيراد غير المفوتر", kind: "revenue" },
  { key: "unbilled_receivable_account", label: "الذمم غير المفوترة", kind: "asset" },
  { key: "transport_cost_account", label: "تكلفة النقل", kind: "expense" },
  { key: "owner_payable_account", label: "مستحق صاحب العربية", kind: "liability" },
  { key: "accrued_expense_account", label: "المصروفات المستحقة", kind: "liability" },
  { key: "trip_expense_account", label: "مصروفات الرحلات", kind: "expense" },
];

const KIND_LABELS: Record<string, string> = {
  asset: "أصول",
  liability: "خصوم",
  equity: "حقوق ملكية",
  revenue: "إيرادات",
  expense: "مصروفات",
};

/** دليل الحسابات — عرض هرمي بسيط من واجهة /accounting/accounts/ الموجودة. */
export default function ChartOfAccountsPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const { hasPerm } = usePermissions();
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState("");
  const accounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    [companyId],
  );
  const settings = useLoad<AccountSettings>(
    () => apiGet<AccountSettings>(`/accounting/account-settings/?company=${companyId}`),
    [companyId],
  );
  const [links, setLinks] = useState<Record<string, string>>({});
  const [saved, setSaved] = useState("");
  const [saveError, setSaveError] = useState("");
  const linkValue = (key: string) => links[key] ?? String(settings.data?.[key as keyof AccountSettings] ?? "");
  // ربط الحسابات إعداد على مستوى الشركة كلها: الخادم يطلبه بـaccounting:edit
  // (+ مدير على مستوى الشركة)، فلا تعرض الشاشة حقولًا يرفضها.
  const canEditSettings = hasPerm("accounting:edit");
  const saveLinks = async () => {
    setSaved("");
    setSaveError("");
    try {
      const body: Record<string, number | null> = {};
      for (const field of LINK_FIELDS) {
        const value = links[field.key];
        if (value !== undefined) body[field.key] = value === "" ? null : Number(value);
      }
      await apiPatch("/accounting/account-settings/", body);
      settings.setData(await apiGet<AccountSettings>(`/accounting/account-settings/?company=${companyId}`));
      setLinks({});
      setSaved("تم حفظ الربط");
    } catch (e) {
      setSaveError(e instanceof Error ? e.message : "تعذّر حفظ الربط");
    }
  };

  const rows = useMemo(() => {
    const all = accounts.data ?? [];
    const byId = new Map(all.map((a) => [a.id, a]));
    const depthOf = (a: Account): number => {
      let depth = 0;
      let parent = a.parent ? byId.get(a.parent) : undefined;
      while (parent && depth < 10) {
        depth += 1;
        parent = parent.parent ? byId.get(parent.parent) : undefined;
      }
      return depth;
    };
    const needle = query.trim();
    return all
      .filter((a) => !kind || a.kind === kind)
      .filter(
        (a) =>
          !needle ||
          a.code.includes(needle) ||
          a.name_ar.includes(needle) ||
          (a.name_en ?? "").toLowerCase().includes(needle.toLowerCase()),
      )
      .map((a) => ({ account: a, depth: depthOf(a), parent: a.parent ? byId.get(a.parent) : undefined }));
  }, [accounts.data, query, kind]);

  return (
    <div>
      <PageHeader title="دليل الحسابات" subtitle="حسابات الشركة مرتبة بالكود مع الحساب الأب والنوع" />
      <Card title="ربط الحسابات المحاسبية">
        <p className="muted">
          عمليات النقل تعترف بالإيراد عند التسليم: اربط حساب الإيراد غير المفوتر وحساب الذمم غير المفوترة وحساب تكلفة
          النقل. بدون الربط يرفض النظام تسليم البوليصة برسالة تسمّي الحساب الناقص، ولا يُنشأ أي حساب تلقائيًا.
        </p>
        {settings.loading ? (
          <Loading />
        ) : settings.error ? (
          <ErrorBox message={settings.error} />
        ) : (
          <div className="row g-2">
            {LINK_FIELDS.map((field) => (
              <div className="col-md-4" key={field.key}>
                <label className="form-label" htmlFor={`link-${field.key}`}>{field.label}</label>
                <select
                  id={`link-${field.key}`}
                  className="form-select"
                  value={linkValue(field.key)}
                  disabled={!canEditSettings}
                  onChange={(e) => setLinks({ ...links, [field.key]: e.target.value })}
                >
                  <option value="">— غير مربوط —</option>
                  {(accounts.data ?? [])
                    .filter((a) => a.kind === field.kind)
                    .map((a) => (
                      <option key={a.id} value={a.id}>{a.code} — {a.name_ar}</option>
                    ))}
                </select>
              </div>
            ))}
            <div className="col-12">
              <button type="button" className="btn btn-primary" disabled={!canEditSettings} onClick={() => void saveLinks()}>حفظ الربط</button>
              {saved ? <span className="ms-2">{saved}</span> : null}
              {saveError ? <span className="ms-2 text-danger">{saveError}</span> : null}
            </div>
          </div>
        )}
      </Card>
      <Card title={`الحسابات (${rows.length})`}>
        <div className="row g-2 mb-3">
          <div className="col-md-6">
            <label className="form-label" htmlFor="accounts-search">بحث بالكود أو الاسم</label>
            <input
              id="accounts-search"
              className="form-control"
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="مثال: 1200 أو مخزون"
            />
          </div>
          <div className="col-md-4">
            <label className="form-label" htmlFor="accounts-kind">النوع</label>
            <select
              id="accounts-kind"
              className="form-select"
              value={kind}
              onChange={(e) => setKind(e.target.value)}
            >
              <option value="">كل الأنواع</option>
              {Object.entries(KIND_LABELS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </div>
        </div>
        {accounts.loading ? (
          <Loading />
        ) : accounts.error ? (
          <ErrorBox message={accounts.error} />
        ) : rows.length === 0 ? (
          <p className="muted">لا توجد حسابات مطابقة.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr><th>الكود</th><th>الحساب</th><th>النوع</th><th>الحساب الأب</th><th>الحالة</th></tr>
              </thead>
              <tbody>
                {rows.map(({ account: a, depth, parent }) => (
                  <tr key={a.id}>
                    <td>{a.code}</td>
                    <td style={{ paddingInlineStart: `${0.75 + depth * 1.25}rem` }}>{a.name_ar}</td>
                    <td>{KIND_LABELS[a.kind ?? ""] ?? a.kind ?? "—"}</td>
                    <td>{parent ? `${parent.code} — ${parent.name_ar}` : "—"}</td>
                    <td>
                      <StatusBadge tone={a.is_active === false ? "grey" : "green"}>
                        {a.is_active === false ? "غير نشط" : "نشط"}
                      </StatusBadge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
