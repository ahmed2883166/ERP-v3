// دفتر حركة المخزون (بند ٩): كل حركة برصيدها بعدها، مطابقة الرصيد لمجموع
// طبقات التكلفة، وتقييم الرصيد مقابل صافي القيمة البيعية. قراءة فقط.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import {
  Card,
  DataTable,
  ErrorBox,
  Loading,
  PageHeader,
  StatusBadge,
  useLoad,
} from "../../components/ui";
import { ReportToolbar } from "../../components/ReportToolbar";
import { ReportPrint } from "../../components/ReportPrint";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { fmtDateDMY } from "../../dates";
import { fmtQty } from "./format";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today, useLookups } from "../commercial";
import { SearchSelect } from "../../components/SearchSelect";

interface LedgerRow {
  date: string;
  product_id: number;
  product_name: string;
  warehouse_id: number | null;
  warehouse_name: string;
  branch_name: string;
  kind: string;
  kind_label: string;
  direction: "in" | "out";
  quantity: string;
  unit_cost: string;
  value: string;
  source_type: string;
  source_id: string;
  balance_after: string;
}

interface Mismatch {
  product_id: number;
  product_name: string;
  warehouse_id: number | null;
  warehouse_name: string;
  ledger_quantity: string;
  layers_quantity: string;
  difference: string;
}

interface ValuationRow {
  product_id: number;
  product_name: string;
  branch_id: number | null;
  branch_name: string;
  warehouse_id: number | null;
  warehouse_name: string;
  quantity: string;
  cost_value: string;
  nrv_per_unit: string | null;
  nrv_value: string | null;
  assessment_date: string | null;
  at_risk: boolean;
}

interface StockLedgerData {
  date_from: string | null;
  date_to: string | null;
  count: number;
  page: number;
  page_size: number;
  pages: number;
  rows: LedgerRow[];
  totals: { in_quantity: string; out_quantity: string; closing_quantity: string };
  reconciliation: { keys_checked: number; ok: boolean; mismatches: Mismatch[] };
  valuation: ValuationRow[];
  at_risk_count: number;
}

