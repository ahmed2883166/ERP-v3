import { useState } from "react";
import { apiGet, apiPatch, companyIdOf, type Branch, type Company } from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad } from "../components/ui";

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
