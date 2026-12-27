import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney, type Employee } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad,
  DataTable,
} from "../../components/ui";
import { fmtDateDMY } from "../../dates";
import { DOCUMENT_STATUS_AR, labelOf } from "../../labels";

// الكشف السنوي المجمّع للموظف — قابل للطباعة (فجوة HR 11).

interface Ledger {
  employee: { code: string; full_name_ar: string; hire_date: string; status: string };
  year: number;
  salary_at_year_start: string;
  salary_at_year_end: string;
  salary_history: { effective_date: string; previous_salary: string; new_salary: string; change_type: string; reason: string }[];
  monthly_payroll: { month: number; period_start: string; period_end: string; basic_salary: string; earnings: string; deductions: string; net: string; company_cost: string }[];
  payroll_totals: { earnings: string; deductions: string; net: string; company_cost: string };
  leave_taken: Record<string, string>;
  leave_balance: Record<string, { entitlement: string; used: string; remaining: string }>;
  loans: { reference: string; issue_date: string; principal: string; outstanding_balance: string; status: string }[];
  loan_repayments_total: string;
  loans_outstanding_total: string;
  bonuses: { date: string; amount: string; reason: string; source: string }[];
  bonuses_total: string;
  disciplinary: { date: string; action: string; description: string; deduction_amount: string | null }[];
  eos_accrual: { as_of: string; years_of_service: string; months_due: string; accrued_total: string; accrued_during_year: string };
}

const LEAVE_KINDS: Record<string, string> = {
  annual: "سنوية", sick: "مرضية", emergency: "عارضة", unpaid: "بدون راتب",
};

