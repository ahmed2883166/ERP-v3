// ملخص ضريبة المبيعات والمشتريات (من النواة).
// ضريبة المخرجات من فواتير المبيعات المرحّلة ناقص المرتجعات، وضريبة
// المدخلات من فواتير الشراء المرحّلة ناقص المرتجعات، والصافي المستحق
// (سالب = رصيد دائن مرحّل)، مع تفصيل شهري.
import { useState } from "react";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  type Company,
} from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";
import { ReportExport } from "../../components/ReportExport";
import { DateInput } from "../../components/DateInput";

interface TaxMonth {
  month: string;
  output_tax: string;
  input_tax: string;
  net: string;
}

interface SalesTaxData {
  company: number;
  country: string;
  country_name_ar: string;
  date_from: string;
  date_to: string;
  note_ar: string;
  output: {
    sales_invoices: number;
    sales_subtotal: string;
    sales_tax: string;
    sales_returns: number;
    sales_returns_tax: string;
    net_output_tax: string;
  };
  input: {
    purchase_invoices: number;
    purchase_subtotal: string;
    purchase_tax: string;
    purchase_tax_recoverable?: string;
    purchase_tax_non_recoverable?: string;
    purchase_returns: number;
    purchase_returns_tax: string;
    net_input_tax: string;
  };
  net_payable: string;
  net_is_credit: boolean;
  monthly: TaxMonth[];
  branch_id?: number | null;
  branch_name?: string | null;
  branch_scope_note_ar?: string;
}

