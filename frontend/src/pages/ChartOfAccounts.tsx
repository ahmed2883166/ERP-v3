import { useMemo, useState } from "react";
import { apiGet, companyIdOf, type Account } from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad } from "../components/ui";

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
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState("");
  const accounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    [companyId],
  );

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
