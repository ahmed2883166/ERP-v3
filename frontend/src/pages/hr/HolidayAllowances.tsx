// ══ النسخة النهائية الكاملة (٢٨/١٢/٢٠٢٦) ══
// جدول العطلات الرسمية (تاريخ · اسم · مدفوعة/لا) + دورات بدل العطلات:
// إنشاء دورة (عنوان · بند · فترة) · اعتماد/فك قفل · سطور (أيام العطلات التي
// حضرها · أجر اليوم · المستحق). المستحق = أجر اليوم × ٢ × أيام العطلات
// المدفوعة التي حضرها فعلًا.
// العطلات الرسمية وبدل العطلات (قرار أحمد ٢٨/١٢/٢٠٢٦).
// جدول العطلات: تاريخ · اسم · مدفوعة/لا — والمدفوعة فقط تدخل البدل.
// دورة بدل العطلات: المستحق = أجر اليوم × ٢ × عدد أيام العطلات المدفوعة
// التي حضرها الموظف فعلًا (سجل الحضور)، على الأساسي الساري في نهاية الفترة.
import { useState, type FormEvent } from "react";
import {
  apiDelete,
  apiGet,
  apiPost,
  apiPostNoBody,
  companyIdOf,
  fmtMoney,
  type Employee,
  type PayrollComponent,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { Button } from "../../components/Button";
import { fmtDateArLong } from "../../datesAr";
import { DateInput } from "../../components/DateInput";
import { hireDateOf, serialMap, sortByHireDate } from "./employeeTable";

interface PublicHoliday {
  id: number;
  date: string;
  name_ar: string;
  is_paid: boolean;
  notes: string;
  is_active: boolean;
}

interface HolidayLine {
  id: number;
  employee_name: string;
  employee_code: string;
  holiday_days: number;
  daily_rate: string | null;
  amount: string;
  included_cycle: number | null;
}

interface HolidayRun {
  id: number;
  title: string;
  component_name: string;
  period_start: string;
  period_end: string;
  status: string;
  total_amount: string;
  lines: HolidayLine[];
  payroll_cycle_label: string | null;
}

const RUN_STATUS: Record<string, string> = {
  draft: "مسودة",
  approved: "معتمدة — بانتظار دورة مرتبات",
  included: "أُدرجت في المرتبات",
  cancelled: "ملغاة",
};

export default function HolidayAllowancesPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);

  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // جدول العطلات
  const [date, setDate] = useState("");
  const [nameAr, setNameAr] = useState("");
  const [isPaid, setIsPaid] = useState(true);

  // دورة بدل العطلات
  const [title, setTitle] = useState("");
  const [componentId, setComponentId] = useState("");
  const [periodStart, setPeriodStart] = useState("");
  const [periodEnd, setPeriodEnd] = useState("");

  const holidays = useLoad<PublicHoliday[]>(
    () => apiGet(`/hr/public-holidays/?company=${companyId}`),
    [companyId],
  );
  const components = useLoad<PayrollComponent[]>(
    () => apiGet(`/hr/payroll-components/?company=${companyId}`),
    [companyId],
  );
  // سطور بدل العطلات بترجع اسم الموظف وكوده بدون معرّفه، فنجيب تاريخ التعيين
  // من قائمة الموظفين ونرتّب بيها (طلب أحمد ٧:٤٧ م).
  const employees = useLoad<Employee[]>(
    () => apiGet(`/hr/employees/?company=${companyId}`),
    [companyId],
  );
  const hireByName = new Map<string, string>();
  (employees.data ?? []).forEach((emp) => hireByName.set(emp.full_name_ar, hireDateOf(emp)));
  const sortedLines = (lines: HolidayLine[]) =>
    sortByHireDate(lines, (line) => hireByName.get(line.employee_name) ?? "");
  const serialsOf = (lines: HolidayLine[]) => serialMap(lines, (line) => line.id);
  const runs = useLoad<HolidayRun[]>(
    () => apiGet(`/hr/holiday-allowance-runs/?company=${companyId}`),
    [companyId],
  );

  const canEdit = hasPerm("hr:edit");
  const canApprove = hasPerm("hr:approve");

  async function addHoliday(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await apiPost("/hr/public-holidays/", {
        date,
        name_ar: nameAr,
        is_paid: isPaid,
        company: companyId,
      });
      setDate("");
      setNameAr("");
      setIsPaid(true);
      holidays.reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function removeHoliday(id: number) {
    setError(null);
    try {
      await apiDelete(`/hr/public-holidays/${id}/`);
      holidays.reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function createRun(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await apiPost("/hr/holiday-allowance-runs/", {
        title,
        component: Number(componentId),
        period_start: periodStart,
        period_end: periodEnd,
        company: companyId,
      });
      setTitle("");
      setPeriodStart("");
      setPeriodEnd("");
      runs.reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function runAction(id: number, action: "approve" | "release") {
    setError(null);
    setBusy(true);
    try {
      await apiPostNoBody(`/hr/holiday-allowance-runs/${id}/${action}/`);
      runs.reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  const earningComponents = (components.data ?? []).filter((c) => c.kind === "earning");

  return (
    <div>
      <PageHeader
        title="العطلات الرسمية وبدل العطلات"
        subtitle="جدول العطلات (تاريخ · اسم · مدفوعة/لا) ودورات البدل: أجر اليوم × ٢ × أيام العطلات التي حضرها الموظف فعلًا"
      />
      {error && <ErrorBox message={error} />}

      <Card title="جدول العطلات">
        {canEdit && (
          <form onSubmit={addHoliday} className="form-grid" style={{ marginBottom: "0.75rem" }}>
            <label className="field">
              <span>التاريخ *</span>
              <DateInput value={date} onChange={setDate} required />
            </label>
            <label className="field">
              <span>اسم العطلة *</span>
              <input value={nameAr} onChange={(e) => setNameAr(e.target.value)} required />
            </label>
            <label className="field">
              <span>مدفوعة</span>
              <select value={isPaid ? "1" : "0"} onChange={(e) => setIsPaid(e.target.value === "1")}>
                <option value="1">مدفوعة — تدخل بدل العطلات</option>
                <option value="0">غير مدفوعة</option>
              </select>
            </label>
            <div style={{ display: "flex", alignItems: "end" }}>
              <Button type="submit" disabled={busy}>
                إضافة عطلة
              </Button>
            </div>
          </form>
        )}
        {holidays.loading ? (
          <Loading />
        ) : (
          <DataTable
            columns={[
              { key: "date", header: "التاريخ", render: (r: PublicHoliday) => fmtDateArLong(r.date) },
              { key: "name", header: "اسم العطلة", text: true, render: (r: PublicHoliday) => r.name_ar },
              { key: "paid", header: "مدفوعة", render: (r: PublicHoliday) => (r.is_paid ? "مدفوعة" : "غير مدفوعة") },
              ...(canEdit
                ? [
                    {
                      key: "actions",
                      header: "",
                      render: (r: PublicHoliday) => (
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => removeHoliday(r.id)}>
                          حذف
                        </Button>
                      ),
                    },
                  ]
                : []),
            ]}
            rows={holidays.data ?? []}
            rowKey={(r) => r.id}
            searchable={false}
          />
        )}
      </Card>

      <Card title="دورات بدل العطلات">
        {canEdit && (
          <form onSubmit={createRun} className="form-grid" style={{ marginBottom: "0.75rem" }}>
            <label className="field">
              <span>عنوان الدورة *</span>
              <input value={title} onChange={(e) => setTitle(e.target.value)} required />
            </label>
            <label className="field">
              <span>بند بدل العطلات *</span>
              <select value={componentId} onChange={(e) => setComponentId(e.target.value)} required>
                <option value="">— اختر البند —</option>
                {earningComponents.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name_ar}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>من تاريخ *</span>
              <DateInput value={periodStart} onChange={setPeriodStart} required />
            </label>
            <label className="field">
              <span>إلى تاريخ *</span>
              <DateInput value={periodEnd} onChange={setPeriodEnd} required />
            </label>
            <div style={{ display: "flex", alignItems: "end" }}>
              <Button type="submit" disabled={busy}>
                إنشاء دورة
              </Button>
            </div>
          </form>
        )}
        {runs.loading ? (
          <Loading />
        ) : (runs.data ?? []).length === 0 ? (
          <p>لا دورات بعد.</p>
        ) : (
          (runs.data ?? []).map((run) => (
            <div key={run.id} style={{ marginBottom: "1.25rem" }}>
              <div className="row-actions" style={{ marginBottom: "0.4rem", flexWrap: "wrap" }}>
                <strong>{run.title}</strong>
                <span>
                  {fmtDateArLong(run.period_start)} — {fmtDateArLong(run.period_end)}
                </span>
                <span>{RUN_STATUS[run.status] ?? run.status}</span>
                <span>الإجمالي: {fmtMoney(run.total_amount)}</span>
                {run.payroll_cycle_label && <span>دورة المرتبات: {run.payroll_cycle_label}</span>}
                {canApprove && run.status === "draft" && (
                  <Button size="sm" type="button" disabled={busy} onClick={() => runAction(run.id, "approve")}>
                    اعتماد
                  </Button>
                )}
                {canEdit && run.status === "approved" && (
                  <Button
                    variant="outline-secondary"
                    size="sm"
                    type="button"
                    disabled={busy}
                    onClick={() => runAction(run.id, "release")}
                  >
                    فك القفل
                  </Button>
                )}
              </div>
              <DataTable
                columns={[
                  { key: "serial", header: "#", className: "nowrap", render: (r: HolidayLine) => serialsOf(sortedLines(run.lines)).get(r.id) ?? "" },
                  { key: "name", header: "اسم الموظف", text: true, render: (r: HolidayLine) => r.employee_name },
                  { key: "days", header: "أيام العطلات التي حضرها", numeric: true, render: (r: HolidayLine) => r.holiday_days },
                  {
                    key: "rate",
                    header: "أجر اليوم",
                    numeric: true,
                    render: (r: HolidayLine) => (r.daily_rate ? fmtMoney(r.daily_rate) : "—"),
                  },
                  { key: "amount", header: "المستحق", numeric: true, render: (r: HolidayLine) => fmtMoney(r.amount) },
                ]}
                rows={sortedLines(run.lines)}
                rowKey={(r) => r.id}
                searchable={false}
              />
            </div>
          ))
        )}
      </Card>
    </div>
  );
}
