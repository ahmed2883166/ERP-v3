import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  apiPost,
  apiPut,
  companyIdOf,
  fmtMoney,
  hrApi,
  type Branch,
  type Company,
  type Currency,
  type Department,
  type Employee,
  type EmployeeBonus,
  type EmployeeComponent,
  type EmployeeContract,
  type EmployeeDisciplinary,
  type EndOfService,
  type JobGrade,
  type JobPosition,
  type LeaveBalance,
  type LeavePolicy,
  type PayrollComponent,
  type SalaryHistoryEntry,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import {
  Card,
  ErrorBox,
  Loading,
  PageHeader,
  useLoad,
} from "../../components/ui";
import EmployeeFamilyBenefits from "./EmployeeFamilyBenefits";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";

const EMP_STATUS_LABELS: Record<string, string> = {
  active: "نشط",
  leave: "في إجازة",
  unpaid_leave: "إجازة بدون راتب",
  suspended: "موقوف",
  resigned: "مستقيل",
  retired: "معاش",
};

const CONTRACT_LABELS: Record<string, string> = {
  permanent: "دائم",
  fixed: "محدد المدة",
  temporary: "مؤقت",
  part_time: "دوام جزئي",
};

const CHANGE_TYPE_LABELS: Record<string, string> = {
  adjustment: "تعديل",
  promotion: "ترقية",
  annual: "زيادة سنوية",
  correction: "تصحيح",
};

function today(): string {
  return todayISO();
}

interface EmpForm {
  code: string;
  full_name_ar: string;
  full_name_en: string;
  branch: string;
  department: string;
  position: string;
  hire_date: string;
  basic_salary: string;
  currency: string;
  is_insured: boolean;
  insurance_wage: string;
  is_saudi_national: boolean;
  is_gosi_new_law: boolean;
  status: string;
  contract_type: string;
  email: string;
  phone: string;
  device_code: string;
}

const EMPTY_FORM: EmpForm = {
  code: "",
  full_name_ar: "",
  full_name_en: "",
  branch: "",
  department: "",
  position: "",
  hire_date: today(),
  basic_salary: "",
  currency: "",
  is_insured: false,
  insurance_wage: "0",
  is_saudi_national: false,
  is_gosi_new_law: false,
  status: "active",
  contract_type: "permanent",
  email: "",
  phone: "",
  device_code: "",
};

