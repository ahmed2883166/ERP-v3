// إسناد بند مرتب لمجموعة موظفين: النطاق (موظف / قائمة / إدارة / الكل)،
// ومعاينة على الخادم تحسب مبلغ كل موظف قبل الحفظ — والواجهة تعرض فقط.
import { useEffect, useMemo, useState } from "react";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  hrApi,
  type Department,
  type Employee,
  type EmployeeComponentBulkResult,
  type PayrollComponent,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, StatusBadge } from "../../components/ui";
import { Button } from "../../components/Button";
import { DateInput } from "../../components/DateInput";
import { todayISO } from "../../dates";
import { methodLabel, isSystemComponent } from "./payrollComponentOptions";

type Scope = "employee" | "list" | "department" | "all";

type BulkResult = EmployeeComponentBulkResult;

const SCOPES: { key: Scope; label: string }[] = [
  { key: "employee", label: "موظف واحد" },
  { key: "list", label: "قائمة موظفين" },
  { key: "department", label: "إدارة" },
  { key: "all", label: "كل الموظفين" },
];

export default function ComponentAssignPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const canAssign = hasPerm("hr:create");

  const components = useLoad<PayrollComponent[]>(
    () => hrApi.payrollComponents.list(companyId ?? 0),
    [companyId],
  );
  const employees = useLoad<Employee[]>(
    () => apiGet<Employee[]>(`/hr/employees/?company=${companyId ?? 0}`),
    [companyId],
  );
  const departments = useLoad<Department[]>(
    () => apiGet<Department[]>(`/hr/departments/?company=${companyId ?? 0}`),
    [companyId],
  );

  const [componentId, setComponentId] = useState("");
  const [scope, setScope] = useState<Scope>("list");
  const [employeeId, setEmployeeId] = useState("");
  const [departmentId, setDepartmentId] = useState("");
  const [selected, setSelected] = useState<number[]>([]);
  const [effectiveFrom, setEffectiveFrom] = useState(todayISO());
  const [effectiveTo, setEffectiveTo] = useState("");
  const [value, setValue] = useState("");
  const [search, setSearch] = useState("");
  const [result, setResult] = useState<BulkResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);
  const [busy, setBusy] = useState<"preview" | "commit" | null>(null);

  useEffect(() => {
    setResult(null);
  }, [componentId, scope, employeeId, departmentId, selected, effectiveFrom, effectiveTo, value]);

  const assignable = useMemo(
    () => (components.data ?? []).filter((component) => !isSystemComponent(component) && component.is_active !== false),
    [components.data],
  );
  const component = assignable.find((item) => String(item.id) === componentId) ?? null;

  const visibleEmployees = useMemo(() => {
    const needle = search.trim().toLowerCase();
    const rows = employees.data ?? [];
    return needle
      ? rows.filter((employee) => `${employee.code} ${employee.full_name_ar}`.toLowerCase().includes(needle))
      : rows;
  }, [employees.data, search]);

  const toggleEmployee = (id: number) =>
    setSelected((previous) => (previous.includes(id) ? previous.filter((item) => item !== id) : [...previous, id]));

  const submit = async (commit: boolean) => {
    setError(null);
    setFlash(null);
    setBusy(commit ? "commit" : "preview");
    try {
      const body: Record<string, unknown> = {
        component: Number(componentId),
        scope,
        effective_from: effectiveFrom,
        effective_to: effectiveTo || null,
        value: value === "" ? null : value,
        commit,
      };
      if (scope === "employee") body.employee = Number(employeeId);
      if (scope === "list") body.employees = selected;
      if (scope === "department") body.department = Number(departmentId);
      const response = await hrApi.employeeComponents.bulk(body);
      setResult(response);
      if (commit) setFlash(`تم إسناد البند لـ ${response.created} موظف.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تنفيذ الإسناد");
    } finally {
      setBusy(null);
    }
  };

  const canSubmit =
    canAssign &&
    componentId !== "" &&
    (scope !== "employee" || employeeId !== "") &&
    (scope !== "list" || selected.length > 0) &&
    (scope !== "department" || departmentId !== "");

  return (
    <div>
      <PageHeader
        title="إسناد بند لموظفين"
        subtitle="اختر البند والنطاق — الخادم يحسب مبلغ كل موظف قبل الحفظ، والحفظ ينشئ الإسناد بسريانه"
      />

      {flash && (
        <div className="success-box" role="status">
          {flash}
        </div>
      )}
      <ErrorBox message={error} />

      {components.loading ? (
        <Loading />
      ) : (
        <>
          <Card title="البند والنطاق">
            <div className="form-grid">
              <label className="field">
                <span>البند *</span>
                <select value={componentId} onChange={(event) => setComponentId(event.target.value)}>
                  <option value="">— اختر بندًا —</option>
                  {assignable.map((item) => (
                    <option key={item.id} value={String(item.id)}>
                      {item.code} — {item.name_ar}
                    </option>
                  ))}
                </select>
                {component && (
                  <small className="muted">
                    {component.kind === "deduction" ? "استقطاع" : "استحقاق"} — {methodLabel(component.method)}
                  </small>
                )}
              </label>
              <label className="field">
                <span>ساري من *</span>
                <DateInput value={effectiveFrom} onChange={setEffectiveFrom} required />
              </label>
              <label className="field">
                <span>ساري حتى (فارغ = مفتوح)</span>
                <DateInput value={effectiveTo} onChange={setEffectiveTo} />
              </label>
              <label className="field">
                <span>قيمة خاصة (اختياري)</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={value}
                  onChange={(event) => setValue(event.target.value)}
                  placeholder="تتجاوز قيمة البند"
                />
              </label>
            </div>

            <div className="form-actions" style={{ marginTop: "0.75rem" }}>
              {SCOPES.map((item) => (
                <Button
                  key={item.key}
                  type="button"
                  variant={scope === item.key ? "primary" : "outline-secondary"}
                  size="sm"
                  onClick={() => setScope(item.key)}
                >
                  {item.label}
                </Button>
              ))}
            </div>

            {scope === "employee" && (
              <label className="field" style={{ marginTop: "0.75rem" }}>
                <span>الموظف *</span>
                <select value={employeeId} onChange={(event) => setEmployeeId(event.target.value)}>
                  <option value="">— اختر موظفًا —</option>
                  {(employees.data ?? []).map((employee) => (
                    <option key={employee.id} value={String(employee.id)}>
                      {employee.code} — {employee.full_name_ar}
                    </option>
                  ))}
                </select>
              </label>
            )}

            {scope === "department" && (
              <label className="field" style={{ marginTop: "0.75rem" }}>
                <span>الإدارة *</span>
                <select value={departmentId} onChange={(event) => setDepartmentId(event.target.value)}>
                  <option value="">— اختر إدارة —</option>
                  {(departments.data ?? []).map((department) => (
                    <option key={department.id} value={String(department.id)}>
                      {department.name_ar}
                    </option>
                  ))}
                </select>
              </label>
            )}

            {scope === "list" && (
              <div style={{ marginTop: "0.75rem" }}>
                <div className="row" style={{ justifyContent: "space-between", marginBottom: "0.5rem" }}>
                  <input
                    placeholder="ابحث بالاسم أو الكود…"
                    value={search}
                    onChange={(event) => setSearch(event.target.value)}
                    style={{ maxWidth: "18rem" }}
                  />
                  <span className="muted small">{selected.length} مختار</span>
                </div>
                <div className="table-wrap" style={{ maxHeight: "18rem", overflowY: "auto" }}>
                  <table className="table">
                    <thead>
                      <tr>
                        <th></th>
                        <th>الكود</th>
                        <th>الموظف</th>
                        <th>الإدارة</th>
                        <th>الأساسي</th>
                      </tr>
                    </thead>
                    <tbody>
                      {visibleEmployees.map((employee) => (
                        <tr key={employee.id}>
                          <td>
                            <input
                              type="checkbox"
                              checked={selected.includes(employee.id)}
                              onChange={() => toggleEmployee(employee.id)}
                            />
                          </td>
                          <td>{employee.code}</td>
                          <td>{employee.full_name_ar}</td>
                          <td>{employee.department_name ?? "—"}</td>
                          <td className="num">{fmtMoney(employee.basic_salary)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </Card>

          <Card title="المعاينة على الخادم">
            <div className="form-actions">
              <Button
                variant="outline-secondary"
                type="button"
                disabled={!canSubmit || busy !== null}
                onClick={() => void submit(false)}
              >
                {busy === "preview" ? "جارٍ الحساب…" : "معاينة المبالغ"}
              </Button>
              <Button
                variant="primary"
                type="button"
                disabled={!canSubmit || busy !== null || !result}
                onClick={() => void submit(true)}
              >
                {busy === "commit" ? "جارٍ الحفظ…" : "حفظ الإسناد"}
              </Button>
            </div>

            {result && (
              <>
                <div className="table-wrap" style={{ marginTop: "0.75rem" }}>
                  <table className="table">
                    <thead>
                      <tr>
                        <th>الكود</th>
                        <th>الموظف</th>
                        <th>الإدارة</th>
                        <th>الأساسي</th>
                        <th>مبلغ البند</th>
                        <th>الحالة</th>
                      </tr>
                    </thead>
                    <tbody>
                      {result.rows.map((row) => (
                        <tr key={row.employee}>
                          <td>{row.code}</td>
                          <td>{row.name}</td>
                          <td>{row.department || "—"}</td>
                          <td className="num">{fmtMoney(row.basic_salary)}</td>
                          <td className="num">{fmtMoney(row.amount)}</td>
                          <td>
                          {row.skipped ? (
                            <StatusBadge tone="amber">{row.reason}</StatusBadge>
                          ) : (
                            <StatusBadge tone="green">سيُسند</StatusBadge>
                          )}
                        </td>
                        </tr>
                      ))}
                      <tr>
                        <th colSpan={4}>الإجمالي الشهري</th>
                        <th className="num">{fmtMoney(result.total)}</th>
                        <th>{result.rows.length} موظف</th>
                      </tr>
                    </tbody>
                  </table>
                </div>
                <p className="muted small">
                  المبالغ محسوبة على الخادم بنفس دالة الاحتساب (الأساس المختار للبند، والحد الأدنى والأقصى لأجر
                  التأمين عند اختياره). من له إسناد سارٍ لنفس البند يُستبعد حتى لا يتكرر البند في المرتب.
                </p>
              </>
            )}
          </Card>
        </>
      )}
    </div>
  );
}
