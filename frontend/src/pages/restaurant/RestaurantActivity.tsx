// تقرير نشاط المطعم: يومًا بيوم من تاريخ الحركة في الدفتر (قبض الخزينة،
// تاريخ المرتجع، تاريخ إلغاء الطلب المدفوع)، مع نصيب الأصناف ومطابقة الدفتر.
// المطعم بلا مخزون ولا وصفات، فالإيراد هنا وحده لا يُبنى عليه هامش.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad, type DataTableColumn } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { fmtDateDMY } from "../../dates";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";

interface ActivityDayRow {
  date: string;
  orders: number;
  subtotal: string;
  tax: string;
  total: string;
  returns: number;
  returns_total: string;
  cancelled: number;
  cancelled_total: string;
  net_orders: number;
  net_subtotal: string;
  net_tax: string;
  net_total: string;
  average_ticket: string;
}

interface CategoryRow {
  category: string;
  quantity: string;
  subtotal: string;
  tax: string;
  reduced_by: string;
}

interface RestaurantActivityData {
  date_from: string;
  date_to: string;
  basis_note: string;
  cogs_computed: boolean;
  cost_note: string;
  days: ActivityDayRow[];
  by_category: CategoryRow[];
  totals: {
    subtotal: string;
    tax: string;
    total: string;
    returns_subtotal: string;
    returns_tax: string;
    returns_total: string;
    net_subtotal: string;
    net_tax: string;
    net_total: string;
    orders: number;
    returns: number;
    cancelled: number;
    net_orders: number;
  };
  ledger: { revenue: string; vat: string; revenue_difference: string; vat_difference: string };
  matches_ledger: boolean;
}

interface LedgerLine {
  label: string;
  amount: string;
}