export default function EmployeesPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("hr:create");
  // شاشتان: قائمة الموظفين ومسار إضافة/تعديل موظف.
  const isNew = Boolean(useMatch("/hr/employees/new"));
  const navigate = useNavigate();
  const canEdit = hasPerm("hr:edit");
  const canDelete = hasPerm("hr:delete");
  const companyId = companyIdOf(user);

  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState<Employee | null>(null);
  const [form, setForm] = useState<EmpForm>(EMPTY_FORM);
  const [selected, setSelected] = useState<Employee | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [detailBusy, setDetailBusy] = useState(false);

  // Salary change
  const [newSalary, setNewSalary] = useState("");
  const [salaryDate, setSalaryDate] = useState(today());
  const [salaryType, setSalaryType] = useState("adjustment");
  const [salaryReason, setSalaryReason] = useState("");

  // Assign component
  const [compId, setCompId] = useState("");
  const [compValue, setCompValue] = useState("");
  const [compFrom, setCompFrom] = useState(today());
  const [compTo, setCompTo] = useState("");

  // Contract
  const [contractType, setContractType] = useState("permanent");
  const [contractStart, setContractStart] = useState(today());
  const [contractEnd, setContractEnd] = useState("");
  const [contractSalary, setContractSalary] = useState("");

  // Org structure mini-forms
  const [deptCode, setDeptCode] = useState("");
  const [deptName, setDeptName] = useState("");
  const [gradeCode, setGradeCode] = useState("");
  const [gradeName, setGradeName] = useState("");
  const [posCode, setPosCode] = useState("");
  const [posName, setPosName] = useState("");
  const [posDept, setPosDept] = useState("");
  const [posGrade, setPosGrade] = useState("");
  const [orgError, setOrgError] = useState<string | null>(null);

  const employees = useLoad<Employee[]>(
    () =>
      hrApi.employees.list(companyId ?? 0, {
        search: search || undefined,
        status: statusFilter || undefined,
      }),
    [companyId],
  );
  const branches = useLoad<Branch[]>(
    () => apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  const departments = useLoad<Department[]>(
    () => hrApi.departments.list(companyId ?? 0),
    [companyId],
  );
  const grades = useLoad<JobGrade[]>(
    () => hrApi.jobGrades.list(companyId ?? 0),
    [companyId],
  );
  const positions = useLoad<JobPosition[]>(
    () => hrApi.jobPositions.list(companyId ?? 0),
    [companyId],
  );
  const currencies = useLoad<Currency[]>(() =>
    apiGet<Currency[]>("/core/currencies/"),
  );
  const company = useLoad<Company[]>(
    () => apiGet<Company[]>("/core/companies/"),
    [],
  );
  const payrollComponents = useLoad<PayrollComponent[]>(
    () => hrApi.payrollComponents.list(companyId ?? 0),
    [companyId],
  );
  const empComponents = useLoad<EmployeeComponent[]>(
    () =>
      selected
        ? hrApi.employeeComponents.list(selected.id)
        : Promise.resolve([] as EmployeeComponent[]),
    [selected?.id],
  );
  const salaryHistory = useLoad<SalaryHistoryEntry[]>(
    () =>
      selected
        ? hrApi.salaryHistory.list(selected.id)
        : Promise.resolve([] as SalaryHistoryEntry[]),
    [selected?.id],
  );
  const contracts = useLoad<EmployeeContract[]>(
    () =>
      selected
        ? hrApi.contracts.list(selected.id)
        : Promise.resolve([] as EmployeeContract[]),
    [selected?.id],
  );

  const refreshEmployees = async () => {
    const fresh = await hrApi.employees.list(companyId ?? 0, {
      search: search || undefined,
      status: statusFilter || undefined,
    });
    employees.setData(fresh);
  };

  const refreshOrg = async () => {
    departments.setData(await hrApi.departments.list(companyId ?? 0));
    grades.setData(await hrApi.jobGrades.list(companyId ?? 0));
    positions.setData(await hrApi.jobPositions.list(companyId ?? 0));
  };

  const refreshDetail = async (empId: number) => {
    empComponents.setData(await hrApi.employeeComponents.list(empId));
    salaryHistory.setData(await hrApi.salaryHistory.list(empId));
    contracts.setData(await hrApi.contracts.list(empId));
  };

  const companyCountry = company.data?.find((c) => c.id === companyId)?.country;
  const companyCurrencyCode = company.data?.find(
    (c) => c.id === companyId,
  )?.currency_code;

  const setF = <K extends keyof EmpForm>(key: K, value: EmpForm[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const startCreate = () => {
    setEditing(null);
    const cur = currencies.data?.find((c) => c.code === companyCurrencyCode);
    setForm({ ...EMPTY_FORM, currency: cur ? String(cur.id) : "" });
    setFormError(null);
  };

  const startEdit = (emp: Employee) => {
    setEditing(emp);
    setForm({
      code: emp.code,
      full_name_ar: emp.full_name_ar,
      full_name_en: emp.full_name_en ?? "",
      branch: String(emp.branch),
      department: emp.department ? String(emp.department) : "",
      position: emp.position ? String(emp.position) : "",
      hire_date: emp.hire_date,
      basic_salary: String(emp.basic_salary),
      currency: String(emp.currency),
      is_insured: !!emp.is_insured,
      insurance_wage: String(emp.insurance_wage ?? 0),
      is_saudi_national: !!emp.is_saudi_national,
      is_gosi_new_law: !!emp.is_gosi_new_law,
      status: emp.status ?? "active",
      contract_type: emp.contract_type ?? "permanent",
      email: emp.email ?? "",
      phone: emp.phone ?? "",
      device_code: emp.device_code ?? "",
    });
    setFormError(null);
  };

  const submitEmployee = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    setFormError(null);
    setSaving(true);
    try {
      // الراتب الأساسي لا يُرسل أبدًا في التعديل — تغييره يتم من إجراء
      // تغيير الراتب فقط، وإلا رفضه الـ API بخطأ 400.
      const body: Record<string, unknown> = {
        code: form.code,
        full_name_ar: form.full_name_ar,
        full_name_en: form.full_name_en || "",
        branch: Number(form.branch),
        department: form.department ? Number(form.department) : null,
        position: form.position ? Number(form.position) : null,
        hire_date: form.hire_date,
        currency: Number(form.currency),
        is_insured: form.is_insured,
        insurance_wage: Number(form.insurance_wage || 0),
        is_saudi_national: form.is_saudi_national,
        is_gosi_new_law: form.is_gosi_new_law,
        status: form.status,
        contract_type: form.contract_type,
        email: form.email || "",
        phone: form.phone || "",
        device_code: form.device_code || "",
      };
      if (editing) {
        await hrApi.employees.update(editing.id, body);
      } else {
        body.basic_salary = Number(form.basic_salary);
        await hrApi.employees.create(body);
      }
      setForm(EMPTY_FORM);
      setEditing(null);
      await refreshEmployees();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/hr/employees");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الموظف");
    } finally {
      setSaving(false);
    }
  };

  const deleteEmployee = async (emp: Employee) => {
    if (!window.confirm(`حذف الموظف ${emp.full_name_ar} (${emp.code})؟`))
      return;
    try {
      await hrApi.employees.remove(emp.id);
      if (selected?.id === emp.id) setSelected(null);
      await refreshEmployees();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف الموظف");
    }
  };

  const submitSalaryChange = async (e: FormEvent) => {
    e.preventDefault();
    if (!selected) return;
    setDetailError(null);
    setDetailBusy(true);
    try {
      await hrApi.employees.changeSalary(selected.id, {
        new_salary: Number(newSalary),
        effective_date: salaryDate,
        change_type: salaryType,
        reason: salaryReason,
      });
      setNewSalary("");
      setSalaryReason("");
      await refreshDetail(selected.id);
      await refreshEmployees();
      setSelected(await hrApi.employees.get(selected.id));
    } catch (err) {
      setDetailError(err instanceof Error ? err.message : "تعذّر تغيير الراتب");
    } finally {
      setDetailBusy(false);
    }
  };

  const submitComponent = async (e: FormEvent) => {
    e.preventDefault();
    if (!selected) return;
    setDetailError(null);
    setDetailBusy(true);
    try {
      await hrApi.employeeComponents.create({
        employee: selected.id,
        component: Number(compId),
        value: compValue ? Number(compValue) : null,
        effective_from: compFrom,
        effective_to: compTo || null,
        is_active: true,
      });
      setCompId("");
      setCompValue("");
      setCompTo("");
      await refreshDetail(selected.id);
    } catch (err) {
      setDetailError(err instanceof Error ? err.message : "تعذّر إسناد العنصر");
    } finally {
      setDetailBusy(false);
    }
  };

  const removeComponent = async (id: number) => {
    if (!selected) return;
    try {
      await hrApi.employeeComponents.remove(id);
      await refreshDetail(selected.id);
    } catch (err) {
      setDetailError(err instanceof Error ? err.message : "تعذّر حذف العنصر");
    }
  };

  const submitContract = async (e: FormEvent) => {
    e.preventDefault();
    if (!selected) return;
    setDetailError(null);
    setDetailBusy(true);
    try {
      await hrApi.contracts.create({
        employee: selected.id,
        contract_type: contractType,
        start_date: contractStart,
        end_date: contractEnd || null,
        salary: Number(contractSalary),
      });
      setContractEnd("");
      setContractSalary("");
      await refreshDetail(selected.id);
    } catch (err) {
      setDetailError(err instanceof Error ? err.message : "تعذّر حفظ العقد");
    } finally {
      setDetailBusy(false);
    }
  };

  const submitDepartment = async (e: FormEvent) => {
    e.preventDefault();
    setOrgError(null);
    try {
      await hrApi.departments.create({
        code: deptCode,
        name_ar: deptName,
        is_active: true,
      });
      setDeptCode("");
      setDeptName("");
      await refreshOrg();
    } catch (err) {
      setOrgError(err instanceof Error ? err.message : "تعذّر حفظ الإدارة");
    }
  };

  const submitGrade = async (e: FormEvent) => {
    e.preventDefault();
    setOrgError(null);
    try {
      await hrApi.jobGrades.create({
        code: gradeCode,
        name_ar: gradeName,
        is_active: true,
      });
      setGradeCode("");
      setGradeName("");
      await refreshOrg();
    } catch (err) {
      setOrgError(err instanceof Error ? err.message : "تعذّر حفظ الدرجة");
    }
  };

  const submitPosition = async (e: FormEvent) => {
    e.preventDefault();
    setOrgError(null);
    try {
      await hrApi.jobPositions.create({
        code: posCode,
        name_ar: posName,
        department: posDept ? Number(posDept) : null,
        grade: posGrade ? Number(posGrade) : null,
        is_active: true,
      });
      setPosCode("");
      setPosName("");
      setPosDept("");
      setPosGrade("");
      await refreshOrg();
    } catch (err) {
      setOrgError(err instanceof Error ? err.message : "تعذّر حفظ المسمى");
    }
  };

  const doSearch = async () => {
    await refreshEmployees();
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "إضافة موظف" : "الموظفون"}
        subtitle={
          isNew
            ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
            : "ملفات الموظفين والإدارات والمسميات الوظيفية وتاريخ الرواتب"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/hr/employees">← رجوع للقائمة</Link>
        </div>
      )}
      {companyCountry === "SA" && (
        <p className="muted">
          الشركة سعودية — تُطبق قواعد GOSI ولا توجد ضريبة دخل على الرواتب.
        </p>
      )}

      {isNew && (canCreate || canEdit) && (
        <Card
          title={
            editing ? `تعديل الموظف ${editing.full_name_ar}` : "بيانات الموظف"
          }
        >
          <form className="form-grid" onSubmit={submitEmployee}>
            <label className="field">
              <span>الكود *</span>
              <input
                value={form.code}
                onChange={(e) => setF("code", e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span>الاسم بالعربية *</span>
              <input
                value={form.full_name_ar}
                onChange={(e) => setF("full_name_ar", e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span>الاسم بالإنجليزية</span>
              <input
                value={form.full_name_en}
                onChange={(e) => setF("full_name_en", e.target.value)}
              />
            </label>
            <label className="field">
              <span>الفرع *</span>
              <select
                value={form.branch}
                onChange={(e) => setF("branch", e.target.value)}
                required
              >
                <option value="">— اختر الفرع —</option>
                {(branches.data ?? []).map((b) => (
                  <option key={b.id} value={String(b.id)}>
                    {b.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>الإدارة</span>
              <select
                value={form.department}
                onChange={(e) => setF("department", e.target.value)}
              >
                <option value="">— بدون إدارة —</option>
                {(departments.data ?? []).map((d) => (
                  <option key={d.id} value={String(d.id)}>
                    {d.name_ar}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>المسمى الوظيفي</span>
              <select
                value={form.position}
                onChange={(e) => setF("position", e.target.value)}
              >
                <option value="">— بدون مسمى —</option>
                {(positions.data ?? []).map((p) => (
                  <option key={p.id} value={String(p.id)}>
                    {p.name_ar}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>تاريخ التعيين *</span>
              <DateInput value={form.hire_date} onChange={(v) => setF("hire_date", v)} required />
            </label>
            {editing ? (
              <label className="field">
                <span>الراتب الأساسي (للعرض فقط)</span>
                <input value={fmtMoney(editing.basic_salary)} disabled />
              </label>
            ) : (
              <label className="field">
                <span>الراتب الأساسي *</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={form.basic_salary}
                  onChange={(e) => setF("basic_salary", e.target.value)}
                  required
                />
              </label>
            )}
            <label className="field">
              <span>العملة *</span>
              <select
                value={form.currency}
                onChange={(e) => setF("currency", e.target.value)}
                required
              >
                <option value="">— اختر العملة —</option>
                {(currencies.data ?? []).map((c) => (
                  <option key={c.id} value={String(c.id)}>
                    {c.code} — {c.name ?? c.name_ar ?? ""}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>الحالة *</span>
              <select
                value={form.status}
                onChange={(e) => setF("status", e.target.value)}
              >
                {Object.entries(EMP_STATUS_LABELS).map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>نوع العقد *</span>
              <select
                value={form.contract_type}
                onChange={(e) => setF("contract_type", e.target.value)}
              >
                {Object.entries(CONTRACT_LABELS).map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>البريد الإلكتروني</span>
              <input
                type="email"
                value={form.email}
                onChange={(e) => setF("email", e.target.value)}
              />
            </label>
            <label className="field">
              <span>الهاتف</span>
              <input
                value={form.phone}
                onChange={(e) => setF("phone", e.target.value)}
              />
            </label>
            <label className="field">
              <span>كود جهاز البصمة (اختياري)</span>
              <input
                value={form.device_code}
                onChange={(e) => setF("device_code", e.target.value)}
              />
            </label>
            <label className="field">
              <span>الأجر التأميني</span>
              <input
                type="number"
                step="0.01"
                min="0"
                value={form.insurance_wage}
                onChange={(e) => setF("insurance_wage", e.target.value)}
              />
            </label>
            <label className="field checkbox-field">
              <span>خاضع للتأمينات</span>
              <input
                type="checkbox"
                checked={form.is_insured}
                onChange={(e) => setF("is_insured", e.target.checked)}
              />
            </label>
            <label className="field checkbox-field">
              <span>سعودي الجنسية</span>
              <input
                type="checkbox"
                checked={form.is_saudi_national}
                onChange={(e) => setF("is_saudi_national", e.target.checked)}
              />
            </label>
            {form.is_saudi_national && (
              <label className="field checkbox-field">
                <span>
                  نظام GOSI الجديد (تسجيل 3 يوليو 2024 أو بعده — شريحة معاش
                  متصاعدة)
                </span>
                <input
                  type="checkbox"
                  checked={form.is_gosi_new_law}
                  onChange={(e) => setF("is_gosi_new_law", e.target.checked)}
                />
              </label>
            )}
            <div className="form-actions">
              <button
                className="btn btn-primary"
                type="submit"
                disabled={saving}
              >
                {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "حفظ الموظف"}
              </button>
              {editing && (
                <button
                  type="button"
                  className="btn btn-outline-secondary"
                  onClick={startCreate}
                >
                  إلغاء التعديل
                </button>
              )}
            </div>
          </form>
          <ErrorBox message={formError} />
          {editing && (
            <p className="muted small">
              الراتب الأساسي لا يُعدَّل من هنا — استخدم «تغيير الراتب» في بطاقة
              الموظف بالأسفل ليُحفظ الأثر التاريخي.
            </p>
          )}
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="قائمة الموظفين">
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-primary" to="/hr/employees/new">+ موظف جديد</Link>
        </div>
        <form
          className="form-grid"
          onSubmit={(e) => {
            e.preventDefault();
            void doSearch();
          }}
        >
          <label className="field">
            <span>بحث (كود / اسم / رقم قومي)</span>
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="ابحث…"
            />
          </label>
          <label className="field">
            <span>الحالة</span>
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
            >
              <option value="">— الكل —</option>
              {Object.entries(EMP_STATUS_LABELS).map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
          </label>
          <div className="form-actions">
            <button className="btn btn-primary" type="submit">
              بحث
            </button>
          </div>
        </form>
        {!employees.loading && !employees.error && (
          <p className="muted">عدد النتائج: {(employees.data ?? []).length}</p>
        )}
        {employees.loading ? (
          <Loading />
        ) : employees.error ? (
          <ErrorBox message={employees.error} />
        ) : (employees.data ?? []).length === 0 ? (
          <p className="muted">لا يوجد موظفون بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الكود</th>
                  <th>الاسم</th>
                  <th>الإدارة</th>
                  <th>المسمى</th>
                  <th>الفرع</th>
                  <th>الراتب الأساسي</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(employees.data ?? []).map((emp) => (
                  <tr
                    key={emp.id}
                    className={
                      selected?.id === emp.id ? "row-selected" : undefined
                    }
                  >
                    <td>{emp.code}</td>
                    <td>{emp.full_name_ar}</td>
                    <td>{emp.department_name ?? "—"}</td>
                    <td>{emp.position_name ?? "—"}</td>
                    <td>{emp.branch_name ?? "—"}</td>
                    <td>{fmtMoney(emp.basic_salary)}</td>
                    <td>
                      {EMP_STATUS_LABELS[(emp.status ?? "").toLowerCase()] ??
                        emp.status ??
                        "—"}
                    </td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-sm btn-outline-secondary"
                        onClick={() => setSelected(emp)}
                      >
                        التفاصيل
                      </button>{" "}
                      {canEdit && (
                        <button
                          type="button"
                          className="btn btn-sm btn-outline-secondary"
                          onClick={() => startEdit(emp)}
                        >
                          تعديل
                        </button>
                      )}{" "}
                      {canDelete && (
                        <button
                          type="button"
                          className="btn btn-sm btn-outline-danger"
                          onClick={() => void deleteEmployee(emp)}
                        >
                          حذف
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {selected && (
        <Card
          title={`ملف الموظف: ${selected.full_name_ar} (${selected.code}) — الراتب الأساسي الحالي ${fmtMoney(selected.basic_salary)}`}
        >
          <ErrorBox message={detailError} />
          {canEdit && (
            <form className="form-grid" onSubmit={submitSalaryChange}>
              <h3 className="card-subtitle">تغيير الراتب</h3>
              <label className="field">
                <span>الراتب الجديد *</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={newSalary}
                  onChange={(e) => setNewSalary(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span>تاريخ السريان *</span>
                <DateInput value={salaryDate} onChange={(v) => setSalaryDate(v)} required />
              </label>
              <label className="field">
                <span>نوع التغيير *</span>
                <select
                  value={salaryType}
                  onChange={(e) => setSalaryType(e.target.value)}
                >
                  {Object.entries(CHANGE_TYPE_LABELS).map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>السبب</span>
                <input
                  value={salaryReason}
                  onChange={(e) => setSalaryReason(e.target.value)}
                />
              </label>
              <div className="form-actions">
                <button
                  className="btn btn-primary"
                  type="submit"
                  disabled={detailBusy}
                >
                  {detailBusy ? "جارٍ الحفظ…" : "تسجيل تغيير الراتب"}
                </button>
              </div>
            </form>
          )}

          <h3 className="card-subtitle">العناصر المسندة</h3>
          {empComponents.loading ? (
            <Loading />
          ) : (empComponents.data ?? []).length === 0 ? (
            <p className="muted">
              لا توجد عناصر مسندة (العناصر القانونية تُسند تلقائيًا عند إنشاء
              الموظف).
            </p>
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>العنصر</th>
                    <th>القيمة</th>
                    <th>سارٍ من</th>
                    <th>سارٍ حتى</th>
                    <th>نشط</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {(empComponents.data ?? []).map((c) => (
                    <tr key={c.id}>
                      <td>{c.component_name ?? c.component}</td>
                      <td>{c.value != null ? fmtMoney(c.value) : "—"}</td>
                      <td>{c.effective_from}</td>
                      <td>{c.effective_to ?? "—"}</td>
                      <td>{c.is_active ? "نعم" : "لا"}</td>
                      <td>
                        {canEdit && (
                          <button
                            type="button"
                            className="btn btn-sm btn-outline-danger"
                            onClick={() => void removeComponent(c.id)}
                          >
                            حذف
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {canCreate && (
            <form className="form-grid" onSubmit={submitComponent}>
              <label className="field">
                <span>العنصر *</span>
                <select
                  value={compId}
                  onChange={(e) => setCompId(e.target.value)}
                  required
                >
                  <option value="">— اختر العنصر —</option>
                  {(payrollComponents.data ?? []).map((p) => (
                    <option key={p.id} value={String(p.id)}>
                      {p.code} — {p.name_ar}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>القيمة (فارغ = قيمة العنصر الافتراضية)</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={compValue}
                  onChange={(e) => setCompValue(e.target.value)}
                />
              </label>
              <label className="field">
                <span>سارٍ من *</span>
                <DateInput value={compFrom} onChange={(v) => setCompFrom(v)} required />
              </label>
              <label className="field">
                <span>سارٍ حتى</span>
                <DateInput value={compTo} onChange={(v) => setCompTo(v)} />
              </label>
              <div className="form-actions">
                <button
                  className="btn btn-primary"
                  type="submit"
                  disabled={detailBusy}
                >
                  إسناد العنصر
                </button>
              </div>
            </form>
          )}

          <h3 className="card-subtitle">تاريخ الرواتب</h3>
          {salaryHistory.loading ? (
            <Loading />
          ) : (salaryHistory.data ?? []).length === 0 ? (
            <p className="muted">لا يوجد تاريخ رواتب بعد.</p>
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>تاريخ السريان</th>
                    <th>الراتب السابق</th>
                    <th>الراتب الجديد</th>
                    <th>النوع</th>
                    <th>السبب</th>
                  </tr>
                </thead>
                <tbody>
                  {(salaryHistory.data ?? []).map((h) => (
                    <tr key={h.id}>
                      <td>{fmtDateDMY(h.effective_date)}</td>
                      <td>{fmtMoney(h.previous_salary)}</td>
                      <td>{fmtMoney(h.new_salary)}</td>
                      <td>
                        {CHANGE_TYPE_LABELS[h.change_type] ?? h.change_type}
                      </td>
                      <td>{h.reason ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <h3 className="card-subtitle">العقود</h3>
          {contracts.loading ? (
            <Loading />
          ) : (contracts.data ?? []).length === 0 ? (
            <p className="muted">لا توجد عقود مسجلة.</p>
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>النوع</th>
                    <th>من</th>
                    <th>إلى</th>
                    <th>الراتب المتعاقد عليه</th>
                  </tr>
                </thead>
                <tbody>
                  {(contracts.data ?? []).map((c) => (
                    <tr key={c.id}>
                      <td>
                        {CONTRACT_LABELS[c.contract_type] ?? c.contract_type}
                      </td>
                      <td>{fmtDateDMY(c.start_date)}</td>
                      <td>{c.end_date ?? "—"}</td>
                      <td>{fmtMoney(c.salary)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {canCreate && (
            <form className="form-grid" onSubmit={submitContract}>
              <label className="field">
                <span>نوع العقد *</span>
                <select
                  value={contractType}
                  onChange={(e) => setContractType(e.target.value)}
                >
                  {Object.entries(CONTRACT_LABELS).map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>بداية العقد *</span>
                <DateInput value={contractStart} onChange={(v) => setContractStart(v)} required />
              </label>
              <label className="field">
                <span>نهاية العقد</span>
                <DateInput value={contractEnd} onChange={(v) => setContractEnd(v)} />
              </label>
              <label className="field">
                <span>الراتب المتعاقد عليه *</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={contractSalary}
                  onChange={(e) => setContractSalary(e.target.value)}
                  required
                />
              </label>
              <div className="form-actions">
                <button
                  className="btn btn-primary"
                  type="submit"
                  disabled={detailBusy}
                >
                  إضافة عقد
                </button>
              </div>
            </form>
          )}
          <EmployeeExtras employee={selected} canEdit={canEdit} />
          <EmployeeFamilyBenefits employee={selected} canEdit={canEdit} />
        </Card>
      )}

      <Card title="الهيكل التنظيمي — الإدارات والدرجات والمسميات الوظيفية">
        <ErrorBox message={orgError} />
        {canCreate && (
          <>
            <form className="form-grid" onSubmit={submitDepartment}>
              <h3 className="card-subtitle">إدارة جديدة</h3>
              <label className="field">
                <span>كود الإدارة *</span>
                <input
                  value={deptCode}
                  onChange={(e) => setDeptCode(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span>اسم الإدارة *</span>
                <input
                  value={deptName}
                  onChange={(e) => setDeptName(e.target.value)}
                  required
                />
              </label>
              <div className="form-actions">
                <button className="btn btn-primary" type="submit">
                  إضافة إدارة
                </button>
              </div>
            </form>
            <form className="form-grid" onSubmit={submitGrade}>
              <h3 className="card-subtitle">درجة وظيفية جديدة</h3>
              <label className="field">
                <span>كود الدرجة *</span>
                <input
                  value={gradeCode}
                  onChange={(e) => setGradeCode(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span>اسم الدرجة *</span>
                <input
                  value={gradeName}
                  onChange={(e) => setGradeName(e.target.value)}
                  required
                />
              </label>
              <div className="form-actions">
                <button className="btn btn-primary" type="submit">
                  إضافة درجة
                </button>
              </div>
            </form>
            <form className="form-grid" onSubmit={submitPosition}>
              <h3 className="card-subtitle">مسمى وظيفي جديد</h3>
              <label className="field">
                <span>كود المسمى *</span>
                <input
                  value={posCode}
                  onChange={(e) => setPosCode(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span>اسم المسمى *</span>
                <input
                  value={posName}
                  onChange={(e) => setPosName(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span>الإدارة</span>
                <select
                  value={posDept}
                  onChange={(e) => setPosDept(e.target.value)}
                >
                  <option value="">— بدون إدارة —</option>
                  {(departments.data ?? []).map((d) => (
                    <option key={d.id} value={String(d.id)}>
                      {d.name_ar}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>الدرجة</span>
                <select
                  value={posGrade}
                  onChange={(e) => setPosGrade(e.target.value)}
                >
                  <option value="">— بدون درجة —</option>
                  {(grades.data ?? []).map((g) => (
                    <option key={g.id} value={String(g.id)}>
                      {g.name_ar}
                    </option>
                  ))}
                </select>
              </label>
              <div className="form-actions">
                <button className="btn btn-primary" type="submit">
                  إضافة مسمى
                </button>
              </div>
            </form>
          </>
        )}
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>الإدارات</th>
                <th>الدرجات الوظيفية</th>
                <th>المسميات الوظيفية</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>
                  {(departments.data ?? [])
                    .map((d) => `${d.code} — ${d.name_ar}`)
                    .join("، ") || "—"}
                </td>
                <td>
                  {(grades.data ?? [])
                    .map((g) => `${g.code} — ${g.name_ar}`)
                    .join("، ") || "—"}
                </td>
                <td>
                  {(positions.data ?? [])
                    .map((p) => `${p.code} — ${p.name_ar}`)
                    .join("، ") || "—"}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </Card>

      <LeavePolicyCard companyId={companyId ?? 0} canEdit={canEdit} />
        </>
      )}
    </div>
  );
}

const LEAVE_KIND_LABELS: Record<string, string> = {
  annual: "سنوية",
  sick: "مرضية",
  emergency: "طارئة",
};

/** رصيد الإجازات + مكافأة نهاية الخدمة + مكافآت وجزاءات الموظف المختار. */
export function EmployeeExtras({
  employee,
  canEdit,
}: {
  employee: Employee;
  canEdit: boolean;
}) {
  const [reloadKey, setReloadKey] = useState(0);
  const balance = useLoad<LeaveBalance>(
    () => apiGet<LeaveBalance>(`/hr/employees/${employee.id}/leave_balance/`),
    [employee.id, reloadKey],
  );
  const eos = useLoad<EndOfService>(
    () => apiGet<EndOfService>(`/hr/employees/${employee.id}/end_of_service/`),
    [employee.id, reloadKey],
  );
  const bonuses = useLoad<EmployeeBonus[]>(
    () =>
      apiGet<EmployeeBonus[]>(`/hr/employee-bonuses/?employee=${employee.id}`),
    [employee.id, reloadKey],
  );
  const disciplinary = useLoad<EmployeeDisciplinary[]>(
    () =>
      apiGet<EmployeeDisciplinary[]>(
        `/hr/employee-disciplinary/?employee=${employee.id}`,
      ),
    [employee.id, reloadKey],
  );
  const [bonusAmount, setBonusAmount] = useState("");
  const [bonusDate, setBonusDate] = useState(today());
  const [bonusReason, setBonusReason] = useState("");
  const [discDate, setDiscDate] = useState(today());
  const [discType, setDiscType] = useState("warning");
  const [discReason, setDiscReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submitBonus = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await apiPost<EmployeeBonus>("/hr/employee-bonuses/", {
        employee: employee.id,
        bonus_date: bonusDate,
        amount: Number(bonusAmount),
        reason: bonusReason,
      });
      setBonusAmount("");
      setBonusReason("");
      setReloadKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حفظ المكافأة");
    } finally {
      setBusy(false);
    }
  };

  const submitDisciplinary = async (e: FormEvent) => {
    e.preventDefault();
    const actionLabel =
      {
        warning: "إنذار",
        deduction: "خصم",
        suspension: "إيقاف",
        termination: "فصل",
      }[discType] ?? discType;
    if (
      !window.confirm(
        `تسجيل جزاء «${actionLabel}» على الموظف ${employee.full_name_ar} بتاريخ ${discDate}` +
          (discReason ? ` — السبب: ${discReason}` : "") +
          "؟ الجزاء يُحفظ في ملف الموظف ولا يُحذف.",
      )
    )
      return;
    setError(null);
    setBusy(true);
    try {
      await apiPost<EmployeeDisciplinary>("/hr/employee-disciplinary/", {
        employee: employee.id,
        action_date: discDate,
        action: discType,
        description: discReason,
      });
      setDiscReason("");
      setReloadKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حفظ الجزاء");
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <h3 className="card-subtitle">
        رصيد الإجازات — {new Date().getFullYear()}
      </h3>
      {balance.loading ? (
        <Loading />
      ) : balance.error ? (
        <ErrorBox message={balance.error} />
      ) : balance.data ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>النوع</th>
                <th>الاستحقاق</th>
                <th>المستخدم</th>
                <th>المتبقي</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(balance.data.balances).map(([kind, b]) => (
                <tr key={kind}>
                  <td>{LEAVE_KIND_LABELS[kind] ?? kind}</td>
                  <td>{b.entitlement} يوم</td>
                  <td>{b.used} يوم</td>
                  <td>
                    <strong>{b.remaining} يوم</strong>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      <h3 className="card-subtitle">مكافأة نهاية الخدمة (تقديرية حتى اليوم)</h3>
      {eos.loading ? (
        <Loading />
      ) : eos.error ? (
        <ErrorBox message={eos.error} />
      ) : eos.data ? (
        <p className="muted">
          سنوات الخدمة: {eos.data.years_of_service} — الأشهر المستحقة:{" "}
          {eos.data.months_due} — على آخر راتب أساسي{" "}
          {fmtMoney(eos.data.basic_salary)} — المكافأة:{" "}
          <strong>{fmtMoney(eos.data.amount)}</strong>
          <br />
          <span className="small">
            القاعدة: نصف شهر عن كل سنة من أول 5 سنوات، ثم شهر كامل عن كل سنة
            بعدها. سجل تقديري فقط — لا يرحّل قيدًا ولا يصرف تلقائيًا.
          </span>
        </p>
      ) : null}

      <h3 className="card-subtitle">المكافآت والجزاءات (سجلات فقط)</h3>
      <ErrorBox message={error} />
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>النوع</th>
              <th>التاريخ</th>
              <th>المبلغ/الإجراء</th>
              <th>السبب</th>
            </tr>
          </thead>
          <tbody>
            {(bonuses.data ?? []).map((b) => (
              <tr key={`b-${b.id}`}>
                <td>مكافأة</td>
                <td>{fmtDateDMY(b.bonus_date)}</td>
                <td>{fmtMoney(b.amount)}</td>
                <td>{b.reason ?? "—"}</td>
              </tr>
            ))}
            {(disciplinary.data ?? []).map((d) => (
              <tr key={`d-${d.id}`}>
                <td>جزاء</td>
                <td>{fmtDateDMY(d.action_date)}</td>
                <td>{d.action}</td>
                <td>{d.description ?? "—"}</td>
              </tr>
            ))}
            {(bonuses.data ?? []).length === 0 &&
              (disciplinary.data ?? []).length === 0 && (
                <tr>
                  <td colSpan={4} className="muted">
                    لا مكافآت ولا جزاءات مسجلة.
                  </td>
                </tr>
              )}
          </tbody>
        </table>
      </div>
      {canEdit && (
        <>
          <form className="form-grid" onSubmit={submitBonus}>
            <h3 className="card-subtitle">تسجيل مكافأة</h3>
            <label className="field">
              <span>المبلغ *</span>
              <input
                type="number"
                step="0.01"
                min="0"
                value={bonusAmount}
                onChange={(e) => setBonusAmount(e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span>التاريخ *</span>
              <DateInput value={bonusDate} onChange={(v) => setBonusDate(v)} required />
            </label>
            <label className="field">
              <span>السبب</span>
              <input
                value={bonusReason}
                onChange={(e) => setBonusReason(e.target.value)}
              />
            </label>
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={busy}>
                تسجيل المكافأة
              </button>
            </div>
          </form>
          <form className="form-grid" onSubmit={submitDisciplinary}>
            <h3 className="card-subtitle">تسجيل جزاء</h3>
            <label className="field">
              <span>التاريخ *</span>
              <DateInput value={discDate} onChange={(v) => setDiscDate(v)} required />
            </label>
            <label className="field">
              <span>الإجراء *</span>
              <select
                value={discType}
                onChange={(e) => setDiscType(e.target.value)}
              >
                <option value="warning">إنذار</option>
                <option value="deduction">خصم</option>
                <option value="suspension">إيقاف</option>
                <option value="termination">فصل</option>
              </select>
            </label>
            <label className="field">
              <span>السبب *</span>
              <input
                value={discReason}
                onChange={(e) => setDiscReason(e.target.value)}
                required
              />
            </label>
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={busy}>
                تسجيل الجزاء
              </button>
            </div>
          </form>
        </>
      )}
    </>
  );
}

/** سياسة الإجازات للشركة — الاستحقاق السنوي لكل نوع. */
function LeavePolicyCard({
  companyId,
  canEdit,
}: {
  companyId: number;
  canEdit: boolean;
}) {
  const policy = useLoad<LeavePolicy>(
    () => apiGet<LeavePolicy>(`/hr/leave-policy/?company=${companyId}`),
    [companyId],
  );
  const [annual, setAnnual] = useState("");
  const [sick, setSick] = useState("");
  const [emergency, setEmergency] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const save = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setMsg(null);
    setSaving(true);
    try {
      const data = await apiPut<LeavePolicy>(
        `/hr/leave-policy/?company=${companyId}`,
        {
          annual_days: Number(annual || policy.data?.annual_days || 21),
          sick_days: Number(sick || policy.data?.sick_days || 7),
          emergency_days: Number(emergency || policy.data?.emergency_days || 6),
        },
      );
      policy.setData(data);
      setMsg("تم حفظ سياسة الإجازات.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر الحفظ");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card title="سياسة الإجازات — الاستحقاق السنوي">
      <p className="muted">
        الافتراضي: 21 يومًا سنوية، 7 مرضية، 6 طارئة. رصيد كل موظف = الاستحقاق −
        الإجازات المعتمدة في السنة.
      </p>
      {policy.loading ? (
        <Loading />
      ) : policy.error ? (
        <ErrorBox message={policy.error} />
      ) : policy.data ? (
        <form className="form-grid" onSubmit={save}>
          <label className="field">
            <span>إجازة سنوية (يوم)</span>
            <input
              type="number"
              min="0"
              value={annual || String(policy.data.annual_days)}
              onChange={(e) => setAnnual(e.target.value)}
              disabled={!canEdit}
            />
          </label>
          <label className="field">
            <span>إجازة مرضية (يوم)</span>
            <input
              type="number"
              min="0"
              value={sick || String(policy.data.sick_days)}
              onChange={(e) => setSick(e.target.value)}
              disabled={!canEdit}
            />
          </label>
          <label className="field">
            <span>إجازة طارئة (يوم)</span>
            <input
              type="number"
              min="0"
              value={emergency || String(policy.data.emergency_days)}
              onChange={(e) => setEmergency(e.target.value)}
              disabled={!canEdit}
            />
          </label>
          {canEdit && (
            <div className="form-actions">
              <button
                className="btn btn-primary"
                type="submit"
                disabled={saving}
              >
                {saving ? "جارٍ الحفظ…" : "حفظ السياسة"}
              </button>
            </div>
          )}
        </form>
      ) : null}
      <ErrorBox message={error} />
      {msg && <p style={{ color: "var(--success)" }}>{msg}</p>}
    </Card>
  );
}
