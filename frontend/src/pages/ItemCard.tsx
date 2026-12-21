import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { apiGet, companyIdOf, fmtMoney, type WarehouseOption } from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { DateInput } from "../components/DateInput";
import { ProductThumb } from "../components/ProductCard";
import { fmtDateDMY } from "../dates";

interface ItemCardData {
  product: {
    id: number;
    name: string;
    sku?: string;
    barcode?: string | null;
    unit?: string;
    category_name?: string | null;
    sale_price: string;
    purchase_price?: string | null;
    average_cost?: string | null;
    tax_rate?: string;
    is_service?: boolean;
    has_image?: boolean;
  };
  stock_by_warehouse: {
    warehouse_id: number | null;
    warehouse_name: string;
    branch_name: string;
    quantity: string;
    average_cost?: string | null;
    value?: string | null;
  }[];
  totals: { quantity: string; value?: string | null; quantity_in: string; quantity_out: string };
  movements: {
    id: number;
    date: string;
    kind: string;
    kind_display: string;
    direction: "in" | "out" | "zero";
    quantity: string;
    unit_price: string;
    warehouse_name: string;
    branch_name: string;
    document: string;
    document_label: string;
    partner_name?: string | null;
    balance_after: string;
  }[];
  buyers: PartnerRow[];
  suppliers: PartnerRow[];
  last_prices: {
    last_sale_price?: string | null;
    last_sale_date?: string | null;
    last_purchase_price?: string | null;
    last_purchase_date?: string | null;
  };
  profitability: {
    revenue: string;
    cogs?: string | null;
    gross_profit?: string | null;
    margin_percent?: string | null;
  };
}

interface PartnerRow {
  partner_name: string;
  quantity: string;
  amount: string;
  documents: number;
  last_date?: string | null;
  last_price?: string | null;
}

const fmtQty = (value: string | number | null | undefined) =>
  value == null ? "—" : Number(value).toLocaleString("en-US", { maximumFractionDigits: 3 });

