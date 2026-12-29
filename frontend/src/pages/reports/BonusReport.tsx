// تقرير المكافآت: سطر لكل مكافأة موظف داخل دورة مكافآت.
// الفترة على فترة الصرف المستهدفة للدورة (الشهر اللي المكافأة تتحسب فيه)،
// والأرقام من سطور المكافأة المخزّنة نفسها — لا إعادة حساب.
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
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";

interface Branch {
  id: number;
  name: string;
}

interface BonusRow {
  employee_id: number;
  employee_code: string;
  employee_name: string;
  department_name: string;
  branch_name: string;
  calculation: string;
  calculation_label: string;
  component_name: string;
  basic: string;
  amount: string;
  run_id: number;
  run_title: string;
  run_status: string;
  run_status_label: string;
  target_period_start: string;
  target_period_end: string;
  included_cycle_name: string;
}

interface BonusData {
  company: number;
  date_from: string;
  date_to: string;
  branch_id: number | null;
  branch_name: string;
  rows: BonusRow[];
  totals: { amount: string; lines: number; employee_count: number; run_count: number };
  basis_note: string;
}

const CALCULATIONS = [
  { value: "fixed", label: "مبلغ ثابت" },
  { value: "percent_basic", label: "نسبة من الأساسي" },
];

const STATUSES = [
  { value: "draft", label: "مسودة" },
  { value: "approved", label: "معتمدة — بانتظار دورة مرتبات" },
  { value: "included", label: "أُدرجت في المرتبات" },
  { value: "cancelled", label: "ملغاة" },
];

export default function BonusReportPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });
  const [employee, setEmployee] = useState("");
  const [department, setDepartment] = useState("");
  const [branch, setBranch] = useDefaultBranch();
  const [calculation, setCalculation] = useState("");
  const [status, setStatus] = useState("");
  const [showPrint, setShowPrint] = useState(false);

  const employees = useLoad<Employee[]>(
    () => apiGet<Employee[]>(`/hr/employees/?company=${companyId}`),
    [companyId],
  );
  const departments = useLoad<Department[]>(
    () => apiGet<Department[]>(`/hr/departments/?company=${companyId}`),
    [companyId],
  );
  const branches = useLoad<Branch[]>(
    () => apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );

  const query =
    `company=${companyId}&date_from=${applied.from}&date_to=${applied.to}` +
    (employee ? `&employee=${employee}` : "") +
    (department ? `&department=${department}` : "") +
    (branch ? `&branch=${branch}` : "") +
    (calculation ? `&calculation=${calculation}` : "") +
    (status ? `&status=${status}` : "");

  const rep = useLoad<BonusData>(() => apiGet<BonusData>(`/reports/bonus-report/?${query}`), [query]);
  const report = rep.data;

  return (
    <div>
      <PageHeader
        title="تقرير المكافآت"
        subtitle="كل مكافأة موظف داخل دورة مكافآت: النوع والأساس والمبلغ والدورة وحالتها"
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
            <span>الفرع</span>
            <select value={branch} onChange={(e) => setBranch(e.target.value)}>
              <option value="">كل الفروع</option>
              {(branches.data ?? []).map((row) => (
                <option key={row.id} value={row.id}>
                  {row.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>نوع المكافأة</span>
            <select value={calculation} onChange={(e) => setCalculation(e.target.value)}>
              <option value="">الكل</option>
              {CALCULATIONS.map((row) => (
                <option key={row.value} value={row.value}>
                  {row.label}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>الحالة</span>
            <select value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">الكل</option>
              {STATUSES.map((row) => (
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
        <ReportToolbar path="/reports/bonus-report/" query={query} disabled={!report} onPrint={() => setShowPrint(true)} />
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !report ? (
          <EmptyState title="لا توجد بيانات." />
        ) : report.rows.length === 0 ? (
          <ReportEmpty from={applied.from} to={applied.to} hint="لا توجد مكافآت في هذه الفترة بهذه الفلاتر." />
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
                { key: "calculation_label", header: "النوع" },
                {
                  key: "basic",
                  header: "الأساس",
                  numeric: true,
                  render: (r) => (r.basic ? fmtMoney(r.basic) : "—"),
                },
                { key: "amount", header: "المبلغ", numeric: true, emphasis: "total", render: (r) => fmtMoney(r.amount) },
                { key: "run_title", header: "الدورة" },
                { key: "run_status_label", header: "الحالة" },
              ]}
              rows={report.rows}
              rowKey={(r) => `${r.run_id}-${r.employee_id}`}
              searchable={false}
              tableClassName="table--mobile-cards"
              renderDetailRow={(r) => (
                <div className="muted small">
                  البند: {r.component_name || "—"}
                  {r.target_period_start && r.target_period_end
                    ? ` · فترة الصرف: ${fmtPeriodArLong(r.target_period_start, r.target_period_end)}`
                    : ""}
                  {r.included_cycle_name ? ` · أُدرجت في دورة: ${r.included_cycle_name}` : ""}
                </div>
              )}
              footer={[
                `الإجمالي (${report.totals.employee_count} موظف · ${report.totals.run_count} دورة)`,
                "",
                "",
                fmtMoney(report.totals.amount),
                "",
                "",
              ]}
            />
            <p className="muted small">{report.basis_note}</p>
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="bonus_report"
          title="تقرير المكافآت"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note={report.basis_note}
          sections={[
            {
              columns: ["الكود", "الموظف", "النوع", "الأساس", "المبلغ", "الدورة", "الحالة"],
              rows: report.rows.map((r) => [
                r.employee_code,
                r.employee_name,
                r.calculation_label,
                r.basic ? fmtMoney(r.basic) : "—",
                fmtMoney(r.amount),
                r.run_title,
                r.run_status_label,
              ]),
              totalRow: [
                "",
                `الإجمالي (${report.totals.employee_count} موظف)`,
                "",
                "",
                fmtMoney(report.totals.amount),
                "",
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
