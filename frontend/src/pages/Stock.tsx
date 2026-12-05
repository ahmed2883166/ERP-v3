import { useState } from "react";
import { apiGet, companyIdOf, type Branch, type Product, type StockRow } from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, Loading, PageHeader, StockStatusBadge, useLoad } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { InventoryNrvPanel } from "./InventoryNrv";

// صف المخزون مع المخزن (الحقول تأتي من retail/serializers — بلا تعديل على api.ts المركزي).
type StockRowWithWarehouse = StockRow & {
  warehouse?: number | null;
  warehouse_name?: string | null;
  warehouse_is_transit?: boolean;
  in_transit?: boolean;
};

export default function StockPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [branch, setBranch] = useState("");
  const [warehouse, setWarehouse] = useState("");
  const [lowOnly, setLowOnly] = useState(false);
  const [inTransitOnly, setInTransitOnly] = useState(false);
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);

  const branches = useLoad<Branch[]>(
    () => apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  const warehouses = useLoad<{ id: number; name: string; code: string; branch: number }[]>(
    () => apiGet<{ id: number; name: string; code: string; branch: number }[]>(
      `/warehouses/warehouses/?company=${companyId}${branch ? `&branch=${branch}` : ""}`,
    ),
    [companyId, branch],
  );
  const stock = useLoad<StockRowWithWarehouse[]>(
    () => {
      const q = new URLSearchParams({ company: String(companyId ?? "") });
      if (branch) q.set("branch", branch);
      if (warehouse) q.set("warehouse", warehouse);
      if (lowOnly) q.set("low_stock", "1");
      if (inTransitOnly) q.set("in_transit", "1");
      if (debouncedSearch) q.set("search", debouncedSearch);
      return apiGet<StockRowWithWarehouse[]>(`/retail/stock/?${q.toString()}`);
    },
    [companyId, branch, warehouse, lowOnly, inTransitOnly, debouncedSearch],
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

  return (
    <div>
      <PageHeader title="المخزون" subtitle="أرصدة المنتجات حسب الفرع والمخزن" />
      <Card title="تصفية">
        <div className="form-grid">
          <label className="field">
            <span>الفرع</span>
            <select
              value={branch}
              onChange={(e) => {
                setBranch(e.target.value);
                setWarehouse("");
              }}
            >
              <option value="">— كل الفروع —</option>
              {(branches.data ?? []).map((b) => (
                <option key={b.id} value={String(b.id)}>
                  {b.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>المخزن</span>
            <select value={warehouse} onChange={(e) => setWarehouse(e.target.value)}>
              <option value="">— كل المخازن —</option>
              {(warehouses.data ?? []).map((w) => (
                <option key={w.id} value={String(w.id)}>
                  {w.code} — {w.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>في الطريق فقط (تحويلات مشحونة لم تُستلم)</span>
            <input
              type="checkbox"
              checked={inTransitOnly}
              onChange={(e) => setInTransitOnly(e.target.checked)}
            />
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
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث باسم المنتج…"
          count={(stock.data ?? []).length}
          onClear={() => setSearch("")}
        />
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
                  <th>المخزن</th>
                  <th>الكمية</th>
                  <th>حد إعادة الطلب</th>
                  <th>الحالة</th>
                </tr>
              </thead>
              <tbody>
                {(stock.data ?? []).map((r, i) => {
                  const rl = reorderOf(r.product);
                  return (
                    <tr key={`${r.product ?? r.product_name}-${r.warehouse ?? "na"}-${i}`}>
                      <td>{r.product_name}</td>
                      <td>{r.branch_name ?? "—"}</td>
                      <td>
                        {r.warehouse_name ?? "—"}
                        {r.in_transit ? " (في الطريق)" : ""}
                      </td>
                      <td>{r.quantity}</td>
                      <td>{rl != null ? rl : "—"}</td>
                      <td>
                        <StockStatusBadge quantity={Number(r.quantity)} reorderLevel={rl} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <InventoryNrvPanel />
    </div>
  );
}
