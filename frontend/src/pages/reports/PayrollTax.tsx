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
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportEmpty } from "../../components/ReportEmpty";
import { ReportPrint } from "../../components/ReportPrint";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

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
        title="تقرير ضريبة كسب العمل"
        subtitle={
          (country === "SA"
            ? "السعودية — لا ضريبة دخل على الرواتب"
            : "مصر — قانون 7 لسنة 2024 (من دورات المرتبات المعتمدة فقط)") +
          " · الإعفاء والشرائح تُعدَّل من «إعدادات ضريبة المرتبات»"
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
            <Button variant="primary" type="button" onClick={() => setApplied({ from: dateFrom, to: dateTo })}
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="النتيجة">
        <ReportToolbar
          path="/reports/payroll-tax/"
          query={`company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`}
          disabled={!report}
          onPrint={() => setShowPrint(true)}
        />

        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !report ? (
          <EmptyState title="لا توجد بيانات." />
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
            <DataTable
              columns={[
                {
                  key: "employee",
                  header: "الموظف",
                  emphasis: "name",
                  render: (r) => r.employee_name,
                  secondary: (r) => r.employee_code,
                },
                {
                  key: "period",
                  header: "الدورة",
                  className: "nowrap",
                  width: "9rem",
                  render: (r) => `${r.period_start} ← ${r.period_end}`,
                },
                { key: "gross", header: "إجمالي الاستحقاقات", numeric: true, render: (r) => fmtMoney(r.gross) },
                {
                  key: "taxable_base",
                  header: "الوعاء الضريبي الشهري",
                  numeric: true,
                  render: (r) => (r.taxable_base == null ? "—" : fmtMoney(r.taxable_base)),
                },
                { key: "tax", header: "الضريبة الشهرية", numeric: true, render: (r) => fmtMoney(r.tax) },
                {
                  key: "net_pay",
                  header: "صافي المستحق",
                  numeric: true,
                  emphasis: "total",
                  render: (r) => fmtMoney(r.net_pay),
                },
              ]}
              rows={report.rows}
              rowKey={(r) => `${r.cycle_id}-${r.employee_code}`}
              searchable={false}
              footer={[
                `الإجمالي (${report.totals.employee_count} موظف — ${report.totals.cycle_count} دورة)`,
                null,
                fmtMoney(report.totals.gross),
                fmtMoney(report.totals.taxable_base),
                fmtMoney(report.totals.tax),
                fmtMoney(report.totals.net_pay),
              ]}
            />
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
