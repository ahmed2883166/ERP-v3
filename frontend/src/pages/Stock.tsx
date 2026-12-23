import { useState } from "react";
import { Link } from "react-router-dom";
import { apiGet, companyIdOf, type Branch, type Product, type StockRow } from "../api";
import { useAuth } from "../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, StockStatusBadge, useLoad } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { ProductCardLink } from "../components/ProductCard";
import { Button } from "../components/Button";

// صف المخزون مع المخزن (الحقول تأتي من retail/serializers — بلا تعديل على api.ts المركزي).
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
  const companyId = companyIdOf(user);
  const [branch, setBranch] = useState("");
  const [warehouse, setWarehouse] = useState("");
  // بطاقات لوحة التحكم تفتح الشاشة مفلترة: ?low_stock=1 و ?slow=90.
  const params = new URLSearchParams(window.location.search);
  const [lowOnly, setLowOnly] = useState(params.get("low_stock") === "1");
  const [slowOnly, setSlowOnly] = useState(params.get("slow") === "90");
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);

  const branches = useLoad<Branch[]>(
    () => apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  const warehouses = useLoad<{ id: number; name: string; code: string; branch: number }[]>(
    () =>
      apiGet<{ id: number; name: string; code: string; branch: number }[]>(
        `/warehouses/warehouses/?company=${companyId}${branch ? `&branch=${branch}` : ""}`,
        // اختيار الفرع يُرسل في الترويسة: الفرع النشط المحفوظ كان يغلب
        // ?branch= في الخادم فلا يتغيّر المعروض.
        { branch: branch || "all" },
      ),
    [companyId, branch],
  );
  const stock = useLoad<StockRowWithWarehouse[]>(
    () => {
      const q = new URLSearchParams({ company: String(companyId ?? "") });
      if (branch) q.set("branch", branch);
      if (warehouse) q.set("warehouse", warehouse);
      if (lowOnly) q.set("low_stock", "1");
      if (slowOnly) q.set("slow", "90");
      if (debouncedSearch) q.set("search", debouncedSearch);
      return apiGet<StockRowWithWarehouse[]>(`/retail/stock/?${q.toString()}`, {
        branch: branch || "all",
      });
    },
    [companyId, branch, warehouse, lowOnly, slowOnly, debouncedSearch],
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
  // حد إعادة الطلب بيظهر بس لو متحدد فعلاً لصنف واحد على الأقل (مش عمود أصفار)
  const hasReorder = (stock.data ?? []).some((r) => (reorderOf(r.product) ?? 0) > 0);

  // عمود المخزن يظهر فقط لو صف واحد على الأقل مرتبط بمخزن فعلي
  const showWarehouse = (stock.data ?? []).some((r) => !!r.warehouse_name);

  return (
    <div>
      <PageHeader title="المخزون" subtitle="أرصدة المنتجات حسب الفرع والمخزن" />
      {slowOnly && (
        <p className="muted">
          مفلتر: أصناف لها رصيد ولم تتحرك منذ ٩٠ يومًا —{" "}
          <Button variant="secondary" type="button" onClick={() => setSlowOnly(false)}>
            إظهار الكل
          </Button>
        </p>
      )}
      <Card title="تصفية">
        <div className="form-grid form-grid-inline">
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
          {hasReorder && (
          <label className="field">
            <span>منخفض فقط</span>
            <input
              type="checkbox"
              checked={lowOnly}
              onChange={(e) => setLowOnly(e.target.checked)}
            />
          </label>
          )}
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
          <DataTable<StockRowWithWarehouse>
            rows={stock.data ?? []}
            rowKey={(r, i) => `${r.product ?? r.product_name}-${r.warehouse ?? "na"}-${i}`}
            searchable={false}
            columns={[
              {
                key: "product",
                header: "المنتج",
                emphasis: "name",
                render: (r) => <ProductCardLink productId={r.product} name={r.product_name} />,
              },
              { key: "branch", header: "الفرع", render: (r) => r.branch_name ?? "—" },
              ...(showWarehouse
                ? [
                    {
                      key: "warehouse",
                      header: "المخزن",
                      render: (r: StockRowWithWarehouse) =>
                        `${r.warehouse_name ?? ""}${r.in_transit ? " (في الطريق)" : ""}`,
                    },
                  ]
                : []),
              { key: "quantity", header: "كمية المخزن", numeric: true },
              {
                key: "branch_quantity",
                header: "إجمالي الفرع",
                numeric: true,
                render: (r) => r.branch_quantity ?? r.quantity,
              },
              ...(hasReorder
                ? [
                    {
                      key: "reorder",
                      header: "حد إعادة الطلب",
                      numeric: true,
                      render: (r: StockRowWithWarehouse) => {
                        const rl = reorderOf(r.product);
                        return rl != null && rl > 0 ? rl : "—";
                      },
                    },
                  ]
                : []),
              {
                key: "status",
                header: "الحالة",
                render: (r) => (
                  <StockStatusBadge
                    quantity={Number(r.branch_quantity ?? r.quantity)}
                    reorderLevel={reorderOf(r.product)}
                  />
                ),
              },
            ]}
          />
        )}
      </Card>

      <Card title="شاشات المخزون الأخرى">
        <p className="muted">
          الأرصدة هنا فقط. الرصيد الافتتاحي وتقييم المخزون NRV لكل واحد شاشته المستقلة.
        </p>
        <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
          <Link className="btn btn-outline-secondary" to="/retail/opening-stock">
            رصيد المخزون الافتتاحي
          </Link>
          <Link className="btn btn-outline-secondary" to="/retail/nrv-assessments">
            تقييم المخزون NRV
          </Link>
        </div>
      </Card>
    </div>
  );
}
