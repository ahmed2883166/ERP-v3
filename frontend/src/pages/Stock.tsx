import { useState } from "react";
import { apiGet, companyIdOf, type Branch, type Product, type StockRow } from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";

export default function StockPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [branch, setBranch] = useState("");
  const [lowOnly, setLowOnly] = useState(false);

  const branches = useLoad<Branch[]>(
    () => apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  const stock = useLoad<StockRow[]>(
    () =>
      apiGet<StockRow[]>(
        `/retail/stock/?company=${companyId}${branch ? `&branch=${branch}` : ""}${lowOnly ? "&low_stock=1" : ""}`,
      ),
    [companyId, branch, lowOnly],
  );
  // reorder_level lives on the product, not on the stock row — join client-side.
  const products = useLoad<Product[]>(
    () => apiGet<Product[]>(`/retail/products/?company=${companyId}`),
    [companyId],
  );
  const reorderOf = (productId?: number): number | null => {
    if (productId == null) return null;
    const p = (products.data ?? []).find((x) => x.id === productId);
    return p?.reorder_level != null ? Number(p.reorder_level) : null;
  };
  const isLow = (r: StockRow): boolean => {
    const rl = reorderOf(r.product);
    return rl != null && rl > 0 && Number(r.quantity) <= rl;
  };

  return (
    <div>
      <PageHeader title="المخزون" subtitle="أرصدة المنتجات حسب الفرع" />
      <Card title="تصفية">
        <div className="form-grid">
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
          <label className="field">
            <span>منخفض فقط</span>
            <input
              type="checkbox"
              checked={lowOnly}
              onChange={(e) => setLowOnly(e.target.checked)}
            />
          </label>
        </div>
      </Card>
      <Card title="أرصدة المخزون">
        {stock.loading ? (
          <Loading />
        ) : stock.error ? (
          <ErrorBox message={stock.error} />
        ) : (stock.data ?? []).length === 0 ? (
          <p className="muted">{lowOnly ? "لا توجد أصناف منخفضة." : "لا توجد أرصدة مخزون."}</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>المنتج</th>
                  <th>الفرع</th>
                  <th>الكمية</th>
                  <th>حد إعادة الطلب</th>
                  <th>الحالة</th>
                </tr>
              </thead>
              <tbody>
                {(stock.data ?? []).map((r, i) => {
                  const rl = reorderOf(r.product);
                  const low = isLow(r);
                  return (
                    <tr key={`${r.product ?? r.product_name}-${i}`}>
                      <td>{r.product_name}</td>
                      <td>{r.branch_name ?? "—"}</td>
                      <td>{r.quantity}</td>
                      <td>{rl != null ? rl : "—"}</td>
                      <td>
                        {low ? (
                          <span className="badge badge-off">منخفض</span>
                        ) : (
                          "—"
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
