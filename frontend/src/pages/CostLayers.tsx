// طبقات تكلفة المخزون (FIFO): الطبقات القائمة لكل منتج،
// الكمية المتبقية وتكلفة الوحدة وقيمة المخزون منها. قراءة فقط.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { fmtDateDMY } from "../dates";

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

function layerValue(layer: CostLayer): number {
  return Number(layer.quantity) * Number(layer.unit_cost);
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
  const totalValue = layers.reduce((sum, layer) => sum + layerValue(layer), 0);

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
            <select
              value={productId}
              onChange={(e) => setProductId(e.target.value)}
            >
              <option value="">— كل المنتجات —</option>
              {(products.data ?? []).map((p) => (
                <option key={p.id} value={String(p.id)}>
                  {p.code ? `${p.code} — ${p.name}` : p.name}
                </option>
              ))}
            </select>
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
          تُطبَّق الفلترة فورًا عند تغيير المنتج أو المخزن.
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
                <strong>{fmtMoney(totalValue.toFixed(2))}</strong>
              </div>
            </div>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>المنتج</th>
                    <th>المخزن</th>
                    <th>الفرع</th>
                    <th className="num">الكمية المتبقية</th>
                    <th className="num">تكلفة الوحدة</th>
                    <th className="num">القيمة</th>
                    <th style={{ minWidth: "10rem" }}>المصدر</th>
                    <th>تاريخ الإنشاء</th>
                  </tr>
                </thead>
                <tbody>
                  {layers.map((layer) => (
                    <tr key={layer.id}>
                      <td>{layer.product_name || "—"}</td>
                      <td>{layer.warehouse_name || "—"}</td>
                      <td>{layer.branch_name || "—"}</td>
                      <td className="num">
                        {Number(layer.quantity).toFixed(3)}
                      </td>
                      <td className="num">
                        {Number(layer.unit_cost).toFixed(4)}
                      </td>
                      <td className="num">
                        {fmtMoney(layerValue(layer).toFixed(2))}
                      </td>
                      <td>
                        {layer.source_id ? (
                          <>
                            <div className="nowrap">{layer.source_id}</div>
                            {layer.source_type && (
                              <div className="muted">{layer.source_type}</div>
                            )}
                          </>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td className="nowrap">
                        {fmtDateDMY(layer.created_at.slice(0, 10))}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </Card>
    </div>
  );
}