export function SalesTaxPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [showPrint, setShowPrint] = useState(false);
  const [dateTo, setDateTo] = useState(today());
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });
  const rep = useLoad(async () => {
    const [report, companies] = await Promise.all([
      apiGet<SalesTaxData>(
        `/reports/sales-tax/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`,
      ),
      apiGet<Company[]>(`/core/companies/`),
    ]);
    const company = companies.find((c) => c.id === companyId);
    return { report, country: company?.country ?? report.country };
  }, [companyId, applied.from, applied.to]);
  const report = rep.data?.report;
  return (
    <div>
      <PageHeader
        title="ضريبة المبيعات والمشتريات"
        subtitle={
          rep.data?.country === "SA"
            ? "السعودية — من الفواتير المرحّلة فقط"
            : "مصر — من الفواتير المرحّلة فقط"
        }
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
            <ReportExport
              path="/reports/sales-tax/"
              query={`company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`}
              disabled={!report}
            />
            <button
              className="btn btn-primary"
              type="button"
              onClick={() => setApplied({ from: dateFrom, to: dateTo })}
            >
              عرض
            </button>
          </div>
        </div>
      </Card>
      <Card title="الملخص">
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !report ? (
          <p className="muted">لا توجد بيانات.</p>
        ) : (
          <>
            {report.branch_scope_note_ar && (
              <div className={report.branch_id ? "notice-box" : "muted"}>
                {report.branch_scope_note_ar}
                {report.branch_id && report.branch_name ? ` (الفرع: ${report.branch_name})` : ""}
              </div>
            )}
            {report.net_is_credit ? (
              <div className="success-box">
                رصيد دائن مرحّل: {fmtMoney(report.net_payable)} — ضريبة المدخلات
                أكبر من ضريبة المخرجات في هذه الفترة.
              </div>
            ) : (
              <div className="success-box">
                صافي الضريبة المستحقة: {fmtMoney(report.net_payable)}
              </div>
            )}
            <div className="row-actions no-print" style={{ marginBottom: "0.75rem" }}>
              <button type="button" className="btn btn-outline-secondary" onClick={() => setShowPrint(true)}>
                طباعة التقرير
              </button>
            </div>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>البند</th>
                    <th>العدد</th>
                    <th>قبل الضريبة</th>
                    <th>الضريبة</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td>فواتير المبيعات</td>
                    <td>{report.output.sales_invoices}</td>
                    <td>{fmtMoney(report.output.sales_subtotal)}</td>
                    <td>{fmtMoney(report.output.sales_tax)}</td>
                  </tr>
                  <tr>
                    <td>مرتجعات المبيعات</td>
                    <td>{report.output.sales_returns}</td>
                    <td>—</td>
                    <td>− {fmtMoney(report.output.sales_returns_tax)}</td>
                  </tr>
                  <tr>
                    <td>
                      <strong>صافي ضريبة المخرجات</strong>
                    </td>
                    <td colSpan={2}>—</td>
                    <td>
                      <strong>{fmtMoney(report.output.net_output_tax)}</strong>
                    </td>
                  </tr>
                  <tr>
                    <td>فواتير الشراء</td>
                    <td>{report.input.purchase_invoices}</td>
                    <td>{fmtMoney(report.input.purchase_subtotal)}</td>
                    <td>{fmtMoney(report.input.purchase_tax)}</td>
                  </tr>
                  <tr>
                    <td>مرتجعات الموردين</td>
                    <td>{report.input.purchase_returns}</td>
                    <td>—</td>
                    <td>− {fmtMoney(report.input.purchase_returns_tax)}</td>
                  </tr>
                  {report.input.purchase_tax_non_recoverable &&
                    Number(report.input.purchase_tax_non_recoverable) !== 0 && (
                      <tr>
                        <td>منها: ضريبة غير قابلة للاسترداد (تكلفة، لا تدخل الإقرار)</td>
                        <td colSpan={2}>—</td>
                        <td>{fmtMoney(report.input.purchase_tax_non_recoverable)}</td>
                      </tr>
                    )}
                  <tr>
                    <td>
                      <strong>صافي ضريبة المدخلات</strong>
                    </td>
                    <td colSpan={2}>—</td>
                    <td>
                      <strong>{fmtMoney(report.input.net_input_tax)}</strong>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p className="muted">{report.note_ar}</p>
          </>
        )}
      </Card>
      <Card title="التفصيل الشهري">
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !report || report.monthly.length === 0 ? (
          <p className="muted">لا توجد فواتير مرحّلة في هذه الفترة.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الشهر</th>
                  <th>ضريبة المخرجات</th>
                  <th>ضريبة المدخلات</th>
                  <th>الصافي</th>
                </tr>
              </thead>
              <tbody>
                {report.monthly.map((m) => (
                  <tr key={m.month}>
                    <td>{m.month}</td>
                    <td>{fmtMoney(m.output_tax)}</td>
                    <td>{fmtMoney(m.input_tax)}</td>
                    <td>{fmtMoney(m.net)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="sales_tax"
          title="تقرير ضريبة المبيعات والمشتريات"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note={report.note_ar}
          sections={[
            {
              columns: ["البند", "العدد", "قبل الضريبة", "الضريبة"],
              rows: [
                ["فواتير البيع", report.output.sales_invoices, fmtMoney(report.output.sales_subtotal), fmtMoney(report.output.sales_tax)],
                ["مردودات البيع", report.output.sales_returns, "", fmtMoney(report.output.sales_returns_tax)],
                ["صافي ضريبة المخرجات", "", "", fmtMoney(report.output.net_output_tax)],
                ["فواتير الشراء", report.input.purchase_invoices, fmtMoney(report.input.purchase_subtotal), fmtMoney(report.input.purchase_tax)],
                ["مردودات الشراء", report.input.purchase_returns, "", fmtMoney(report.input.purchase_returns_tax)],
                ["صافي ضريبة المدخلات", "", "", fmtMoney(report.input.net_input_tax)],
              ],
              totalRow: [report.net_is_credit ? "رصيد دائن يُسترد" : "الصافي المستحق للمصلحة", "", "", fmtMoney(report.net_payable)],
            },
            ...(report.monthly.length
              ? [{
                  title: "التوزيع الشهري",
                  columns: ["الشهر", "ضريبة المخرجات", "ضريبة المدخلات", "الصافي"],
                  rows: report.monthly.map((m) => [m.month, fmtMoney(m.output_tax), fmtMoney(m.input_tax), fmtMoney(m.net)]),
                }]
              : []),
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}

    </div>
  );
}