function PartnerTable({ title, rows, partnerLabel }: { title: string; rows: PartnerRow[]; partnerLabel: string }) {
  return (
    <Card title={title}>
      {rows.length === 0 ? (
        <p className="muted">لا بيانات بعد.</p>
      ) : (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{partnerLabel}</th>
                <th className="num">الكمية</th>
                <th className="num">المبلغ</th>
                <th className="num">مستندات</th>
                <th className="num">آخر سعر</th>
                <th>آخر تاريخ</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.partner_name}>
                  <td>{row.partner_name}</td>
                  <td className="num-cell">{fmtQty(row.quantity)}</td>
                  <td className="num-cell">{fmtMoney(row.amount)}</td>
                  <td className="num-cell">{row.documents}</td>
                  <td className="num-cell">{row.last_price == null ? "—" : fmtMoney(row.last_price)}</td>
                  <td className="nowrap">{row.last_date ? fmtDateDMY(row.last_date) : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

export default function ItemCardPage() {
  const { id } = useParams();
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [warehouse, setWarehouse] = useState("");
  const [direction, setDirection] = useState("");
  const [partner, setPartner] = useState("");

  const warehouses = useLoad<WarehouseOption[]>(
    () => apiGet<WarehouseOption[]>(`/warehouses/warehouses/?company=${companyId}`),
    [companyId],
  );

  const query = useMemo(() => {
    const params = new URLSearchParams({ company: String(companyId ?? "") });
    if (dateFrom) params.set("date_from", dateFrom);
    if (dateTo) params.set("date_to", dateTo);
    if (warehouse) params.set("warehouse", warehouse);
    if (direction) params.set("direction", direction);
    if (partner.trim()) params.set("partner", partner.trim());
    return params.toString();
  }, [companyId, dateFrom, dateTo, warehouse, direction, partner]);

  const card = useLoad<ItemCardData>(
    () => apiGet<ItemCardData>(`/retail/products/${id}/item-card/?${query}`),
    [id, query],
  );
  const data = card.data;
  const product = data?.product;

  return (
    <div>
      <PageHeader title="كارت الصنف" subtitle="كل حركات الصنف ومخزونه ومن اشترى ومن ورّد وربحيته في شاشة واحدة" />
      <div style={{ marginBottom: "0.75rem" }}>
        <Link className="btn btn-outline-secondary" to="/retail/products">
          ← رجوع للأصناف
        </Link>
      </div>
      {card.loading && !data ? (
        <Loading />
      ) : card.error && !data ? (
        <ErrorBox message={card.error} />
      ) : data && product ? (
        <>
          <div className="item-card-head">
            <ProductThumb productId={product.id} name={product.name} hasImage={product.has_image} large />
            <div>
              <h2>{product.name}</h2>
              <div className="muted">
                كود {product.sku || "—"}
                {product.barcode ? ` • باركود ${product.barcode}` : ""}
                {product.category_name ? ` • ${product.category_name}` : ""}
                {product.is_service ? " • منتج خدمة" : ""}
              </div>
            </div>
            <div className="item-card-facts">
              <span className="doc-chip">الوحدة: {product.unit || "—"}</span>
              <span className="doc-chip">سعر البيع: {fmtMoney(product.sale_price)}</span>
              {product.average_cost != null && (
                <span className="doc-chip">متوسط التكلفة: {fmtMoney(product.average_cost)}</span>
              )}
              {product.tax_rate != null && Number(product.tax_rate) > 0 && (
                <span className="doc-chip">ضريبة {Number(product.tax_rate)}%</span>
              )}
            </div>
          </div>

          <div className="item-card-kpis">
            <div className="item-card-kpi is-total">
              <span>المتبقي في المخزون</span>
              <strong>{fmtQty(data.totals.quantity)}</strong>
            </div>
            <div className="item-card-kpi">
              <span>قيمة المخزون</span>
              <strong>{data.totals.value == null ? "—" : fmtMoney(data.totals.value)}</strong>
            </div>
            <div className="item-card-kpi">
              <span>إجمالي الوارد (بالفلاتر)</span>
              <strong className="qty-in">{fmtQty(data.totals.quantity_in)}</strong>
            </div>
            <div className="item-card-kpi">
              <span>إجمالي الصادر (بالفلاتر)</span>
              <strong className="qty-out">{fmtQty(data.totals.quantity_out)}</strong>
            </div>
            <div className="item-card-kpi">
              <span>آخر سعر بيع</span>
              <strong>
                {data.last_prices.last_sale_price == null ? "—" : fmtMoney(data.last_prices.last_sale_price)}
              </strong>
              <span>{data.last_prices.last_sale_date ? fmtDateDMY(data.last_prices.last_sale_date) : ""}</span>
            </div>
            <div className="item-card-kpi">
              <span>آخر سعر شراء</span>
              <strong>
                {data.last_prices.last_purchase_price == null
                  ? "—"
                  : fmtMoney(data.last_prices.last_purchase_price)}
              </strong>
              <span>
                {data.last_prices.last_purchase_date ? fmtDateDMY(data.last_prices.last_purchase_date) : ""}
              </span>
            </div>
          </div>

          <Card title="المخزون في كل مخزن">
            {data.stock_by_warehouse.length === 0 ? (
              <p className="muted">لا رصيد مخزون لهذا الصنف بعد.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>المخزن</th>
                      <th>الفرع</th>
                      <th className="num">المتبقي</th>
                      <th className="num">متوسط التكلفة</th>
                      <th className="num">القيمة</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.stock_by_warehouse.map((row, index) => (
                      <tr key={`${row.warehouse_id ?? "none"}-${index}`}>
                        <td>{row.warehouse_name}</td>
                        <td>{row.branch_name}</td>
                        <td className="num-cell">{fmtQty(row.quantity)}</td>
                        <td className="num-cell">{row.average_cost == null ? "—" : fmtMoney(row.average_cost)}</td>
                        <td className="num-cell">{row.value == null ? "—" : fmtMoney(row.value)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          <Card title="حركات الوارد والصادر">
            <div className="item-card-filters">
              <label className="field">
                <span>من تاريخ</span>
                <DateInput value={dateFrom} onChange={setDateFrom} />
              </label>
              <label className="field">
                <span>إلى تاريخ</span>
                <DateInput value={dateTo} onChange={setDateTo} />
              </label>
              <label className="field">
                <span>المخزن</span>
                <select value={warehouse} onChange={(e) => setWarehouse(e.target.value)}>
                  <option value="">— كل المخازن —</option>
                  {(warehouses.data ?? []).map((w) => (
                    <option key={w.id} value={String(w.id)}>
                      {w.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>النوع</span>
                <select value={direction} onChange={(e) => setDirection(e.target.value)}>
                  <option value="">وارد وصادر</option>
                  <option value="in">وارد فقط</option>
                  <option value="out">صادر فقط</option>
                </select>
              </label>
              <label className="field">
                <span>بحث عميل / مورد / مستند</span>
                <input
                  type="search"
                  value={partner}
                  onChange={(e) => setPartner(e.target.value)}
                  placeholder="اكتب اسم العميل أو المورد…"
                />
              </label>
              {(dateFrom || dateTo || warehouse || direction || partner) && (
                <button
                  type="button"
                  className="btn btn-outline-secondary"
                  onClick={() => {
                    setDateFrom("");
                    setDateTo("");
                    setWarehouse("");
                    setDirection("");
                    setPartner("");
                  }}
                >
                  مسح الفلاتر
                </button>
              )}
            </div>
            {data.movements.length === 0 ? (
              <p className="muted">لا حركات مطابقة للفلاتر.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>التاريخ</th>
                      <th>الحركة</th>
                      <th>المستند</th>
                      <th>عميل / مورد</th>
                      <th>المخزن</th>
                      <th className="num">الكمية</th>
                      <th className="num">السعر</th>
                      <th className="num">الرصيد بعد</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.movements.map((mv) => (
                      <tr key={mv.id}>
                        <td className="nowrap">{fmtDateDMY(mv.date)}</td>
                        <td>{mv.kind_display}</td>
                        <td className="nowrap">
                          {mv.document_label} {mv.document}
                        </td>
                        <td>{mv.partner_name ?? "—"}</td>
                        <td>{mv.warehouse_name}</td>
                        <td className={`num-cell ${mv.direction === "in" ? "qty-in" : "qty-out"}`}>
                          {mv.direction === "in" ? "+" : mv.direction === "out" ? "−" : ""}
                          {fmtQty(mv.quantity)}
                        </td>
                        <td className="num-cell">{fmtMoney(mv.unit_price)}</td>
                        <td className="num-cell">{fmtQty(mv.balance_after)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          <PartnerTable title="مين اشترى" rows={data.buyers} partnerLabel="العميل" />
          <PartnerTable title="مين ورّد" rows={data.suppliers} partnerLabel="المورد" />

          <Card title="الربحية (فواتير بيع مرحّلة)">
            <div className="item-card-kpis" style={{ marginBottom: 0 }}>
              <div className="item-card-kpi">
                <span>إيراد البيع</span>
                <strong>{fmtMoney(data.profitability.revenue)}</strong>
              </div>
              <div className="item-card-kpi">
                <span>تكلفة البضاعة المباعة</span>
                <strong>{data.profitability.cogs == null ? "—" : fmtMoney(data.profitability.cogs)}</strong>
              </div>
              <div className="item-card-kpi is-total">
                <span>مجمل الربح</span>
                <strong>
                  {data.profitability.gross_profit == null ? "—" : fmtMoney(data.profitability.gross_profit)}
                </strong>
              </div>
              <div className="item-card-kpi">
                <span>هامش الربح</span>
                <strong>
                  {data.profitability.margin_percent == null
                    ? "—"
                    : `${Number(data.profitability.margin_percent).toLocaleString("en-US", { maximumFractionDigits: 2 })}%`}
                </strong>
              </div>
            </div>
            {data.profitability.cogs == null && (
              <p className="muted small">التكلفة والربحية تظهران لمن يملك صلاحية عرض التكلفة.</p>
            )}
          </Card>
        </>
      ) : null}
    </div>
  );
}
