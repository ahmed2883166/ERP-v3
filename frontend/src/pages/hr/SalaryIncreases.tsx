import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { apiGet, apiPost, companyIdOf, fmtMoney, type Department, type Employee } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { DocumentHistoryPanel } from "../../components/DocumentHistory";
import { Button } from "../../components/Button";
import { TableEmpty } from "../../components/TableEmpty";

// قرارات زيادة الراتب الجماعية (فجوة HR 6).

interface IncreaseLine {
  id: number; employee_name: string; previous_salary: string; new_salary: string;
}
interface Decision {
  id: number; title: string; increase_type: string; value: string; scope: string;
  effective_year: number; effective_month: number; status: string; lines: IncreaseLine[];
}

const STATUS: Record<string, string> = {
  draft: "مسودة", approved: "معتمد", applied: "مُطبَّق", cancelled: "ملغي",
};
const SCOPE: Record<string, string> = { all: "الكل", department: "إدارة", list: "قائمة" };

export default function SalaryIncreasesPage() {
  const [historyDoc, setHistoryDoc] = useState<{ id: number; number?: string | null; display_number?: string | null } | null>(null);
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/hr/salary-increases/new"));
  const navigate = useNavigate();
  const canCreate = hasPerm("hr:create");
  const canApprove = hasPerm("hr:approve");
  const canPost = hasPerm("hr:post");
  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const decisions = useLoad<Decision[]>(() => apiGet(`/hr/salary-increase-decisions/?company=${companyId}`), [companyId, reloadKey]);
  const employees = useLoad<Employee[]>(() => apiGet(`/hr/employees/?company=${companyId}`), [companyId]);
  const departments = useLoad<Department[]>(() => apiGet(`/hr/departments/?company=${companyId}`), [companyId]);

  const now = new Date();
  const [title, setTitle] = useState("");
  const [increaseType, setIncreaseType] = useState("percent");
  const [value, setValue] = useState("");
  const [scope, setScope] = useState("all");
  const [department, setDepartment] = useState("");
  const [selected, setSelected] = useState<number[]>([]);
  const [excluded, setExcluded] = useState<number[]>([]);
  const [year, setYear] = useState(String(now.getFullYear()));
  const [month, setMonth] = useState(String(now.getMonth() + 1));

  const run = async (fn: () => Promise<unknown>) => {
    setError(null); setBusy(true);
    try { await fn(); setReloadKey((k) => k + 1); }
    catch (err) { setError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء"); }
    finally { setBusy(false); }
  };

  const toggle = (list: number[], setList: (v: number[]) => void, id: number) =>
    setList(list.includes(id) ? list.filter((x) => x !== id) : [...list, id]);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      await apiPost("/hr/salary-increase-decisions/", {
        title, increase_type: increaseType, value: Number(value), scope,
        department: scope === "department" ? Number(department) : null,
        employees: scope === "list" ? selected : [],
        excluded_employees: excluded,
        effective_year: Number(year), effective_month: Number(month),
      });
      setTitle(""); setValue(""); setSelected([]); setExcluded([]);
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/hr/salary-increases");
    });
  };

  const employeePicker = (label: string, list: number[], setList: (v: number[]) => void) => (
    <div className="field" style={{ gridColumn: "1 / -1" }}>
      <span>{label}</span>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(15rem, 1fr))", gap: "0.35rem 1rem" }}>
        {(employees.data ?? []).filter((emp) => emp.status === "active").map((emp) => (
          <label key={emp.id} style={{ display: "flex", alignItems: "center", gap: "0.4rem", whiteSpace: "nowrap" }}>
            <input type="checkbox" checked={list.includes(emp.id)} onChange={() => toggle(list, setList, emp.id)} />
            <span>{emp.full_name_ar} ({emp.code})</span>
          </label>
        ))}
      </div>
    </div>
  );

  return (
    <div>
      <PageHeader
        title={isNew ? "قرار زيادة جديد" : "قرارات زيادة الراتب الجماعية"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "نسبة أو مبلغ ثابت بنطاق ومستبعدين وشهر سريان — تُطبَّق مرة واحدة وتسري من شهرها فقط"}
      />
      <ErrorBox message={error} />
      {isNew && canCreate && (
        <Card title="بيانات القرار">
          <form className="form-grid" onSubmit={submit}>
            <label className="field"><span>العنوان *</span><input value={title} onChange={(e) => setTitle(e.target.value)} required /></label>
            <label className="field"><span>النوع</span>
              <select value={increaseType} onChange={(e) => setIncreaseType(e.target.value)}>
                <option value="percent">نسبة مئوية من الأساسي</option>
                <option value="fixed">مبلغ ثابت</option>
              </select></label>
            <label className="field"><span>القيمة *</span><input type="number" step="0.01" min="0" value={value} onChange={(e) => setValue(e.target.value)} required /></label>
            <label className="field"><span>النطاق</span>
              <select value={scope} onChange={(e) => setScope(e.target.value)}>
                <option value="all">كل الموظفين</option>
                <option value="department">إدارة محددة</option>
                <option value="list">قائمة موظفين</option>
              </select></label>
            {scope === "department" && (
              <label className="field"><span>الإدارة *</span>
                <select value={department} onChange={(e) => setDepartment(e.target.value)} required>
                  <option value="">— اختر الإدارة —</option>
                  {(departments.data ?? []).map((d) => <option key={d.id} value={String(d.id)}>{d.name_ar}</option>)}
                </select></label>
            )}
            <label className="field"><span>شهر السريان *</span><input type="number" min="1" max="12" value={month} onChange={(e) => setMonth(e.target.value)} required /></label>
            <label className="field"><span>سنة السريان *</span><input type="number" value={year} onChange={(e) => setYear(e.target.value)} required /></label>
            {scope === "list" && employeePicker("الموظفون المشمولون", selected, setSelected)}
            {employeePicker("المستبعدون", excluded, setExcluded)}
            <div className="form-actions"><button className="btn btn-primary" type="submit" disabled={busy}>إنشاء مسودة</button><Link className="btn btn-outline-secondary" to="/hr/salary-increases">رجوع للقائمة</Link></div>
          </form>
        </Card>
      )}
      {!isNew && (
        <>
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/hr/salary-increases/new">+ جديد</CreateLink>
        </div>
        {decisions.loading ? <Loading /> : decisions.error ? <ErrorBox message={decisions.error} /> : (
          <div className="table-wrap"><table className="table">
            <thead><tr><th>العنوان</th><th>الزيادة</th><th>النطاق</th><th>السريان</th><th>الحالة</th><th>إجراءات</th><th>سجل</th></tr></thead>
            <tbody>
              {(decisions.data ?? []).length === 0 && (
                <tr>
                  <TableEmpty colSpan={7} text="لا توجد بيانات بعد." />
                </tr>
              )}
              {(decisions.data ?? []).map((d) => (
                <tr key={d.id}>
                  <td>{d.title}</td>
                  <td className="num">{d.increase_type === "percent" ? `${d.value}%` : fmtMoney(d.value)}</td>
                  <td>{SCOPE[d.scope] ?? d.scope}</td>
                  <td>{d.effective_month}/{d.effective_year}</td>
                  <td>{STATUS[d.status] ?? d.status}</td>
                  <td>
                    {d.status === "draft" && canApprove && (
                      <button type="button" className="btn btn-sm" disabled={busy} onClick={() => void run(() => apiPost(`/hr/salary-increase-decisions/${d.id}/approve/`, {}))}>اعتماد</button>
                    )}{" "}
                    {d.status === "approved" && canPost && (
                      <Button variant="primary" size="sm" type="button" disabled={busy} onClick={() => { if (window.confirm("تطبيق القرار يحدّث رواتب المشمولين من شهر السريان ولا يُعاد. متابعة؟")) void run(() => apiPost(`/hr/salary-increase-decisions/${d.id}/apply/`, {})); }}>
                        تطبيق
                      </Button>
                    )}
                    {d.lines.length > 0 && (
                      <div className="small muted">
                        {d.lines.map((l) => `${l.employee_name}: ${fmtMoney(l.previous_salary)} ← ${fmtMoney(l.new_salary)}`).join("؛ ")}
                      </div>
                    )}
                  </td>
                  <td>
                    <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => setHistoryDoc(historyDoc?.id === d.id ? null : d)}>سجل</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table></div>
        )}
      </Card>
        </>
      )}
      {historyDoc && (
        <Card title={`سجل قرار الزيادة رقم ${historyDoc.number ?? historyDoc.id}`}>
          <DocumentHistoryPanel endpoint={`/hr/salary-increase-decisions/${historyDoc.id}/history/`} />
          <div className="form-actions">
            <Button variant="outline-secondary" type="button" onClick={() => setHistoryDoc(null)}>
              إغلاق
            </Button>
          </div>
        </Card>
      )}
    </div>
  );
}