export function StockLedgerPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const lookups = useLookups(companyId);
  const warehouses = useLoad<{ id: number; name: string }[]>(
    () => apiGet<{ id: number; name: string }[]>(`/warehouses/warehouses/?company=${companyId}`),
    [companyId],
  );
  const [product, setProduct] = useState("");
  const [warehouse, setWarehouse] = useState("");
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [showPrint, setShowPrint] = useState(false);
  // الدفتر مقسَّم صفحات في الخادم: الشاشة تطلب صفحة واحدة لا كل الحركات.
  const [page, setPage] = useState(1);
  const [applied, setApplied] = useState({
    from: monthStart(),
    to: today(),
    product: "",
    warehouse: "",
  });

  const ledger = useLoad<StockLedgerData>(() => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (applied.from) q.set("date_from", applied.from);
    if (applied.to) q.set("date_to", applied.to);
    if (applied.product) q.set("product", applied.product);
    if (applied.warehouse) q.set("warehouse", applied.warehouse);
    q.set("page", String(page));
    return apiGet<StockLedgerData>(`/reports/stock-ledger/?${q.toString()}`);
  }, [companyId, applied.from, applied.to, applied.product, applied.warehouse, page]);

  const report = ledger.data;
  const exportQuery = [
    `company=${companyId ?? ""}`,
    applied.from ? `date_from=${applied.from}` : "",
    applied.to ? `date_to=${applied.to}` : "",
    applied.product ? `product=${applied.product}` : "",
    applied.warehouse ? `warehouse=${applied.warehouse}` : "",
  ]
    .filter(Boolean)
    .join("&");
  const rows = report?.rows ?? [];
  const valuation = report?.valuation ?? [];
  const mismatches = report?.reconciliation.mismatches ?? [];

  return (
    <div>
      <PageHeader
        title="دفتر حركة المخزون"
        subtitle="كل حركة بالتاريخ ونوعها ومستندها والرصيد بعدها، مع مطابقة الطبقات وتقييم صافي القيمة البيعية"
      />
      <Card title="الفلاتر">
        <div className="form-grid">
          <label className="field">
            <span>الصنف</span>
            <SearchSelect
              bare
              ariaLabel="الصنف"
              value={product}
              onChange={setProduct}
              emptyLabel="— كل الأصناف —"
              placeholder="اسم الصنف أو كوده"
              options={(lookups.products.data ?? []).map((p) => ({
                value: String(p.id),
                label: p.name,
                code: p.sku,
              }))}
            />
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
            <span>من</span>
            <DateInput value={dateFrom} onChange={setDateFrom} />
          </label>
          <label className="field">
            <span>إلى</span>
            <DateInput value={dateTo} onChange={setDateTo} />
          </label>
          <div className="form-actions">
            <Button
              variant="primary"
              type="button"
              onClick={() => {
                setPage(1);
                setApplied({ from: dateFrom, to: dateTo, product, warehouse });
              }}
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="الحركة">
        {ledger.loading ? (
          <Loading />
        ) : ledger.error ? (
          <ErrorBox message={ledger.error} />
        ) : !report ? (
          <EmptyState title="لا توجد بيانات." />
        ) : (
          <>
            <ReportToolbar
              path="/reports/stock-ledger/"
              query={exportQuery}
              disabled={ledger.loading}
              onPrint={() => setShowPrint(true)}
            />
            {!report.reconciliation.ok && (
              <div className="notice-box">
                تحذير مطابقة: {mismatches.length} مفتاح (صنف/مخزن) رصيد حركاته لا
                يطابق مجموع طبقات التكلفة. الفرق معروض أدناه ولا يُقرَّب إلى صفر.
              </div>
            )}
            <div className="kpi-row">
              <div className="kpi">
                <span>عدد الحركات</span>
                <strong>{report.count}</strong>
              </div>
              <div className="kpi">
                <span>إجمالي الداخل</span>
                <strong>{fmtQty(report.totals.in_quantity)}</strong>
              </div>
              <div className="kpi">
                <span>إجمالي الخارج</span>
                <strong>{fmtQty(report.totals.out_quantity)}</strong>
              </div>
              <div className="kpi">
                <span>أصناف تحت الخطر (تكلفة أعلى من NRV)</span>
                <strong>{report.at_risk_count}</strong>
              </div>
            </div>
            {rows.length === 0 ? (
              <p className="muted">لا حركات مخزون في هذه الفترة.</p>
            ) : (
              <DataTable
                columns={[
                  {
                    key: "date",
                    header: "التاريخ",
                    date: true,
                    render: (row) => fmtDateDMY(row.date),
                  },
                  {
                    // «المخزن» نزل سطرًا ثانويًا تحت الصنف: عمود 8rem كان
                    // يخرج جدول حركة المخزون عن الحاوية عند 1024.
                    key: "product_name",
                    header: "الصنف",
                    emphasis: "name",
                    render: (row) => row.product_name,
                    secondary: (row) => row.warehouse_name || "—",
                  },

                  {
                    key: "kind_label",
                    header: "نوع الحركة",
                    width: "8.5rem",
                    render: (row) => row.kind_label,
                    // «المستند» نزل سطرًا ثانويًا تحت نوع الحركة: عمود 7rem
                    // كان يخرج جدول الحركة 20px عن الحاوية عند 1024. بلا مستند
                    // ما بنكتبش شرطة: الشرطة تحت «نوع الحركة» تتقرأ «مفيش نوع».
                    secondary: (row) => (row.source_id ? `مستند ${row.source_id}` : undefined),
                  },
                  {
                    key: "in_qty",
                    header: "وارد",
                    numeric: true,
                    render: (row) => (row.direction === "in" ? fmtQty(row.quantity) : "—"),
                  },
                  {
                    key: "out_qty",
                    header: "صادر",
                    numeric: true,
                    render: (row) => (row.direction === "out" ? fmtQty(row.quantity) : "—"),
                  },
                  {
                    key: "balance_after",
                    header: "الرصيد بعد الحركة",
                    numeric: true,
                    render: (row) => fmtQty(row.balance_after),
                  },
                ]}
                rows={rows}
                rowKey={(row, index) => `${row.date}-${row.product_id}-${index}`}
              />
            )}
            <div className="row-actions" style={{ marginTop: "0.6rem", alignItems: "center" }}>
              <Button
                variant="outline-secondary"
                size="sm"
                type="button"
                disabled={page <= 1 || ledger.loading}
                onClick={() => setPage((current) => Math.max(1, current - 1))}
              >
                السابق
              </Button>
              <span className="muted small">
                صفحة {report.page} من {report.pages} — تعرض {rows.length} من {report.count} حركة
              </span>
              <Button
                variant="outline-secondary"
                size="sm"
                type="button"
                disabled={page >= report.pages || ledger.loading}
                onClick={() => setPage((current) => current + 1)}
              >
                التالي
              </Button>
            </div>
          </>
        )}
      </Card>
      {report && mismatches.length > 0 && (
        <Card title="فروق المطابقة مع طبقات التكلفة">
          <DataTable
            columns={[
              {
                key: "product_name",
                header: "الصنف",
                emphasis: "name",
                render: (row) => row.product_name,
              },
              {
                key: "warehouse_name",
                header: "المخزن",
                width: "8rem",
                render: (row) => row.warehouse_name || "—",
              },
              {
                key: "ledger_quantity",
                header: "رصيد الحركات",
                numeric: true,
                render: (row) => fmtQty(row.ledger_quantity),
              },
              {
                key: "layers_quantity",
                header: "مجموع الطبقات",
                numeric: true,
                render: (row) => fmtQty(row.layers_quantity),
              },
              {
                key: "difference",
                header: "الفرق",
                numeric: true,
                render: (row) => <StatusBadge tone="red">{fmtQty(row.difference)}</StatusBadge>,
              },
            ]}
            rows={mismatches}
            rowKey={(row) => `${row.product_id}-${row.warehouse_id ?? 0}`}
            searchable={false}
          />
        </Card>
      )}
      {report && valuation.length > 0 && (
        <Card title="التقييم: تكلفة الرصيد مقابل صافي القيمة البيعية">
          <DataTable
            columns={[
              {
                key: "product_name",
                header: "الصنف",
                emphasis: "name",
                render: (row) => row.product_name,
                // «المخزن» و«تاريخ التقييم» سطرًا ثانويًا تحت الصنف في جدول
                // التقييم: العمودان (8rem + 63px) كانا يخرجانه 20px عن الحاوية
                // عند 1024.
                secondary: (row) => (
                  <>
                    {row.warehouse_name || "—"}
                    {row.assessment_date ? ` · ${fmtDateDMY(row.assessment_date)}` : ""}
                  </>
                ),
              },
              {
                key: "quantity",
                header: "الكمية",
                numeric: true,
                render: (row) => fmtQty(row.quantity),
              },
              {
                key: "cost_value",
                header: "تكلفة الرصيد",
                numeric: true,
                render: (row) => fmtMoney(row.cost_value),
              },
              {
                key: "nrv_per_unit",
                header: "NRV للوحدة",
                numeric: true,
                render: (row) => (row.nrv_per_unit ? fmtMoney(row.nrv_per_unit) : "—"),
              },
              {
                key: "nrv_value",
                header: "قيمة NRV",
                numeric: true,
                render: (row) => (row.nrv_value ? fmtMoney(row.nrv_value) : "—"),
              },
              {
                key: "status",
                header: "الحالة",
                width: "10rem",
                render: (row) =>
                  row.nrv_value === null ? (
                    <StatusBadge tone="grey">بلا تقييم</StatusBadge>
                  ) : row.at_risk ? (
                    <StatusBadge tone="red">التكلفة أعلى من NRV</StatusBadge>
                  ) : (
                    <StatusBadge tone="green">مطابق أو أقل</StatusBadge>
                  ),
              },
            ]}
            rows={valuation}
            rowKey={(row) => `${row.product_id}-${row.warehouse_id ?? 0}`}
            searchable={false}
          />
        </Card>
      )}
      {showPrint && report && (
        <ReportPrint
          docType="stock_ledger"
          title="دفتر حركة المخزون"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note={
            report.reconciliation.ok
              ? "رصيد الحركات مطابق لمجموع طبقات التكلفة لكل مفتاح (صنف/مخزن)."
              : `تحذير مطابقة: ${mismatches.length} مفتاح (صنف/مخزن) رصيد حركاته لا يطابق مجموع طبقات التكلفة. الفرق معروض كما هو ولا يُقرَّب إلى صفر.`
          }
          sections={[
            {
              title: "الحركة",
              columns: [
                "التاريخ",
                "الصنف",
                "المخزن",
                "نوع الحركة",
                "المستند",
                "وارد",
                "صادر",
                "الرصيد بعد الحركة",
              ],
              rows: rows.map((row) => [
                fmtDateDMY(row.date),
                row.product_name,
                row.warehouse_name || "—",
                row.kind_label,
                row.source_id || "—",
                row.direction === "in" ? fmtQty(row.quantity) : "—",
                row.direction === "out" ? fmtQty(row.quantity) : "—",
                fmtQty(row.balance_after),
              ]),
              totalRow: [
                "الإجمالي",
                "",
                "",
                "",
                "",
                fmtQty(report.totals.in_quantity),
                fmtQty(report.totals.out_quantity),
                fmtQty(report.totals.closing_quantity),
              ],
              numericFrom: 5,
            },
            ...(mismatches.length > 0
              ? [
                  {
                    title: "فروق المطابقة مع طبقات التكلفة",
                    columns: ["الصنف", "المخزن", "رصيد الحركات", "مجموع الطبقات", "الفرق"],
                    rows: mismatches.map((row) => [
                      row.product_name,
                      row.warehouse_name || "—",
                      fmtQty(row.ledger_quantity),
                      fmtQty(row.layers_quantity),
                      fmtQty(row.difference),
                    ]),
                    numericFrom: 2,
                  },
                ]
              : []),
            ...(valuation.length > 0
              ? [
                  {
                    title: "التقييم: تكلفة الرصيد مقابل صافي القيمة البيعية",
                    columns: [
                      "الصنف",
                      "المخزن",
                      "الكمية",
                      "تكلفة الرصيد",
                      "NRV للوحدة",
                      "قيمة NRV",
                      "تاريخ التقييم",
                      "الحالة",
                    ],
                    rows: valuation.map((row) => [
                      row.product_name,
                      row.warehouse_name || "—",
                      fmtQty(row.quantity),
                      fmtMoney(row.cost_value),
                      row.nrv_per_unit ? fmtMoney(row.nrv_per_unit) : "—",
                      row.nrv_value ? fmtMoney(row.nrv_value) : "—",
                      row.assessment_date ? fmtDateDMY(row.assessment_date) : "—",
                      row.nrv_value === null
                        ? "بلا تقييم"
                        : row.at_risk
                          ? "التكلفة أعلى من NRV"
                          : "مطابق أو أقل",
                    ]),
                    numericFrom: 2,
                  },
                ]
              : []),
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
