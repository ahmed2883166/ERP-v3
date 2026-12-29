// ربحية كل فاتورة بيع مرحّلة: صافي قبل الضريبة ناقص تكلفة بنودها.
// كل رقم من الخادم كما هو — لا جمع ولا حساب في الواجهة؛ الإجماليات تأتي من
// نتيجة الخدمة نفسها (total_net_sales / total_cogs / total_gross_profit).
// مستخدم بلا صلاحية عرض التكلفة: التكلفة والربح والهامش تُخفى ولا تُصفَّر.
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

interface InvoiceProfitRow {
  invoice_id: number;
  number: string;
  invoice_date: string;
  customer_id: number | null;
  customer_name: string;
  net_sales: string;
  tax: string;
  cogs: string | null;
  gross_profit: string | null;
  gross_margin_pct: string | null;
}

interface InvoiceProfitData {
  date_from: string;
  date_to: string;
  with_cost: boolean;
  rows: InvoiceProfitRow[];
  total_net_sales: string;
  total_cogs: string | null;
  total_gross_profit: string | null;
}

function fmtPct(value: string | null): string {
  if (value == null) return "—";
  return `${Number(value).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}%`;
}

export function SalesByInvoicePage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });

  const query = `company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`;
  const rep = useLoad<InvoiceProfitData>(
    () => apiGet<InvoiceProfitData>(`/reports/sales-by-invoice/?${query}`),
    [companyId, applied.from, applied.to],
  );
  const report = rep.data;
  const withCost = report?.with_cost ?? true;

  const columns: DataTableColumn<InvoiceProfitRow>[] = [
    { key: "number", header: "رقم الفاتورة", className: "nowrap", width: "9rem", render: (row) => row.number },
    { key: "invoice_date", header: "التاريخ", className: "nowrap", width: "7rem", render: (row) => fmtDateDMY(row.invoice_date) },
    { key: "customer_name", header: "العميل", text: true, render: (row) => row.customer_name || "—" },
    { key: "net_sales", header: "صافي المبيعات", numeric: true, render: (row) => fmtMoney(row.net_sales) },
    { key: "tax", header: "الضريبة", numeric: true, render: (row) => fmtMoney(row.tax) },
    ...(withCost
      ? ([
          { key: "cogs", header: "التكلفة", numeric: true, render: (row: InvoiceProfitRow) => (row.cogs == null ? "—" : fmtMoney(row.cogs)) },
          {
            key: "gross_profit",
            header: "إجمالي الربح",
            numeric: true,
            render: (row: InvoiceProfitRow) => (row.gross_profit == null ? "—" : fmtMoney(row.gross_profit)),
          },
          {
            key: "gross_margin_pct",
            header: "الهامش",
            numeric: true,
            render: (row: InvoiceProfitRow) => fmtPct(row.gross_margin_pct),
          },
        ] as DataTableColumn<InvoiceProfitRow>[])
      : []),
  ];

  const footer = [
    "الإجمالي",
    null,
    null,
    fmtMoney(report?.total_net_sales ?? "0"),
    null,
    ...(withCost
      ? [
          report?.total_cogs == null ? "—" : fmtMoney(report.total_cogs),
          report?.total_gross_profit == null ? "—" : fmtMoney(report.total_gross_profit),
          null,
        ]
      : []),
  ];

  const printColumns = ["رقم الفاتورة", "التاريخ", "العميل", "صافي المبيعات", "الضريبة"];
  if (withCost) printColumns.push("التكلفة", "إجمالي الربح", "الهامش");

  return (
    <div>
      <PageHeader
        title="ربحية الفواتير"
        subtitle="صافي كل فاتورة بيع مرحّلة ناقص تكلفة بنودها — لتفريق الفاتورة الخاسرة عن العميل الرابح"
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
      <Card title="الفواتير">
        <ReportToolbar path="/reports/sales-by-invoice/" query={query} disabled={!report} onPrint={() => setShowPrint(true)} />
        {report && !withCost && (
          <div className="notice-box">
            التكلفة والربح والهامش تحتاج صلاحية عرض التكلفة (retail:view_cost) — الإيراد والضريبة معروضان.
          </div>
        )}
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
                <span>إجمالي صافي المبيعات</span>
                <strong>{fmtMoney(report.total_net_sales)}</strong>
              </div>
              {withCost && (
                <>
                  <div className="kpi">
                    <span>إجمالي التكلفة</span>
                    <strong>{report.total_cogs == null ? "—" : fmtMoney(report.total_cogs)}</strong>
                  </div>
                  <div className="kpi">
                    <span>إجمالي الربح</span>
                    <strong>{report.total_gross_profit == null ? "—" : fmtMoney(report.total_gross_profit)}</strong>
                  </div>
                </>
              )}
            </div>
            {report.rows.length === 0 ? (
              <p className="muted">لا توجد فواتير مرحّلة في الفترة.</p>
            ) : (
              <DataTable
                columns={columns}
                rows={report.rows}
                rowKey={(row) => row.invoice_id}
                searchable={false}
                footer={footer}
              />
            )}
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="sales_by_invoice"
          title="ربحية الفواتير"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note="صافي الفاتورة قبل الضريبة ناقص تكلفة بنودها. الهامش فارغ عند صافي غير موجب."
          sections={[
            {
              columns: printColumns,
              rows: report.rows.map((row) => {
                const base = [row.number, fmtDateDMY(row.invoice_date), row.customer_name || "—", fmtMoney(row.net_sales), fmtMoney(row.tax)];
                if (withCost) {
                  base.push(row.cogs == null ? "—" : fmtMoney(row.cogs));
                  base.push(row.gross_profit == null ? "—" : fmtMoney(row.gross_profit));
                  base.push(fmtPct(row.gross_margin_pct));
                }
                return base;
              }),
              totalRow: footer.map((cell) => (cell == null ? "" : String(cell))),
              numericFrom: 3,
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
