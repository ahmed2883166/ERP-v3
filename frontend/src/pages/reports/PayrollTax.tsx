// تقرير ضريبة كسب العمل حسب البلد (من النواة).
// مصر: صف لكل موظف في كل دورة معتمدة (الإجمالي، الوعاء، الضريبة، الصافي).
// السعودية: لا ضريبة دخل على الرواتب — إشعار صريح بلا جدول صفري.
import { useState } from "react";
import { Link } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  type Company,
} from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportEmpty } from "../../components/ReportEmpty";
import { ReportPrint } from "../../components/ReportPrint";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";
import { ReportExport } from "../../components/ReportExport";
import { DateInput } from "../../components/DateInput";

interface TaxVersion {
  code: string;
  name_ar: string;
  law_reference: string;
  valid_from: string;
  valid_to: string | null;
  annual_personal_exemption: string;
}

interface PayrollTaxRow {
  employee_code: string;
  employee_name: string;
  cycle_id: number;
  period_start: string;
  period_end: string;
  tax_version: TaxVersion | null;
  gross: string;
  taxable_base: string | null;
  tax: string;
  net_pay: string;
}

interface PayrollTaxData {
  company: number;
  country: string;
  country_name_ar: string;
  date_from: string;
  date_to: string;
  has_income_tax: boolean;
  tax_law_reference: string;
  tax_table: TaxVersion | null;
  note_ar: string;
  rows: PayrollTaxRow[];
  totals: {
    gross: string;
    taxable_base: string;
    tax: string;
    net_pay: string;
    employee_count: number;
    cycle_count: number;
  };
}

export function PayrollTaxPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [showPrint, setShowPrint] = useState(false);
  const [dateTo, setDateTo] = useState(today());
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });
  const rep = useLoad(async () => {
    const [report, companies] = await Promise.all([
      apiGet<PayrollTaxData>(
        `/reports/payroll-tax/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`,
      ),
      apiGet<Company[]>(`/core/companies/`),
    ]);
    const company = companies.find((c) => c.id === companyId);
    return { report, country: company?.country ?? report.country };
  }, [companyId, applied.from, applied.to]);
  const report = rep.data?.report;
  const country = rep.data?.country;
  return (
    <div>
      <PageHeader
        title="ضريبة كسب العمل"
        subtitle={
          country === "SA"
            ? "السعودية — لا ضريبة دخل على الرواتب"
            : "مصر — قانون 7 لسنة 2024 (من دورات المرتبات المعتمدة فقط)"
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
              path="/reports/payroll-tax/"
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
      <Card title="النتيجة">
          <div className="row-actions no-print" style={{ marginBottom: "0.75rem" }}>
            <button type="button" className="btn btn-outline-secondary" onClick={() => setShowPrint(true)}>
              طباعة التقرير
            </button>
          </div>

        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !report ? (
          <p className="muted">لا توجد بيانات.</p>
        ) : !report.has_income_tax ? (
          <>
            <div className="success-box">
              لا تُطبق ضريبة دخل على رواتب الموظفين في السعودية.
            </div>
            <p className="muted">
              اشتراكات التأمينات (GOSI) في{" "}
              <Link to="/reports/social-insurance">تقرير التأمينات الاجتماعية</Link>.
            </p>
          </>
        ) : report.rows.length === 0 ? (
          <ReportEmpty from={applied.from} to={applied.to} hint="لا توجد دورات مرتبات معتمدة في هذه الفترة — اعتمد دورة مرتبات أولًا أو وسّع الفترة." />
        ) : (
          <>
            {report.tax_table && (
              <p className="muted">
                الجدول الساري: {report.tax_table.name_ar} — إعفاء شخصي سنوي{" "}
                {fmtMoney(report.tax_table.annual_personal_exemption)} — سارٍ من{" "}
                {report.tax_table.valid_from}
              </p>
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
                    <th>الموظف</th>
                    <th>الدورة</th>
                    <th>إجمالي الاستحقاقات</th>
                    <th>الوعاء الضريبي الشهري</th>
                    <th>الضريبة الشهرية</th>
                    <th>صافي المستحق</th>
                  </tr>
                </thead>
                <tbody>
                  {report.rows.map((r) => (
                    <tr key={`${r.cycle_id}-${r.employee_code}`}>
                      <td>
                        {r.employee_name} ({r.employee_code})
                      </td>
                      <td>
                        {r.period_start} ← {r.period_end}
                      </td>
                      <td>{fmtMoney(r.gross)}</td>
                      <td>{r.taxable_base == null ? "—" : fmtMoney(r.taxable_base)}</td>
                      <td>{fmtMoney(r.tax)}</td>
                      <td>{fmtMoney(r.net_pay)}</td>
                    </tr>
                  ))}
                </tbody>
                <tfoot>
                  <tr>
                    <td colSpan={2}>
                      <strong>
                        الإجمالي ({report.totals.employee_count} موظف —{" "}
                        {report.totals.cycle_count} دورة)
                      </strong>
                    </td>
                    <td>
                      <strong>{fmtMoney(report.totals.gross)}</strong>
                    </td>
                    <td>
                      <strong>{fmtMoney(report.totals.taxable_base)}</strong>
                    </td>
                    <td>
                      <strong>{fmtMoney(report.totals.tax)}</strong>
                    </td>
                    <td>
                      <strong>{fmtMoney(report.totals.net_pay)}</strong>
                    </td>
                  </tr>
                </tfoot>
              </table>
            </div>
            <p className="muted">{report.note_ar}</p>
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="payroll_tax"
          title="تقرير ضريبة كسب العمل"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note={report.note_ar}
          sections={[
            {
              columns: ["الموظف", "الدورة", "إجمالي الاستحقاقات", "الوعاء الضريبي", "الضريبة", "صافي المستحق"],
              rows: report.rows.map((r) => [
                `${r.employee_code} — ${r.employee_name}`,
                `${r.period_start} ← ${r.period_end}`,
                fmtMoney(r.gross),
                r.taxable_base == null ? "—" : fmtMoney(r.taxable_base),
                fmtMoney(r.tax),
                fmtMoney(r.net_pay),
              ]),
              totalRow: ["الإجمالي", `${report.totals.employee_count} موظف`, fmtMoney(report.totals.gross), fmtMoney(report.totals.taxable_base), fmtMoney(report.totals.tax), fmtMoney(report.totals.net_pay)],
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}

    </div>
  );
}
