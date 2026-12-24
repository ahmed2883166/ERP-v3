// الجزاءات والخصومات: سجل إجراء تأديبي لكل موظف.
// النموذج في الخادم سجل فقط — لا خصم تلقائي من المرتب: الخصم المالي يُسند
// كبند استقطاع في المرتبات عند الحاجة، فالجزاء هنا لا يحرك أي رقم في المرتب
// من نفسه، وهذا ما تقوله الشاشة صراحة للمستخدم.
import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { apiGet, apiPost, companyIdOf, fmtMoney, type Employee } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, CreateLink, DataTable, ErrorBox, PageHeader, useLoad } from "../../components/ui";
import { DateInput } from "../../components/DateInput";
import { todayISO, fmtDateDMY } from "../../dates";

interface DisciplinaryRow {
  id: number;
  employee: number;
  action_date: string;
  action: string;
  description: string;
  deduction_amount: string | null;
}

const ACTION_LABELS: Record<string, string> = {
  warning: "إنذار",
  deduction: "خصم من الراتب",
  suspension: "إيقاف عن العمل",
  termination: "فصل",
};

export default function DisciplinaryPage() {
  const { user } = useAuth();
  const { hasPerm, hasCompanyPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const isNew = Boolean(useMatch("/hr/disciplinary/new"));
  const navigate = useNavigate();
  const canCreate = hasPerm("hr:create") && hasCompanyPerm("hr:create");

  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const rows = useLoad<DisciplinaryRow[]>(
    () => apiGet(`/hr/employee-disciplinary/?company=${companyId ?? 0}`),
    [companyId, reloadKey],
  );
  const employees = useLoad<Employee[]>(
    () => apiGet(`/hr/employees/?company=${companyId ?? 0}`),
    [companyId],
  );

  const [employee, setEmployee] = useState("");
  const [action, setAction] = useState("warning");
  const [actionDate, setActionDate] = useState(todayISO());
  const [description, setDescription] = useState("");
  const [deduction, setDeduction] = useState("");

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    apiPost("/hr/employee-disciplinary/", {
      employee: Number(employee),
      action,
      action_date: actionDate,
      description,
      deduction_amount: action === "deduction" && deduction !== "" ? Number(deduction) : null,
    })
      .then(() => {
        setReloadKey((k) => k + 1);
        setEmployee("");
        setAction("warning");
        setDescription("");
        setDeduction("");
        navigate("/hr/disciplinary");
      })
      .catch((err) => setError(err instanceof Error ? err.message : "تعذّر حفظ الجزاء"))
      .finally(() => setBusy(false));
  };

  const employeeName = (id: number) => {
    const found = (employees.data ?? []).find((emp) => emp.id === id);
    return found ? `${found.full_name_ar} (${found.code})` : String(id);
  };

  return (
    <>
      <PageHeader
        title={isNew ? "جزاء جديد" : "الجزاءات والخصومات"}
        subtitle={
          isNew
            ? "سجل الإجراء وتاريخه والوصف — الخصم المالي يُسند كبند استقطاع في المرتبات"
            : "سجل الإجراءات التأديبية لكل موظف. الجزاء لا يخصم من المرتب تلقائيًا: الخصم المالي بند استقطاع في «بنود المرتب»"
        }
      />
      <ErrorBox message={error} />

      {isNew ? (
        <Card title="بيانات الجزاء">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>الموظف *</span>
              <select value={employee} onChange={(e) => setEmployee(e.target.value)} required>
                <option value="">— اختر الموظف —</option>
                {(employees.data ?? []).map((emp) => (
                  <option key={emp.id} value={String(emp.id)}>
                    {emp.full_name_ar} ({emp.code})
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>الإجراء *</span>
              <select value={action} onChange={(e) => setAction(e.target.value)}>
                {Object.entries(ACTION_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>{label}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>التاريخ *</span>
              <DateInput value={actionDate} onChange={setActionDate} required />
            </label>
            {action === "deduction" && (
              <label className="field">
                <span>مبلغ الخصم</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={deduction}
                  onChange={(e) => setDeduction(e.target.value)}
                  placeholder="0.00"
                />
              </label>
            )}
            <label className="field" style={{ gridColumn: "1 / -1" }}>
              <span>الوصف *</span>
              <textarea
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                rows={3}
                required
              />
            </label>
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={busy}>حفظ الجزاء</button>
              <Link className="btn btn-outline-secondary" to="/hr/disciplinary">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      ) : (
        <Card title="سجل الجزاءات">
          {canCreate && (
            <div className="form-actions" style={{ marginBottom: "0.75rem" }}>
              <CreateLink to="/hr/disciplinary/new">جزاء جديد</CreateLink>
            </div>
          )}
          <DataTable
            rows={rows.data ?? []}
            rowKey={(row) => row.id}
            empty="لا توجد جزاءات مسجّلة"
            columns={[
              { key: "employee", header: "الموظف", render: (row) => employeeName(row.employee) },
              { key: "action_date", header: "التاريخ", render: (row) => fmtDateDMY(row.action_date) },
              { key: "action", header: "الإجراء", render: (row) => ACTION_LABELS[row.action] ?? row.action },
              { key: "deduction", header: "مبلغ الخصم", numeric: true, render: (row) => (row.deduction_amount ? fmtMoney(row.deduction_amount) : "—") },
              { key: "description", header: "الوصف", render: (row) => row.description },
            ]}
          />
        </Card>
      )}
    </>
  );
}
