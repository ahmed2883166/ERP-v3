import { useState } from "react";
import { apiGet, apiPost, companyIdOf, type Branch, type Product, type StockRow } from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, StockStatusBadge, useLoad } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { InventoryNrvPanel } from "./InventoryNrv";
import { todayISO } from "../dates";
import { DateInput } from "../components/DateInput";

// صف المخزون مع المخزن (الحقول تأتي من retail/serializers — بلا تعديل على api.ts المركزي).
type OpeningStockRow = { id: number; product_name: string; branch: number; branch_name?: string; warehouse_name?: string | null; quantity: string; unit_cost: string; value: string; opening_date: string; status: string; reversal_reason?: string };
type StockRowWithWarehouse = StockRow & {
  warehouse?: number | null;
  warehouse_name?: string | null;
  warehouse_is_transit?: boolean;
  in_transit?: boolean;
  branch_quantity?: number | string;
  low_stock?: boolean;
};

export default function StockPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  // نفس صلاحيات الخادم: إنشاء الرصيد retail:create، وعكسه retail:edit.
  const canCreateOpening = hasPerm("retail:create");
  const canReverseOpening = hasPerm("retail:edit");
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
  const openings = useLoad<OpeningStockRow[]>(() => apiGet<OpeningStockRow[]>(`/retail/opening-stock/?company=${companyId}`), [companyId]);
  const [opForm, setOpForm] = useState({ branch: "", warehouse: "", product: "", quantity: "", unit_cost: "", opening_date: todayISO(), notes: "" });
  const [opError, setOpError] = useState<string | null>(null);
  const submitOpening = async () => {
    setOpError(null);
    // الفراغ كان يُرسل صفرًا/سلسلة فارغة فيرفضه الخادم برسالة بعيدة.
    const qty = Number(opForm.quantity);
    const cost = Number(opForm.unit_cost);
    if (!opForm.branch || !opForm.product) return setOpError("اختر الفرع والمنتج.");
    if (!Number.isFinite(qty) || qty <= 0) return setOpError("الكمية يجب أن تكون أكبر من صفر.");
    if (opForm.unit_cost.trim() === "" || !Number.isFinite(cost) || cost < 0) {
      return setOpError("تكلفة الوحدة مطلوبة ولا تكون سالبة.");
    }
    if (!window.confirm(`فتح رصيد افتتاحي: ${qty} × ${cost}؟ سيُرحَّل قيد مقابل حساب الأرصدة الافتتاحية.`)) return;
    try {
      await apiPost("/retail/opening-stock/", { branch: Number(opForm.branch), warehouse: opForm.warehouse ? Number(opForm.warehouse) : null, product: Number(opForm.product), quantity: opForm.quantity, unit_cost: opForm.unit_cost, opening_date: opForm.opening_date, notes: opForm.notes });
      openings.setData(await apiGet<OpeningStockRow[]>(`/retail/opening-stock/?company=${companyId}`));
      stock.setData(await apiGet<StockRowWithWarehouse[]>(`/retail/stock/?company=${companyId}`));
    } catch (e) { setOpError(e instanceof Error ? e.message : "تعذر إنشاء الرصيد الافتتاحي"); }
  };
  const reverseOpening = async (id: number) => {
    const reason = window.prompt("سبب عكس الرصيد الافتتاحي؟");
    if (!reason) return;
    setOpError(null);
    try {
      await apiPost(`/retail/opening-stock/${id}/reverse/`, { reason });
      openings.setData(await apiGet<OpeningStockRow[]>(`/retail/opening-stock/?company=${companyId}`));
      stock.setData(await apiGet<StockRowWithWarehouse[]>(`/retail/stock/?company=${companyId}`));
    } catch (e) { setOpError(e instanceof Error ? e.message : "تعذر العكس"); }
  };
  const reorderOf = (productId?: number): number | null => {
    if (productId == null) return null;
    const p = (products.data ?? []).find((x) => x.id === productId);
    return p?.reorder_level != null ? Number(p.reorder_level) : null;
  };

  // عمود المخزن يظهر فقط لو صف واحد على الأقل مرتبط بمخزن فعلي
  const showWarehouse = (stock.data ?? []).some((r) => !!r.warehouse_name);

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
                  {showWarehouse && <th>المخزن</th>}
                  <th>كمية المخزن</th>
                  <th>إجمالي الفرع</th>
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
                      {showWarehouse && (
                        <td>
                          {r.warehouse_name}
                          {r.in_transit ? " (في الطريق)" : ""}
                        </td>
                      )}
                      <td>{r.quantity}</td>
                      <td>{r.branch_quantity ?? r.quantity}</td>
                      <td>{rl != null ? rl : "—"}</td>
                      <td>
                        <StockStatusBadge
                          quantity={Number(r.branch_quantity ?? r.quantity)}
                          reorderLevel={rl}
                        />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="رصيد مخزون افتتاحي">
        <p className="muted">يُنشأ الرصيد والحركة وطبقة التكلفة والقيد مقابل حساب الأرصدة الافتتاحية 3100 في معاملة واحدة. لا تعديل أو حذف مباشر — الإلغاء بالعكس الموثق.</p>
        {opError ? <ErrorBox message={opError} /> : null}
        {canCreateOpening && (<>
        <div className="form-grid">
          <label className="field"><span>الفرع</span><select value={opForm.branch} onChange={(e) => setOpForm({ ...opForm, branch: e.target.value, warehouse: "" })}><option value="">— اختر —</option>{(branches.data ?? []).map((b) => <option key={b.id} value={String(b.id)}>{b.name}</option>)}</select></label>
          <label className="field"><span>المخزن (اختياري)</span><select value={opForm.warehouse} onChange={(e) => setOpForm({ ...opForm, warehouse: e.target.value })}><option value="">— الافتراضي —</option>{(warehouses.data ?? []).filter((w) => !opForm.branch || String(w.branch) === opForm.branch).map((w) => <option key={w.id} value={String(w.id)}>{w.code} — {w.name}</option>)}</select></label>
          <label className="field"><span>المنتج</span><select value={opForm.product} onChange={(e) => setOpForm({ ...opForm, product: e.target.value })}><option value="">— اختر —</option>{(products.data ?? []).map((p) => <option key={p.id} value={String(p.id)}>{p.name}</option>)}</select></label>
          <label className="field"><span>الكمية</span><input type="number" min="0" step="any" value={opForm.quantity} onChange={(e) => setOpForm({ ...opForm, quantity: e.target.value })} /></label>
          <label className="field"><span>تكلفة الوحدة</span><input type="number" min="0" step="any" value={opForm.unit_cost} onChange={(e) => setOpForm({ ...opForm, unit_cost: e.target.value })} /></label>
          <label className="field"><span>التاريخ</span><DateInput value={opForm.opening_date} onChange={(v) => setOpForm({ ...opForm, opening_date: v })} /></label>
          <label className="field"><span>ملاحظات</span><input value={opForm.notes} onChange={(e) => setOpForm({ ...opForm, notes: e.target.value })} /></label>
        </div>
        <button className="btn" onClick={submitOpening}>إنشاء الرصيد الافتتاحي</button>
        </>)}
        {(openings.data ?? []).length ? (
          <div className="table-wrap"><table className="table"><thead><tr><th>المنتج</th><th>الفرع/المخزن</th><th>الكمية × التكلفة</th><th>القيمة</th><th>الحالة</th><th></th></tr></thead><tbody>
            {(openings.data ?? []).map((o) => <tr key={o.id}><td>{o.product_name}</td><td>{o.branch_name ?? ""}{o.warehouse_name ? ` / ${o.warehouse_name}` : ""}</td><td>{o.quantity} × {o.unit_cost}</td><td>{o.value}</td><td>{o.status === "REVERSED" ? `معكوس: ${o.reversal_reason ?? ""}` : "مرحّل"}</td><td>{o.status !== "REVERSED" ? <button className="btn" onClick={() => reverseOpening(o.id)} disabled={!canReverseOpening}>عكس</button> : null}</td></tr>)}
          </tbody></table></div>
        ) : null}
      </Card>
      <InventoryNrvPanel />
    </div>
  );
}
