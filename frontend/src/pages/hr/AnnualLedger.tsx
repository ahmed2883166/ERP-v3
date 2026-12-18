import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney, type Employee } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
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

export default function AnnualLedgerPage() {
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
      <PageHeader title="الكشف السنوي للموظف" subtitle="رواتب وإجازات وسلف ومكافآت وجزاءات واستحقاق نهاية خدمة في كشف واحد" />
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
            <div className="table-wrap"><table className="table">
              <thead><tr><th>السريان</th><th>السابق</th><th>الجديد</th><th>السبب</th></tr></thead>
              <tbody>
                {data.salary_history.map((h, i) => (
                  <tr key={i}><td className="num nowrap">{fmtDateDMY(h.effective_date)}</td><td className="num">{fmtMoney(h.previous_salary)}</td><td className="num">{fmtMoney(h.new_salary)}</td><td>{h.reason || h.change_type}</td></tr>
                ))}
              </tbody>
            </table></div>
            <h3 className="card-subtitle">المرتبات الشهرية</h3>
            <div className="table-wrap"><table className="table">
              <thead><tr><th>الفترة</th><th className="num">الأساسي</th><th className="num">الاستحقاقات</th><th className="num">الاستقطاعات</th><th className="num">الصافي</th><th className="num">تكلفة الشركة</th></tr></thead>
              <tbody>
                {data.monthly_payroll.map((m, i) => (
                  <tr key={i}>
                    <td>{m.period_start} — {m.period_end}</td><td className="num">{fmtMoney(m.basic_salary)}</td>
                    <td className="num">{fmtMoney(m.earnings)}</td><td className="num">{fmtMoney(m.deductions)}</td>
                    <td className="num"><strong>{fmtMoney(m.net)}</strong></td><td className="num">{fmtMoney(m.company_cost)}</td>
                  </tr>
                ))}
                <tr>
                  <td><strong>الإجمالي</strong></td><td></td>
                  <td className="num"><strong>{fmtMoney(data.payroll_totals.earnings)}</strong></td>
                  <td className="num"><strong>{fmtMoney(data.payroll_totals.deductions)}</strong></td>
                  <td className="num"><strong>{fmtMoney(data.payroll_totals.net)}</strong></td>
                  <td className="num"><strong>{fmtMoney(data.payroll_totals.company_cost)}</strong></td>
                </tr>
              </tbody>
            </table></div>
            <h3 className="card-subtitle">الإجازات</h3>
            <div className="table-wrap"><table className="table">
              <thead><tr><th>النوع</th><th>الاستحقاق</th><th>المستخدم</th><th>المتبقي</th></tr></thead>
              <tbody>
                {Object.entries(data.leave_balance).map(([kind, b]) => (
                  <tr key={kind}><td>{LEAVE_KINDS[kind] ?? kind}</td><td>{b.entitlement}</td><td>{b.used}</td><td>{b.remaining}</td></tr>
                ))}
              </tbody>
            </table></div>
            <h3 className="card-subtitle">السلف</h3>
            <div className="table-wrap"><table className="table">
              <thead><tr><th>المرجع</th><th>الصرف</th><th>الأصل</th><th>المتبقي</th><th>الحالة</th></tr></thead>
              <tbody>
                {data.loans.map((l, i) => (
                  <tr key={i}><td className="num nowrap">{l.reference}</td><td>{fmtDateDMY(l.issue_date)}</td><td className="num">{fmtMoney(l.principal)}</td><td className="num">{fmtMoney(l.outstanding_balance)}</td><td>{labelOf(DOCUMENT_STATUS_AR, l.status)}</td></tr>
                ))}
              </tbody>
            </table></div>
            <p className="muted">مسدد خلال السنة: {fmtMoney(data.loan_repayments_total)} — إجمالي المتبقي: {fmtMoney(data.loans_outstanding_total)}</p>
            <h3 className="card-subtitle">المكافآت (الإجمالي {fmtMoney(data.bonuses_total)})</h3>
            <div className="table-wrap"><table className="table">
              <thead><tr><th>التاريخ</th><th className="num">المبلغ</th><th>السبب</th></tr></thead>
              <tbody>
                {data.bonuses.map((b, i) => (
                  <tr key={i}><td className="nowrap">{fmtDateDMY(b.date)}</td><td className="num">{fmtMoney(b.amount)}</td><td>{b.reason}</td></tr>
                ))}
              </tbody>
            </table></div>
            <h3 className="card-subtitle">الجزاءات</h3>
            <div className="table-wrap"><table className="table">
              <thead><tr><th>التاريخ</th><th>الإجراء</th><th>الوصف</th><th>الخصم</th></tr></thead>
              <tbody>
                {data.disciplinary.map((d, i) => (
                  <tr key={i}><td className="num nowrap">{fmtDateDMY(d.date)}</td><td>{d.action}</td><td>{d.description}</td><td className="num">{d.deduction_amount ? fmtMoney(d.deduction_amount) : "—"}</td></tr>
                ))}
              </tbody>
            </table></div>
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