export default function AnnualLedgerPage({ embedded = false }: { embedded?: boolean } = {}) {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [employee, setEmployee] = useState("");
  const [year, setYear] = useState(String(new Date().getFullYear()));

  const employees = useLoad<Employee[]>(() => apiGet(`/hr/employees/?company=${companyId}`), [companyId]);
  const ledger = useLoad<Ledger | null>(
    () => (employee ? apiGet(`/hr/employees/${employee}/annual-ledger/?year=${year}`) : Promise.resolve(null)),
    [employee, year],
  );
  const data = ledger.data;

  return (
    <div>
      {!embedded && (
        <PageHeader title="الكشف السنوي للموظف" subtitle="رواتب وإجازات وسلف ومكافآت وجزاءات واستحقاق نهاية خدمة في كشف واحد" />
      )}
      <Card title="اختيار الموظف والسنة">
        <div className="form-grid">
          <label className="field"><span>الموظف</span>
            <select value={employee} onChange={(e) => setEmployee(e.target.value)}>
              <option value="">— اختر الموظف —</option>
              {(employees.data ?? []).map((emp) => (
                <option key={emp.id} value={String(emp.id)}>{emp.full_name_ar} ({emp.code})</option>
              ))}
            </select></label>
          <label className="field"><span>السنة</span>
            <input type="number" value={year} onChange={(e) => setYear(e.target.value)} /></label>
          <div className="form-actions">
            <button type="button" className="btn" disabled={!data} onClick={() => window.print()}>طباعة الكشف</button>
          </div>
        </div>
      </Card>
      {ledger.loading ? <Loading /> : ledger.error ? <ErrorBox message={ledger.error} /> : data ? (
        <>
          <Card title={`كشف ${data.employee.full_name_ar} (${data.employee.code}) — سنة ${data.year}`}>
            <p className="muted">
              تاريخ التعيين: {fmtDateDMY(data.employee.hire_date)} — الراتب أول السنة: {fmtMoney(data.salary_at_year_start)} —
              الراتب آخر السنة: {fmtMoney(data.salary_at_year_end)}
            </p>
            <h3 className="card-subtitle">تاريخ تغييرات الراتب</h3>
            <DataTable
              columns={[
                {
                  key: "c1",
                  header: "السريان",
                  numeric: true,
                  className: "nowrap",
                  render: (h) => fmtDateDMY(h.effective_date),
                },
                {
                  key: "c2",
                  header: "السابق",
                  numeric: true,
                  render: (h) => fmtMoney(h.previous_salary),
                },
                {
                  key: "c3",
                  header: "الجديد",
                  numeric: true,
                  render: (h) => fmtMoney(h.new_salary),
                },
                {
                  key: "c4",
                  header: "السبب",
                  render: (h) => h.reason || h.change_type,
                },
              ]}
              rows={data.salary_history}
              rowKey={(_h, i) => i}
  tableClassName="table--mobile-cards"
/>
            <h3 className="card-subtitle">المرتبات الشهرية</h3>
            <DataTable
              columns={[
                { key: "c1", header: "الفترة", className: "nowrap", render: (m) => `${m.period_start} — ${m.period_end}` },
                { key: "c2", header: "الأساسي", numeric: true, render: (m) => fmtMoney(m.basic_salary) },
                { key: "c3", header: "الاستحقاقات", numeric: true, render: (m) => fmtMoney(m.earnings) },
                { key: "c4", header: "الاستقطاعات", numeric: true, render: (m) => fmtMoney(m.deductions) },
                { key: "c5", header: "الصافي", numeric: true, render: (m) => fmtMoney(m.net) },
                { key: "c6", header: "تكلفة الشركة", numeric: true, render: (m) => fmtMoney(m.company_cost) },
              ]}
              rows={data.monthly_payroll}
              rowKey={(_m, i) => i}
              footer={[
                "الإجمالي",
                "",
                fmtMoney(data.payroll_totals.earnings),
                fmtMoney(data.payroll_totals.deductions),
                fmtMoney(data.payroll_totals.net),
                fmtMoney(data.payroll_totals.company_cost),
              ]}
              tableClassName="table--mobile-cards"
            />
            <h3 className="card-subtitle">الإجازات</h3>
            <DataTable
              columns={[
                { key: "c1", header: "النوع", render: (r) => LEAVE_KINDS[r.kind] ?? r.kind },
                { key: "c2", header: "الاستحقاق", numeric: true, render: (r) => r.entitlement },
                { key: "c3", header: "المستخدم", numeric: true, render: (r) => r.used },
                { key: "c4", header: "المتبقي", numeric: true, render: (r) => r.remaining },
              ]}
              rows={Object.entries(data.leave_balance).map(([kind, b]) => ({ kind, ...b }))}
              rowKey={(r) => r.kind}
              tableClassName="table--mobile-cards"
            />
            <h3 className="card-subtitle">السلف</h3>
            <DataTable
              columns={[
                {
                  key: "c1",
                  header: "المرجع",
                  numeric: true,
                  className: "nowrap",
                  render: (l) => l.reference,
                },
                {
                  key: "c2",
                  header: "الصرف",
                  render: (l) => fmtDateDMY(l.issue_date),
                },
                {
                  key: "c3",
                  header: "الأصل",
                  numeric: true,
                  render: (l) => fmtMoney(l.principal),
                },
                {
                  key: "c4",
                  header: "المتبقي",
                  numeric: true,
                  render: (l) => fmtMoney(l.outstanding_balance),
                },
                {
                  key: "c5",
                  header: "الحالة",
                  render: (l) => labelOf(DOCUMENT_STATUS_AR, l.status),
                },
              ]}
              rows={data.loans}
              rowKey={(_l, i) => i}
  tableClassName="table--mobile-cards"
/>
            <p className="muted">مسدد خلال السنة: {fmtMoney(data.loan_repayments_total)} — إجمالي المتبقي: {fmtMoney(data.loans_outstanding_total)}</p>
            <h3 className="card-subtitle">المكافآت (الإجمالي {fmtMoney(data.bonuses_total)})</h3>
            <DataTable
              columns={[
                {
                  key: "c1",
                  header: "التاريخ",
                  className: "nowrap",
                  render: (b) => fmtDateDMY(b.date),
                },
                {
                  key: "c2",
                  header: "المبلغ",
                  numeric: true,
                  render: (b) => fmtMoney(b.amount),
                },
                { key: "c3", header: "السبب", render: (b) => b.reason },
              ]}
              rows={data.bonuses}
              rowKey={(_b, i) => i}
  tableClassName="table--mobile-cards"
/>
            <h3 className="card-subtitle">الجزاءات</h3>
            <DataTable
              columns={[
                {
                  key: "c1",
                  header: "التاريخ",
                  numeric: true,
                  className: "nowrap",
                  render: (d) => fmtDateDMY(d.date),
                },
                { key: "c2", header: "الإجراء", render: (d) => d.action },
                { key: "c3", header: "الوصف", render: (d) => d.description },
                {
                  key: "c4",
                  header: "الخصم",
                  numeric: true,
                  render: (d) => d.deduction_amount ? fmtMoney(d.deduction_amount) : "—",
                },
              ]}
              rows={data.disciplinary}
              rowKey={(_d, i) => i}
  tableClassName="table--mobile-cards"
/>
            <h3 className="card-subtitle">استحقاق مكافأة نهاية الخدمة</h3>
            <p className="muted">
              حتى {fmtDateDMY(data.eos_accrual.as_of)}: خدمة {data.eos_accrual.years_of_service} سنة —
              {data.eos_accrual.months_due} شهر مستحق — إجمالي الاستحقاق {fmtMoney(data.eos_accrual.accrued_total)} —
              المستحق خلال السنة {fmtMoney(data.eos_accrual.accrued_during_year)}.
            </p>
          </Card>
        </>
      ) : (
        <Card><p className="muted">اختر موظفًا لعرض كشفه السنوي.</p></Card>
      )}
    </div>
  );
}