export function RestaurantActivityPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });

  const query = `company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`;
  const rep = useLoad<RestaurantActivityData>(
    () => apiGet<RestaurantActivityData>(`/restaurant/orders/activity/?${query}`),
    [companyId, applied.from, applied.to],
  );
  const report = rep.data;

  const dayColumns: DataTableColumn<ActivityDayRow>[] = [
    { key: "date", header: "التاريخ", className: "nowrap", width: "7rem", render: (row) => fmtDateDMY(row.date) },
    { key: "orders", header: "طلبات", numeric: true, width: "5rem", render: (row) => `${row.orders}` },
    { key: "returns", header: "مرتجعات", numeric: true, width: "5.5rem", render: (row) => `${row.returns}` },
    { key: "cancelled", header: "ملغى", numeric: true, width: "5rem", render: (row) => `${row.cancelled}` },
    { key: "net_orders", header: "صافي الطلبات", numeric: true, render: (row) => `${row.net_orders}` },
    { key: "net_subtotal", header: "صافي البيع", numeric: true, render: (row) => fmtMoney(row.net_subtotal) },
    { key: "net_tax", header: "الضريبة الصافية", numeric: true, render: (row) => fmtMoney(row.net_tax) },
    { key: "net_total", header: "صافي الإجمالي", numeric: true, render: (row) => fmtMoney(row.net_total) },
    { key: "average_ticket", header: "متوسط الفاتورة", numeric: true, render: (row) => fmtMoney(row.average_ticket) },
  ];

  const categoryColumns: DataTableColumn<CategoryRow>[] = [
    { key: "category", header: "التصنيف", text: true, render: (row) => row.category },
    { key: "quantity", header: "الكمية", numeric: true, render: (row) => row.quantity },
    { key: "subtotal", header: "الصافي", numeric: true, render: (row) => fmtMoney(row.subtotal) },
    { key: "tax", header: "الضريبة", numeric: true, render: (row) => fmtMoney(row.tax) },
    { key: "reduced_by", header: "مخفَّض بـ", render: (row) => row.reduced_by || "—" },
  ];

  const ledgerLines: LedgerLine[] = report
    ? [
        { label: "إيراد المطعم في الدفتر", amount: fmtMoney(report.ledger.revenue) },
        { label: "صافي إيراد التقرير", amount: fmtMoney(report.totals.net_subtotal) },
        { label: "فرق الإيراد", amount: fmtMoney(report.ledger.revenue_difference) },
        { label: "ضريبة المطعم في الدفتر", amount: fmtMoney(report.ledger.vat) },
        { label: "صافي ضريبة التقرير", amount: fmtMoney(report.totals.net_tax) },
        { label: "فرق الضريبة", amount: fmtMoney(report.ledger.vat_difference) },
      ]
    : [];
  const ledgerColumns: DataTableColumn<LedgerLine>[] = [
    { key: "label", header: "البيان", text: true, render: (row) => row.label },
    { key: "amount", header: "المبلغ", numeric: true, width: "10rem", render: (row) => row.amount },
  ];

  return (
    <div>
      <PageHeader
        title="تقرير نشاط المطعم"
        subtitle="إيراد المطعم يومًا بيوم من تاريخ الحركة في الدفتر، مع نصيب الأصناف ومطابقة الأستاذ"
      />
      <Card title="الفترة">
        <div className="form-grid">
          <label className="field">
            <span>من</span>
            <DateInput value={dateFrom} onChange={setDateFrom} />
          </label>
          <label className="field">
            <span>إلى</span>
            <DateInput value={dateTo} onChange={setDateTo} />
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => setApplied({ from: dateFrom, to: dateTo })}>
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="النشاط">
        <ReportToolbar path="/restaurant/orders/activity/" query={query} disabled={!report} onPrint={() => setShowPrint(true)} />
        {report && <div className="notice-box">{report.cost_note}</div>}
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !report ? (
          <EmptyState title="لا توجد بيانات." />
        ) : (
          <>
            <div className="kpi-row">
              <div className="kpi">
                <span>صافي البيع</span>
                <strong>{fmtMoney(report.totals.net_subtotal)}</strong>
              </div>
              <div className="kpi">
                <span>صافي الضريبة</span>
                <strong>{fmtMoney(report.totals.net_tax)}</strong>
              </div>
              <div className="kpi">
                <span>صافي الإجمالي</span>
                <strong>{fmtMoney(report.totals.net_total)}</strong>
              </div>
              <div className="kpi">
                <span>صافي عدد الطلبات</span>
                <strong>{`${report.totals.net_orders}`}</strong>
              </div>
            </div>
            {report.days.length === 0 ? (
              <EmptyState title="لا توجد حركة في الفترة." />
            ) : (
              <DataTable
                columns={dayColumns}
                rows={report.days}
                rowKey={(row) => row.date}
                searchable={false}
                footer={[
                  "الإجمالي",
                  `${report.totals.orders}`,
                  `${report.totals.returns}`,
                  `${report.totals.cancelled}`,
                  `${report.totals.net_orders}`,
                  fmtMoney(report.totals.net_subtotal),
                  fmtMoney(report.totals.net_tax),
                  fmtMoney(report.totals.net_total),
                  null,
                ]}
              />
            )}
            {report.by_category.length > 0 && (
              <DataTable
                columns={categoryColumns}
                rows={report.by_category}
                rowKey={(row) => row.category}
                searchable={false}
                dense
                caption="نصيب الأصناف (صافي المرتجع والملغى)"
              />
            )}
            <DataTable
              columns={ledgerColumns}
              rows={ledgerLines}
              rowKey={(row) => row.label}
              searchable={false}
              dense
              caption="مطابقة الأستاذ"
            />
            <div className="notice-box">
              {report.matches_ledger
                ? "التقرير مطابق لإيراد وضريبة المطعم في الأستاذ — لا فرق."
                : "فيه فرق بين التقرير والأستاذ — معروض أعلاه ولا يُسوّى."}
            </div>
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="restaurant_activity"
          title="تقرير نشاط المطعم"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note={`${report.basis_note} ${report.cost_note}`}
          sections={[
            {
              columns: ["التاريخ", "طلبات", "مرتجعات", "ملغى", "صافي الطلبات", "صافي البيع", "الضريبة", "صافي الإجمالي", "متوسط الفاتورة"],
              rows: report.days.map((row) => [
                fmtDateDMY(row.date),
                `${row.orders}`,
                `${row.returns}`,
                `${row.cancelled}`,
                `${row.net_orders}`,
                fmtMoney(row.net_subtotal),
                fmtMoney(row.net_tax),
                fmtMoney(row.net_total),
                fmtMoney(row.average_ticket),
              ]),
              totalRow: [
                "الإجمالي",
                `${report.totals.orders}`,
                `${report.totals.returns}`,
                `${report.totals.cancelled}`,
                `${report.totals.net_orders}`,
                fmtMoney(report.totals.net_subtotal),
                fmtMoney(report.totals.net_tax),
                fmtMoney(report.totals.net_total),
                "",
              ],
              numericFrom: 1,
            },
            {
              title: "نصيب الأصناف",
              columns: ["التصنيف", "الكمية", "الصافي", "الضريبة", "مخفَّض بـ"],
              rows: report.by_category.map((row) => [
                row.category,
                row.quantity,
                fmtMoney(row.subtotal),
                fmtMoney(row.tax),
                row.reduced_by || "—",
              ]),
              numericFrom: 1,
            },
            {
              title: "مطابقة الأستاذ",
              columns: ["البيان", "المبلغ"],
              rows: ledgerLines.map((line) => [line.label, line.amount]),
              numericFrom: 1,
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
