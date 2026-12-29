// طبقات تكلفة المخزون (FIFO): الطبقات القائمة لكل منتج،
// الكمية المتبقية وتكلفة الوحدة وقيمة المخزون منها. قراءة فقط.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../api";
import { useAuth } from "../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { fmtDateDMY } from "../dates";
import { SearchSelect } from "../components/SearchSelect";

interface CostLayer {
  id: number;
  branch: number | null;
  branch_name: string | null;
  warehouse: number | null;
  warehouse_name: string | null;
  product: number;
  product_name: string | null;
  quantity: string;
  unit_cost: string;
  source_type: string | null;
  source_id: string | null;
  created_at: string;
}

interface ProductOption {
  id: number;
  name: string;
  code?: string | null;
}

interface WarehouseOption {
  id: number;
  name: string;
  branch?: number | null;
}

/** قيمة الطبقة بالقروش: جمع الأموال بعوامات JS يراكم فرقًا في الإجماليات. */
/** أنواع مصادر الطبقات بلغة الشاشة — لا تُعرض قيم الخادم الإنجليزية كما هي. */
const SOURCE_LABELS: Record<string, string> = {
  purchase_invoice: "فاتورة مشتريات",
  purchase_return: "مرتجع مشتريات",
  goods_receipt: "إذن استلام",
  opening_stock: "رصيد افتتاحي",
  sales_invoice: "فاتورة بيع",
  sales_invoice_reverse: "عكس فاتورة بيع",
  sales_return: "مرتجع بيع",
  transfer: "تحويل مخزني",
  adjustment: "تسوية مخزنية",
  stock_count: "جرد",
  production: "إنتاج",
  material_issue: "صرف مواد",
  material_issue_reverse: "عكس صرف مواد",
};

function sourceLabel(sourceType: string | null): string {
  if (!sourceType) return "";
  return SOURCE_LABELS[sourceType] ?? sourceType;
}

function layerValueCents(layer: CostLayer): number {
  return Math.round(Number(layer.quantity) * Number(layer.unit_cost) * 100);
}

/** تاريخ الإنشاء قد يأتي فارغًا لطبقات قديمة — لا نقطع نصًا على null. */
function layerDate(layer: CostLayer): string {
  const raw = (layer.created_at ?? "").slice(0, 10);
  return raw ? fmtDateDMY(raw) : "—";
}

export function CostLayersPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [productId, setProductId] = useState("");
  const [warehouseId, setWarehouseId] = useState("");
  const [refreshKey, setRefreshKey] = useState(0);

  const products = useLoad<ProductOption[]>(
    () => apiGet<ProductOption[]>(`/retail/products/?company=${companyId}`),
    [companyId],
  );
  const warehouses = useLoad<WarehouseOption[]>(
    () =>
      apiGet<WarehouseOption[]>(`/warehouses/warehouses/?company=${companyId}`),
    [companyId],
  );
  const layersReq = useLoad<CostLayer[]>(
    () =>
      apiGet<CostLayer[]>(
        `/retail/cost-layers/?company=${companyId}${
          productId ? `&product=${productId}` : ""
        }${warehouseId ? `&warehouse=${warehouseId}` : ""}`,
      ),
    [companyId, productId, warehouseId, refreshKey],
  );
  const layers = layersReq.data ?? [];
  const totalQuantity = layers.reduce(
    (sum, layer) => sum + Number(layer.quantity),
    0,
  );
  const totalValueCents = layers.reduce(
    (sum, layer) => sum + layerValueCents(layer),
    0,
  );

  return (
    <div>
      <PageHeader
        title="طبقات تكلفة المخزون"
        subtitle="طبقات FIFO القائمة لكل منتج — الكمية المتبقية وتكلفتها، وقيمة المخزون منها"
      />
      <Card title="الفلاتر">
        <div className="form-grid">
          <label className="field">
            <span>المنتج</span>
            <SearchSelect
              bare
              ariaLabel="المنتج"
              value={productId}
              onChange={setProductId}
              emptyLabel="— كل المنتجات —"
              placeholder="اسم الصنف أو كوده"
              options={(products.data ?? []).map((p) => ({
                value: String(p.id),
                label: p.name,
                code: p.code ?? undefined,
              }))}
            />
          </label>
          <label className="field">
            <span>المخزن</span>
            <select
              value={warehouseId}
              onChange={(e) => setWarehouseId(e.target.value)}
            >
              <option value="">— كل المخازن —</option>
              {(warehouses.data ?? []).map((w) => (
                <option key={w.id} value={String(w.id)}>
                  {w.name}
                </option>
              ))}
            </select>
          </label>
          <div className="form-actions">
            <Button
              variant="primary"
              type="button"
              onClick={() => setRefreshKey((k) => k + 1)}
            >
              تحديث
            </Button>
          </div>
        </div>
        <p className="muted">
          تُحدَّث القائمة فور تغيير المنتج أو المخزن، وزر «تحديث» يعيد قراءة
          الطبقات الحالية بنفس الفلتر.
        </p>
      </Card>
      <Card title="طبقات التكلفة القائمة">
        {layersReq.loading ? (
          <Loading />
        ) : layersReq.error ? (
          <ErrorBox message={layersReq.error} />
        ) : layers.length === 0 ? (
          <EmptyState title="لا توجد طبقات تكلفة لهذا الفلتر." />
        ) : (
          <>
            <div className="kpi-row">
              <div className="kpi">
                <span>عدد الطبقات</span>
                <strong>{layers.length}</strong>
              </div>
              <div className="kpi">
                <span>إجمالي الكمية المتبقية</span>
                <strong>{totalQuantity.toFixed(3)}</strong>
              </div>
              <div className="kpi">
                <span>إجمالي قيمة التكلفة</span>
                <strong>{fmtMoney((totalValueCents / 100).toFixed(2))}</strong>
              </div>
            </div>
            <DataTable<CostLayer>
              rows={layers}
              rowKey={(layer) => layer.id}
              columns={[
                {
                  // «المخزن» و«الفرع» نزلوا سطرًا ثانويًا تحت اسم المنتج:
                  // عمودان كانا يخرجان الجدول عن الحاوية عند 1024.
                  key: "product",
                  header: "المنتج",
                  emphasis: "name",
                  render: (layer) => layer.product_name || "—",
                  secondary: (layer) =>
                    [layer.warehouse_name, layer.branch_name].filter(Boolean).join(" · ") || "—",
                },
                {
                  key: "quantity",
                  header: "الكمية المتبقية",
                  numeric: true,
                  render: (layer) => Number(layer.quantity).toFixed(3),
                },
                {
                  key: "unit_cost",
                  header: "تكلفة الوحدة",
                  numeric: true,
                  render: (layer) => Number(layer.unit_cost).toFixed(4),
                },
                {
                  key: "value",
                  header: "القيمة",
                  numeric: true,
                  render: (layer) => fmtMoney((layerValueCents(layer) / 100).toFixed(2)),
                },
                {
                  key: "source",
                  header: "المصدر",
                  render: (layer) =>
                    layer.source_id ? (
                      <>
                        <div className="nowrap">{layer.source_id}</div>
                        {layer.source_type && (
                          <div className="muted">{sourceLabel(layer.source_type)}</div>
                        )}
                      </>
                    ) : (
                      "—"
                    ),
                },
                {
                  key: "created_at",
                  header: "تاريخ الإنشاء",
                  date: true,
                  render: (layer) => layerDate(layer),
                },
              ]}
            />
          </>
        )}
      </Card>
    </div>
  );
}
