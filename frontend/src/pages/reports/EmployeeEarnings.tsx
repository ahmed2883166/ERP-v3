// بيان استحقاقات الموظفين: صف واحد لكل موظف — الأساسي · بدلات وحوافز · الإجمالي.
// الفترة حرة، والأرقام من الدورات الكاملة التي تقع داخل المدى (المرتب شهري):
// لو المدى داخل شهر واحد تُقرأ دورات الشهر كاملة ويُعلن ذلك فوق الجدول.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney, type Employee } from "../../api";
import { useAuth } from "../../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { EmptyState } from "../../components/EmptyState";
import { ReportEmpty } from "../../components/ReportEmpty";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";

interface EarningsRow {
  employee_id: number;
  employee_code: string;
  employee_name: string;
  basic: string;
  allowances: string;
  total: string;
  items: { name: string; amount: string }[];
}

interface EarningsData {
  company: number;
  date_from: string;
  date_to: string;
  basis: "cycles" | "whole_month" | "intersecting";
  branch_id?: number | null;
  branch_name?: string;
  cycle_ids: number[];
  rows: EarningsRow[];
  totals: { basic: string; allowances: string; total: string; employee_count: number };
}

export function EmployeeEarningsPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });
  const [employee, setEmployee] = useState("");
  const [showPrint, setShowPrint] = useState(false);

  const employees = useLoad<Employee[]>(
    () => apiGet<Employee[]>(`/hr/employees/?company=${companyId}`),
    [companyId],
  );
  const rep = useLoad<EarningsData>(
    () =>
      apiGet<EarningsData>(
        `/reports/employee-earnings/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}` +
          (employee ? `&employee=${employee}` : ""),
      ),
    [companyId, applied.from, applied.to, employee],
  );
  const report = rep.data;

  return (
    <div>
      <PageHeader
        title="بيان استحقاقات الموظفين"
        subtitle="الأساسي وبدلات وحوافز كل موظف وإجمالي ما استحقه عن الفترة — من دورات المرتبات المرحّلة"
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
          <label className="field">
            <span>الموظف</span>
            <select value={employee} onChange={(e) => setEmployee(e.target.value)}>
              <option value="">كل الموظفين</option>
              {(employees.data ?? []).map((row) => (
                <option key={row.id} value={row.id}>
                  {row.code} — {row.full_name_ar}
                </option>
              ))}
            </select>
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => setApplied({ from: dateFrom, to: dateTo })}>
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="النتيجة">
        <ReportToolbar
          path="/reports/employee-earnings/"
          query={
            `company=${companyId}&date_from=${applied.from}&date_to=${applied.to}` +
            (employee ? `&employee=${employee}` : "")
          }
          disabled={!report}
          onPrint={() => setShowPrint(true)}
        />
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !report ? (
          <EmptyState title="لا توجد بيانات." />
        ) : report.rows.length === 0 ? (
          <ReportEmpty
            from={applied.from}
            to={applied.to}
            hint="لا توجد دورات مرتبات مرحّلة في هذه الفترة — رحّل دورة أولًا أو وسّع الفترة."
          />
        ) : (
          <>
            {report.branch_name && (
              <p className="muted small">الفرع: {report.branch_name}</p>
            )}
            {report.basis === "whole_month" && (
              <p className="muted">
                الفترة المطلوبة داخل شهر واحد، والمرتب شهري: الأرقام لدورات الشهر كاملًا.
              </p>
            )}
            {report.basis === "intersecting" && (
              <div className="notice-box">
                الفترة تقطع أكثر من شهر، والمرتب شهري: الأرقام لدورات المرتبات التي تتقاطع مع الفترة
                كاملةً (مش أيامًا مقصوصة).
              </div>
            )}
            <DataTable
              columns={[
                {
                  key: "employee",
                  header: "الموظف",
                  emphasis: "name",
                  // الاسم والكود سطرين يلتفّا بدل ما يتقصّوا على الموبايل
                  // (وضع الكروت): سطر الكود الفرعي كان بيتقصّ ١٤px على ٣٩٠.
                  wrap: true,
                  render: (r) => (
                    <span>
                      {r.employee_name}
                      <span className="muted small" style={{ display: "block" }}>
                        {r.employee_code}
                      </span>
                    </span>
                  ),
                },
                { key: "basic", header: "الأساسي", numeric: true, render: (r) => fmtMoney(r.basic) },
                {
                  key: "allowances",
                  header: "بدلات وحوافز",
                  numeric: true,
                  render: (r) => fmtMoney(r.allowances),
                },
                {
                  key: "total",
                  header: "الإجمالي",
                  numeric: true,
                  emphasis: "total",
                  render: (r) => fmtMoney(r.total),
                },
              ]}
              rows={report.rows}
              rowKey={(r) => r.employee_id}
              searchable={false}
              tableClassName="table--mobile-cards"
              renderDetailRow={(r) =>
                r.items.length ? (
                  <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
                    {r.items.map((item) => (
                      <span key={item.name}>
                        {item.name}: <strong>{fmtMoney(item.amount)}</strong>
                      </span>
                    ))}
                  </div>
                ) : (
                  <div className="muted small">لا بنود استحقاق غير الأساسي في الفترة.</div>
                )
              }
              footer={[
                `الإجمالي العام (${report.totals.employee_count} موظف)`,
                fmtMoney(report.totals.basic),
                fmtMoney(report.totals.allowances),
                fmtMoney(report.totals.total),
              ]}
            />
            <p className="muted small">
              «الإجمالي» = الأساسي + بدلات وحوافز. حصة صاحب العمل في التأمينات بره الرقم: تُحمَّل على
              الشركة ولا تُخصم من الموظف.
            </p>
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="employee_earnings"
          title="بيان استحقاقات الموظفين"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          sections={[
            {
              columns: ["الكود", "الموظف", "الأساسي", "بدلات وحوافز", "الإجمالي"],
              rows: report.rows.map((r) => [
                r.employee_code,
                r.employee_name,
                fmtMoney(r.basic),
                fmtMoney(r.allowances),
                fmtMoney(r.total),
              ]),
              totalRow: [
                "",
                "الإجمالي العام",
                fmtMoney(report.totals.basic),
                fmtMoney(report.totals.allowances),
                fmtMoney(report.totals.total),
              ],
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
