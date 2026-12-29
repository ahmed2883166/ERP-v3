// تقرير العلاوات: سطر لكل موظف شمله قرار زيادة مُطبَّق — الراتب قبل وبعد
// والزيادة وتاريخ السريان (أول يوم من شهر سريان القرار، لا قبله).
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney, type Department, type Employee } from "../../api";
import { useAuth } from "../../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { EmptyState } from "../../components/EmptyState";
import { ReportEmpty } from "../../components/ReportEmpty";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { fmtDateArLong, fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";

interface IncreaseRow {
  employee_id: number;
  employee_code: string;
  employee_name: string;
  department_name: string;
  branch_name: string;
  contract_type: string;
  contract_type_label: string;
  previous_salary: string;
  increase: string;
  new_salary: string;
  effective_date: string;
  decision_id: number;
  decision_title: string;
  increase_type: string;
  increase_type_label: string;
  decision_value: string;
}

interface IncreaseData {
  company: number;
  date_from: string;
  date_to: string;
  branch_id: number | null;
  branch_name: string;
  rows: IncreaseRow[];
  totals: {
    previous: string;
    increase: string;
    new: string;
    lines: number;
    employee_count: number;
    decision_count: number;
  };
  basis_note: string;
}

// نفس قيم حقل نوع العقد في الخادم — الفلتر يطابق اللقطة المخزّنة في السطر.
const CONTRACT_TYPES = [
  { value: "permanent", label: "دائم" },
  { value: "fixed", label: "محدد المدة" },
  { value: "temporary", label: "مؤقت" },
  { value: "part_time", label: "دوام جزئي" },
];

export default function SalaryIncreaseReportPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });
  const [employee, setEmployee] = useState("");
  const [department, setDepartment] = useState("");
  const [contractType, setContractType] = useState("");
  const [showPrint, setShowPrint] = useState(false);

  const employees = useLoad<Employee[]>(
    () => apiGet<Employee[]>(`/hr/employees/?company=${companyId}`),
    [companyId],
  );
  const departments = useLoad<Department[]>(
    () => apiGet<Department[]>(`/hr/departments/?company=${companyId}`),
    [companyId],
  );

  const query =
    `company=${companyId}&date_from=${applied.from}&date_to=${applied.to}` +
    (employee ? `&employee=${employee}` : "") +
    (department ? `&department=${department}` : "") +
    (contractType ? `&contract_type=${contractType}` : "");

  const rep = useLoad<IncreaseData>(() => apiGet<IncreaseData>(`/reports/salary-increase-report/?${query}`), [query]);
  const report = rep.data;

  return (
    <div>
      <PageHeader
        title="تقرير العلاوات"
        subtitle="الزيادات المطبَّقة على الرواتب: الراتب قبل والزيادة والراتب بعد وتاريخ السريان"
      />
      <Card title="الفلاتر">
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
          <label className="field">
            <span>القسم</span>
            <select value={department} onChange={(e) => setDepartment(e.target.value)}>
              <option value="">كل الأقسام</option>
              {(departments.data ?? []).map((row) => (
                <option key={row.id} value={row.id}>
                  {row.name_ar}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>نوع العقد</span>
            <select value={contractType} onChange={(e) => setContractType(e.target.value)}>
              <option value="">الكل</option>
              {CONTRACT_TYPES.map((row) => (
                <option key={row.value} value={row.value}>
                  {row.label}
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
          path="/reports/salary-increase-report/"
          query={query}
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
          <ReportEmpty from={applied.from} to={applied.to} hint="لا توجد علاوات مطبَّقة بسريان في هذه الفترة." />
        ) : (
          <>
            {report.branch_name && <p className="muted small">الفرع: {report.branch_name}</p>}
            <DataTable
              columns={[
                {
                  key: "employee",
                  header: "الموظف",
                  emphasis: "name",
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
                { key: "contract_type_label", header: "نوع العقد" },
                { key: "previous_salary", header: "الراتب قبل", numeric: true, render: (r) => fmtMoney(r.previous_salary) },
                { key: "increase", header: "الزيادة", numeric: true, emphasis: "total", render: (r) => fmtMoney(r.increase) },
                { key: "new_salary", header: "الراتب بعد", numeric: true, render: (r) => fmtMoney(r.new_salary) },
                { key: "effective_date", header: "تاريخ السريان", render: (r) => fmtDateArLong(r.effective_date) },
              ]}
              rows={report.rows}
              rowKey={(r) => `${r.decision_id}-${r.employee_id}`}
              searchable={false}
              tableClassName="table--mobile-cards"
              renderDetailRow={(r) => (
                <div className="muted small">
                  القرار: {r.decision_title} · {r.increase_type_label} {fmtMoney(r.decision_value)}
                  {r.department_name ? ` · القسم: ${r.department_name}` : ""}
                </div>
              )}
              footer={[
                `الإجمالي (${report.totals.employee_count} موظف · ${report.totals.decision_count} قرار)`,
                "",
                fmtMoney(report.totals.previous),
                fmtMoney(report.totals.increase),
                fmtMoney(report.totals.new),
                "",
              ]}
            />
            <p className="muted small">{report.basis_note}</p>
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="salary_increase_report"
          title="تقرير العلاوات"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note={report.basis_note}
          sections={[
            {
              columns: ["الكود", "الموظف", "نوع العقد", "الراتب قبل", "الزيادة", "الراتب بعد", "تاريخ السريان"],
              rows: report.rows.map((r) => [
                r.employee_code,
                r.employee_name,
                r.contract_type_label,
                fmtMoney(r.previous_salary),
                fmtMoney(r.increase),
                fmtMoney(r.new_salary),
                fmtDateArLong(r.effective_date),
              ]),
              totalRow: [
                "",
                `الإجمالي (${report.totals.employee_count} موظف)`,
                "",
                fmtMoney(report.totals.previous),
                fmtMoney(report.totals.increase),
                fmtMoney(report.totals.new),
                "",
              ],
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
