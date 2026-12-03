import { useState } from "react";
import { apiGet, companyIdOf, type Branch, type StockRow } from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";

export default function StockPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [branch, setBranch] = useState("");

  const branches = useLoad<Branch[]>(
    () => apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  const stock = useLoad<StockRow[]>(
    () =>
      apiGet<StockRow[]>(
        `/retail/stock/?company=${companyId}${branch ? `&branch=${branch}` : ""}`,
      ),
    [companyId, branch],
  );

  return (
    <div>
      <PageHeader title="المخزون" subtitle="أرصدة المنتجات حسب الفرع" />
      <Card title="تصفية">
        <label className="field">
          <span>الفرع</span>
          <select value={branch} onChange={(e) => setBranch(e.target.value)}>
            <option value="">— كل الفروع —</option>
            {(branches.data ?? []).map((b) => (
              <option key={b.id} value={String(b.id)}>
                {b.name}
              </option>
            ))}
          </select>
        </label>
      </Card>
      <Card title="أرصدة المخزون">
        {stock.loading ? (
          <Loading />
        ) : stock.error ? (
          <ErrorBox message={stock.error} />
        ) : (stock.data ?? []).length === 0 ? (
          <p className="muted">لا توجد أرصدة مخزون.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>المنتج</th>
                  <th>الكمية</th>
                </tr>
              </thead>
              <tbody>
                {(stock.data ?? []).map((r, i) => (
                  <tr key={`${r.product ?? r.product_name}-${i}`}>
                    <td>{r.product_name}</td>
                    <td>{r.quantity}</td>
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
