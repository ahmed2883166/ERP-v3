import { useEffect, useState, type FormEvent } from "react";
import { useCompanyModule } from "../../hooks/useCompanyModule";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiDownload,
  apiGet,
  apiOpenHtml,
  apiPatch,
  apiPost,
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
  type JobPosition,
  type LeaveBalance,
  type SalaryHistoryEntry,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import {
  Card,
  ErrorBox,
  Loading,
  PageHeader,
  StatusBadge,
  useLoad,
  type BadgeTone, CreateLink,
  DataTable,
} from "../../components/ui";
import { useDebouncedValue } from "../../components/ListFilters";
import { ExtraOptions } from "../../components/ExtraOptions";
import EmployeeFamilyBenefits from "./EmployeeFamilyBenefits";
import { AttachmentsCard } from "../../components/Attachments";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { RowActions } from "../../components/RowActions";
import { EmptyState } from "../../components/EmptyState";
import { resolveDefaultBranch } from "../../hooks/useDefaultBranch";
import { labelOfStatus } from "../../labels";

const EMP_STATUS_LABELS: Record<string, string> = {
  active: "نشط",
  leave: "في إجازة",
  unpaid_leave: "إجازة بدون راتب",
  suspended: "موقوف",
  resigned: "مستقيل",
  retired: "معاش",
};

/** لون شارة الحالة: أخضر للنشط، كهرماني للإجازات، أحمر للموقوف، رمادي للمنتهي. */
const EMP_STATUS_TONE: Record<string, BadgeTone> = {
  active: "green",
  leave: "amber",
  unpaid_leave: "amber",
  suspended: "red",
  resigned: "grey",
  retired: "grey",
};

/** تبويبات الحالة السريعة أعلى القائمة (الحالات الأخرى تبقى في فلتر الحالة). */
const STATUS_TABS: { value: string; label: string }[] = [
  { value: "", label: "الكل" },
  { value: "active", label: "نشط" },
  { value: "leave", label: "إجازة" },
  { value: "suspended", label: "موقوف" },
];

const PAGE_SIZE = 8;

/**
 * تابات ملف الموظف بالشكل الموحّد: رئيسية · بنود · سجل.
 * مفيش تاب «قيود»: الموظف نفسه مش بيعمل قيد محاسبي — القيود بتتولد على
 * مسير الرواتب، فتاب القيود مكانه شاشة المسير مش ملف الموظف.
 */
const CARD_TABS: { value: "main" | "components" | "log"; label: string }[] = [
  { value: "main", label: "رئيسية" },
  { value: "components", label: "بنود" },
  { value: "log", label: "سجل" },
];

/** حرف الأفاتار: أول حرف من الاسم، ويتحمل الاسم الفارغ. */
function initialOf(name: string): string {
  const trimmed = (name ?? "").trim();
  return trimmed ? Array.from(trimmed)[0] : "؟";
}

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
  // بند ٥١: الطبيب موظف بعلامة — التخصص وقيمة الكشف تُحرَّر من ملف الموظف.
  is_doctor: boolean;
  medical_specialty: string;
  consultation_fee: string;
}

const EMPTY_FORM: Omit<EmpForm, "branch"> = {
  code: "",
  full_name_ar: "",
  full_name_en: "",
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
  is_doctor: false,
  medical_specialty: "",
  consultation_fee: "0",
};

export default function EmployeesPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("hr:create");
  // الزر يظهر على السجل اللي ينفع يتعمله إعادة تعيين بس: خدمة منتهية.
  // باقي الحراس (تسوية مرحّلة، سجل جديد سابق، تاريخ سليم) في الباك إند.
  const canRehire = (emp: Employee) =>
    statusOf(emp) === "resigned" || statusOf(emp) === "retired";
  // شاشتان: قائمة الموظفين ومسار إضافة/تعديل موظف.
  const isNew = Boolean(useMatch("/hr/employees/new"));
  const editMatch = useMatch("/hr/employees/:id/edit");
  const editId = editMatch ? Number(editMatch.params.id) : null;
  const navigate = useNavigate();
  const canEdit = hasPerm("hr:edit");
  // حذف الموظف بلا أي تعامل يحتاج hr:edit لا hr:delete (قرار أحمد ٢٧/١٢:
  // لا كود صلاحية جديد). الحارس الحقيقي هو منع الحذف عند وجود تعامل.
  const canDelete = hasPerm("hr:edit");
  // الراتب والرقم القومي والحساب البنكي بيانات مرتّبات (hr:view_payroll)،
  // مفصولة عن صلاحية عرض ملف الموظف (بند 18/12 LM-003).
  const canViewPayroll = hasPerm("hr:view_payroll");
  const companyId = companyIdOf(user);
  // «طبيب» علامة طبية لا سمة موارد بشرية: تظهر في شاشة الموظف **فقط** لما
  // يكون موديول الطبي مفعّلًا للشركة، وتبقى في مكانها داخل موديول الطبي.
  const medicalActive = useCompanyModule(companyId, "medical");

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [statusFilter, setStatusFilter] = useState("");
  const [doctorsOnly, setDoctorsOnly] = useState(false);
  const [page, setPage] = useState(1);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState<Employee | null>(null);
  // شاشة إنشاء: تبدأ بفرع الترويسة بدل حقل فارغ (بند ٩٩).
  const defaultBranch = resolveDefaultBranch(user?.branch);
  const [form, setForm] = useState<EmpForm>(() => ({ ...EMPTY_FORM, branch: defaultBranch }));
  const [selected, setSelected] = useState<Employee | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [detailBusy, setDetailBusy] = useState(false);

  // Salary change
  const [newSalary, setNewSalary] = useState("");
  const [salaryDate, setSalaryDate] = useState(today());
  const [salaryType, setSalaryType] = useState("adjustment");
  const [salaryReason, setSalaryReason] = useState("");

  // Assign component
  // تاب ملف الموظف المفتوح — البنود أولًا (قرار أحمد ٢٦/١٢).
  const [cardTab, setCardTab] = useState<(typeof CARD_TABS)[number]["value"]>("main");

  // Contract
  const [contractType, setContractType] = useState("permanent");
  const [contractStart, setContractStart] = useState(today());
  const [contractEnd, setContractEnd] = useState("");
  const [contractSalary, setContractSalary] = useState("");


  // البحث على الخادم (كود/اسم/رقم قومي)، وتصفية الحالة في الشاشة حتى تعمل
  // مع الحالات المسجّلة بحروف كبيرة.
  const employees = useLoad<Employee[]>(
    () => hrApi.employees.list(companyId ?? 0, { search: debouncedSearch || undefined }),
    [companyId, debouncedSearch],
  );
  // كروت الإحصاء تعرض إجمالي الشركة لا نتيجة البحث الحالية.
  const allEmployees = useLoad<Employee[]>(
    () => hrApi.employees.list(companyId ?? 0),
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
      search: debouncedSearch || undefined,
    });
    employees.setData(fresh);
    allEmployees.setData(await hrApi.employees.list(companyId ?? 0));
  };

  /** تصدير القائمة الظاهرة (بنفس البحث والفلتر) إلى ملف Excel من الخادم. */
  const exportExcel = async () => {
    setExportError(null);
    setExporting(true);
    try {
      const query = new URLSearchParams({ company: String(companyId ?? "") });
      if (debouncedSearch) query.set("search", debouncedSearch);
      if (statusFilter) query.set("status", statusFilter);
      await apiDownload(
        `/hr/employees/export/?${query.toString()}`,
        `employees-${todayISO()}.xlsx`,
      );
    } catch (e: unknown) {
      setExportError(e instanceof Error ? e.message : "تعذّر تصدير القائمة");
    } finally {
      setExporting(false);
    }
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
    setForm({ ...EMPTY_FORM, branch: defaultBranch, currency: cur ? String(cur.id) : "" });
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
      is_doctor: Boolean(emp.is_doctor),
      medical_specialty: emp.medical_specialty ?? "",
      consultation_fee: String(emp.consultation_fee ?? 0),
      hire_date: emp.hire_date,
      basic_salary: emp.basic_salary == null ? "" : String(emp.basic_salary),
      currency: String(emp.currency),
      is_insured: !!emp.is_insured,
      insurance_wage: emp.insurance_wage == null ? "" : String(emp.insurance_wage),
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

  // افتح الموظف المقصود مباشرة، حتى لو لم يكن في صفحة نتائج القائمة الحالية.
  const editRecord = useLoad<Employee | null>(
    () => editId !== null && canEdit ? hrApi.employees.get(editId) : Promise.resolve(null),
    [editId, canEdit],
  );
  useEffect(() => {
    if (isNew && editing) startCreate();
    const emp = editRecord.data;
    if (canEdit && editId === emp?.id && editing?.id !== emp?.id && emp) startEdit(emp);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isNew, editId, canEdit, editRecord.data]);

  const submitEmployee = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId || (editId !== null ? !canEdit || editing?.id !== editId : !canCreate || !!editing)) return;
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
        is_doctor: form.is_doctor,
        medical_specialty: form.medical_specialty || "",
        consultation_fee: Number(form.consultation_fee || 0),
        hire_date: form.hire_date,
        currency: Number(form.currency),
        is_insured: form.is_insured,
        // بنود سعودية: لا تُرسل لشركة غير سعودية (والسيرفر يرفضها أيضًا).
        is_saudi_national: companyCountry === "SA" ? form.is_saudi_national : false,
        is_gosi_new_law: companyCountry === "SA" ? form.is_gosi_new_law : false,
        status: form.status,
        contract_type: form.contract_type,
        email: form.email || "",
        phone: form.phone || "",
        device_code: form.device_code || "",
      };
      // الأجر التأميني لا يُرسل ممن لا يرى بيانات المرتبات: الحقل مخفي
      // عنده، والخادم يرفض كتابته بلا hr:view_payroll.
      if (canViewPayroll) body.insurance_wage = Number(form.insurance_wage || 0);
      if (editing) {
        await hrApi.employees.update(editing.id, body);
      } else {
        body.basic_salary = Number(form.basic_salary);
        await hrApi.employees.create(body);
      }
      setForm({ ...EMPTY_FORM, branch: defaultBranch });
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
    // الحذف نهائي: مفيش تراجع، والرسالة تقول كده صريح قبل التأكيد.
    const confirmed = window.confirm(
      `حذف الموظف ${emp.full_name_ar} (${emp.code})؟\n\n` +
        "الحذف نهائي ومش بيرجع، والموظف بيختفي من كل القوائم والعدّادات والتقارير.\n" +
        "مسموح فقط لو مفيش له أي تعامل (مرتبات · سلفة · جزاء · علاوة · تأمين · حضور · إجازة · عهد).\n" +
        "لو عليه أي تعامل، النظام هيرفض ويقول السبب — استخدم «إنهاء الخدمة» أو الإيقاف بدل الحذف.",
    );
    if (!confirmed) return;
    try {
      await hrApi.employees.remove(emp.id);
      if (selected?.id === emp.id) setSelected(null);
      await refreshEmployees();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف الموظف");
    }
  };

  const rehireEmployee = async (emp: Employee) => {
    // الرسالة تقول الحقيقة: دي بتنشئ **سجل جديد**، ومش بتفتح القديم.
    const confirmed = window.confirm(
      `إعادة تعيين ${emp.full_name_ar} (${emp.code})؟\n\n` +
        "هيتعمل سجل موظف جديد بفترة خدمة جديدة تبدأ من تاريخ التعيين الجديد، " +
        "والسجل الحالي يفضل مغلق بتاريخ خروجه. مفيش فتح للسجل القديم.",
    );
    if (!confirmed) return;
    const hireDate = window.prompt("تاريخ التعيين الجديد (YYYY-MM-DD)", todayISO());
    if (!hireDate) return;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(hireDate)) {
      setFormError("تاريخ التعيين غير صحيح — الصيغة YYYY-MM-DD.");
      return;
    }
    try {
      await hrApi.employees.rehire(emp.id, { hire_date: hireDate });
      setFormError(null);
      await refreshEmployees();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّرت إعادة التعيين");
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




  // صفوف الصفحة الحالية: الترقيم داخل الشاشة على نفس نتيجة البحث.
  const statusOf = (emp: Employee) => (emp.status ?? "").toLowerCase();
  // بند ٥١ (طبي): تبويب «الأطباء» — نفس سجلات الموظفين مفلترة بعلامة
  // الطبيب، فلا جدول أطباء منفصل ولا سجلان لنفس الشخص.
  const filteredEmployees = (employees.data ?? [])
    .filter((emp) => !statusFilter || statusOf(emp) === statusFilter)
    .filter((emp) => !doctorsOnly || emp.is_doctor);
  const totalPages = Math.max(1, Math.ceil(filteredEmployees.length / PAGE_SIZE));
  const currentPage = Math.min(page, totalPages);
  const pageStart = (currentPage - 1) * PAGE_SIZE;
  const pageRows = filteredEmployees.slice(pageStart, pageStart + PAGE_SIZE);
  const statSource = allEmployees.data ?? employees.data ?? [];
  const stats = {
    total: statSource.length,
    active: statSource.filter((emp) => statusOf(emp) === "active").length,
    leave: statSource.filter((emp) => statusOf(emp) === "leave").length,
  };
  useEffect(() => {
    setPage(1);
  }, [debouncedSearch, statusFilter, doctorsOnly]);

  return (
    <div>
      <PageHeader
        title={
          editId !== null ? "تعديل موظف" : isNew ? "إضافة موظف" : "الموظفون"
        }
        subtitle={
          isNew
            ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
            : "ملفات الموظفين والإدارات والمسميات الوظيفية وتاريخ الرواتب"
        }
      />
      {(isNew || editId !== null) && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/hr/employees">← رجوع للقائمة</Link>
        </div>
      )}
      {companyCountry === "SA" && (
        <p className="muted">
          الشركة سعودية — تُطبق قواعد GOSI ولا توجد ضريبة دخل على الرواتب.
        </p>
      )}

      {editId !== null && canEdit && editRecord.loading && <Loading />}
      {editId !== null && canEdit && <ErrorBox message={editRecord.error} />}
      {(editId !== null ? canEdit && editing?.id === editId : isNew && canCreate && !editing) && (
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
            {medicalActive && (
              <>
                <label className="field">
                  <span>طبيب؟</span>
                  <input
                    type="checkbox"
                    checked={form.is_doctor}
                    onChange={(e) => setF("is_doctor", e.target.checked)}
                  />
                </label>
                {form.is_doctor && (
                  <>
                    <label className="field">
                      <span>التخصص الطبي</span>
                      <input
                        value={form.medical_specialty}
                        onChange={(e) => setF("medical_specialty", e.target.value)}
                      />
                    </label>
                    <label className="field">
                      <span>قيمة الكشف الافتراضية</span>
                      <input
                        type="number"
                        step="0.01"
                        min="0"
                        value={form.consultation_fee}
                        onChange={(e) => setF("consultation_fee", e.target.value)}
                      />
                    </label>
                  </>
                )}
              </>
            )}
            <label className="field">
              <span>تاريخ التعيين *</span>
              <DateInput value={form.hire_date} onChange={(v) => setF("hire_date", v)} required />
            </label>
            {editing ? (
              canViewPayroll && (
                <label className="field">
                  <span>الراتب الأساسي (للعرض فقط)</span>
                  <input value={fmtMoney(editing.basic_salary)} disabled />
                </label>
              )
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
            {/* خيارات إضافية (قرار ٢ يناير): بيانات الاتصال والبصمة والتأمين
                ثانوية في فورم الموظف — مخفية افتراضيًا والشاشة تفضل نضيفة.
                القيم المخفية تفضل في حالة الفورم فالحفظ ما بيتأثرش. */}
            <ExtraOptions label="خيارات إضافية (الاتصال · البصمة · التأمين)">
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
            {canViewPayroll && (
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
            )}
            <label className="field checkbox-field">
              <span>خاضع للتأمينات</span>
              <input
                type="checkbox"
                checked={form.is_insured}
                onChange={(e) => setF("is_insured", e.target.checked)}
              />
            </label>
            {/* الجنسية ونظام GOSI الجديد بندان سعوديان — لا يظهران لشركة مصر
                (وفي مصر: «خاضع للتأمينات» و«الأجر التأميني» أعلاه). */}
            {companyCountry === "SA" && (
              <label className="field checkbox-field">
                <span>سعودي الجنسية</span>
                <input
                  type="checkbox"
                  checked={form.is_saudi_national}
                  onChange={(e) => setF("is_saudi_national", e.target.checked)}
                />
              </label>
            )}
            {companyCountry === "SA" && form.is_saudi_national && (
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
            </ExtraOptions>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "حفظ الموظف"}
              </Button>
              {editing && (
                <Button variant="outline-secondary" type="button" onClick={startCreate}>
                  إلغاء التعديل
                </Button>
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

      {!isNew && editId === null && (
        <>
      <div className="list-stats">
        <div className="list-stat">
          <span className="list-stat-label">إجمالي الموظفين</span>
          <span className="list-stat-value">{allEmployees.loading ? "—" : stats.total}</span>
        </div>
        <div className="list-stat">
          <span className="list-stat-label">نشط</span>
          <span className="list-stat-value">{allEmployees.loading ? "—" : stats.active}</span>
        </div>
        <div className="list-stat">
          <span className="list-stat-label">في إجازة</span>
          <span className="list-stat-value">{allEmployees.loading ? "—" : stats.leave}</span>
        </div>
      </div>

      <Card>
        <div className="list-toolbar">
          <div className="chip-tabs" role="tablist" aria-label="تصفية الموظفين بالحالة">
            {STATUS_TABS.map((tab) => (
              <Button plain key={tab.value || "all"} type="button" className="chip-tab" role="tab" aria-selected={statusFilter === tab.value} onClick={() => setStatusFilter(tab.value)}
              >
                {tab.label}
              </Button>
            ))}
            {medicalActive && (
              <Button
                plain
                type="button"
                className="chip-tab"
                role="tab"
                aria-selected={doctorsOnly}
                onClick={() => setDoctorsOnly((prev) => !prev)}
              >
                الأطباء
              </Button>
            )}
          </div>
          <div className="toolbar-meta">
            <span className="result-count">عدد النتائج: {filteredEmployees.length}</span>
            <Button size="sm" variant="secondary" type="button" onClick={() => void exportExcel()}
              disabled={exporting}
            >
              {exporting ? "جارٍ التصدير…" : "تصدير Excel"}
            </Button>
          </div>
        </div>
        <div className="filter-row">
          <div className="search-field">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
              <circle cx="11" cy="11" r="7" />
              <path d="m20 20-3.5-3.5" strokeLinecap="round" />
            </svg>
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="ابحث بالكود أو الاسم أو الرقم القومي…"
              aria-label="بحث في الموظفين"
            />
            {search !== "" && (
              <Button plain type="button" className="search-clear" onClick={() => setSearch("")}
                aria-label="مسح البحث"
              >
                ✕
              </Button>
            )}
          </div>
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            aria-label="فلتر الحالة"
          >
            <option value="">كل الحالات</option>
            {Object.entries(EMP_STATUS_LABELS).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
          <CreateLink className="btn btn-primary" to="/hr/employees/new">+ موظف جديد</CreateLink>
        </div>
        <ErrorBox message={exportError} />
        {employees.loading ? (
          <Loading />
        ) : employees.error ? (
          <ErrorBox message={employees.error} />
        ) : (
          <>
            <DataTable
              columns={[
                { key: "c1", header: "الكود", className: "nowrap", width: "5.5rem", render: (emp) => emp.code },
                {
                  // «الإدارة» و«المسمى» نزلوا سطرًا ثانويًا تحت الاسم: عمودان
                  // كانا يخرجان الجدول عن الحاوية عند 1024.
                  key: "c2",
                  header: "الاسم",
                  emphasis: "name",
                  render: (emp) => (
                    <div className="cell-person">
                      <span className="avatar" aria-hidden="true">{initialOf(emp.full_name_ar)}</span>
                      <span className="cell-person-name">{emp.full_name_ar}</span>
                    </div>
                  ),
                  secondary: (emp) =>
                    [emp.department_name, emp.position_name].filter(Boolean).join(" · ") || "—",
                },
                {
                  key: "c5",
                  header: "الحالة",
                  render: (emp) => (
                    <StatusBadge tone={EMP_STATUS_TONE[statusOf(emp)] ?? "grey"} dot>
                      {labelOfStatus(EMP_STATUS_LABELS, emp.status)}
                    </StatusBadge>
                  ),
                },
                {
                  key: "actions",
                  header: "إجراءات",
                  render: (emp) => (
                    <div className="row-actions">
                      {/* الإجراءات الثلاثة الأساسية ظاهرة في الصف (عرض · تعديل · حذف)،
                          والحذف آخرها بلون تحذيري، والباقي في «…». */}
                      <RowActions
                        primary={
                          <>
                            <Button variant="outline-primary" size="sm" type="button"
                              onClick={() => setSelected(emp)}>
                              التفاصيل
                            </Button>
                            {canEdit && (
                              <Button variant="outline-secondary" size="sm" type="button"
                                onClick={() => navigate(`/hr/employees/${emp.id}/edit`)}>
                                تعديل
                              </Button>
                            )}
                            {canDelete && (
                              <Button variant="outline-danger" size="sm" type="button"
                                onClick={() => void deleteEmployee(emp)}>
                                حذف
                              </Button>
                            )}
                          </>
                        }
                      >
                        {canCreate && canRehire(emp) && (
                          <Button size="sm" variant="secondary" type="button" onClick={() => void rehireEmployee(emp)}>
                            إعادة تعيين
                          </Button>
                        )}
                      </RowActions>
                    </div>
                  ),
                },
              ]}
              rows={pageRows}
              rowKey={(emp) => emp.id}
              rowClassName={(emp) => (selected?.id === emp.id ? "row-selected" : undefined)}
              emptyMessage={
                statusFilter || debouncedSearch
                  ? "لا يوجد موظفون مطابقون لهذا الفلتر."
                  : "لا يوجد موظفون بعد."
              }
              tableClassName="table--mobile-cards"
            />
            {filteredEmployees.length > 0 && (
              <div className="pager">
                <span className="pager-info">
                  عرض {pageStart + 1} إلى {Math.min(pageStart + PAGE_SIZE, filteredEmployees.length)} من{" "}
                  {filteredEmployees.length}
                </span>
                <div className="pager-buttons">
                  <Button plain type="button" className="pager-btn" onClick={() => setPage(Math.max(1, currentPage - 1))}
                    disabled={currentPage === 1}
                  >
                    السابق
                  </Button>
                  {Array.from({ length: totalPages }, (_, i) => i + 1).map((n) => (
                    <Button plain key={n} type="button" className="pager-btn" aria-current={n === currentPage ? "page" : undefined} aria-label={`الصفحة ${n}`} onClick={() => setPage(n)}
                    >
                      {n}
                    </Button>
                  ))}
                  <Button plain type="button" className="pager-btn" onClick={() => setPage(Math.min(totalPages, currentPage + 1))}
                    disabled={currentPage === totalPages}
                  >
                    التالي
                  </Button>
                </div>
              </div>
            )}
          </>
        )}
      </Card>
      {selected && (
        <Card
          title={`ملف الموظف: ${selected.full_name_ar} (${selected.code})${
            canViewPayroll ? ` — الراتب الأساسي الحالي ${fmtMoney(selected.basic_salary)}` : ""
          }`}
        >
          <ErrorBox message={detailError} />
          <div className="chip-tabs" role="tablist" aria-label="أقسام ملف الموظف">
            {CARD_TABS.map((tab) => (
              <Button plain key={tab.value} type="button" className="chip-tab" role="tab"
                aria-selected={cardTab === tab.value} onClick={() => setCardTab(tab.value)}>
                {tab.label}
              </Button>
            ))}
          </div>

          {canViewPayroll && (
            // ورقة دورة الحياة: تُفتح في تبويب جديد بنفس ورقة الطباعة الموحّدة.
            <div style={{ margin: "0.5rem 0 0.25rem" }}>
              <Button variant="outline-secondary" size="sm" type="button"
                onClick={() => void apiOpenHtml(`/hr/employees/${selected.id}/lifecycle-print/`)}>
                طباعة دورة حياة الموظف
              </Button>
            </div>
          )}

          <div hidden={cardTab !== "main"}>
            <div className="form-grid">
              <div><span className="muted">الكود</span><div>{selected.code}</div></div>
              <div><span className="muted">الاسم</span><div>{selected.full_name_ar}</div></div>
              <div><span className="muted">القسم</span><div>{selected.department_name || "—"}</div></div>
              <div><span className="muted">الوظيفة</span><div>{selected.position_name || "—"}</div></div>
              <div><span className="muted">الفرع</span><div>{selected.branch_name || "—"}</div></div>
              <div><span className="muted">تاريخ التعيين</span><div>{selected.hire_date ? fmtDateDMY(selected.hire_date) : "—"}</div></div>
              <div><span className="muted">الموبايل</span><div>{selected.phone || "—"}</div></div>
              <div><span className="muted">الحالة</span><div>{labelOfStatus(EMP_STATUS_LABELS, selected.status) || selected.employment_status || "—"}</div></div>
            </div>
            <EmployeeFamilyBenefits employee={selected} canCreate={canCreate} canDelete={canDelete} />
          </div>

          <div hidden={cardTab !== "components"}>
            <EmployeeComponentsTab
              components={empComponents.data ?? []}
              loading={empComponents.loading}
              canEdit={canEdit}
              onChanged={() => refreshDetail(selected.id)}
            />
          </div>

          <div hidden={cardTab !== "log"}>
            <h3 className="card-subtitle">الراتب والعقود</h3>
          {canEdit && canViewPayroll && (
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
                <Button variant="primary" type="submit" disabled={detailBusy}>
                  {detailBusy ? "جارٍ الحفظ…" : "تسجيل تغيير الراتب"}
                </Button>
              </div>
            </form>
          )}

          <h3 className="card-subtitle">تاريخ الرواتب</h3>
          {salaryHistory.loading ? (
            <Loading />
          ) : (salaryHistory.data ?? []).length === 0 ? (
            <p className="muted">لا يوجد تاريخ رواتب بعد.</p>
          ) : (
            <DataTable
              columns={[
                {
                  key: "c1",
                  header: "تاريخ السريان",
                  className: "nowrap",
                  render: (h) => fmtDateDMY(h.effective_date),
                },
                {
                  key: "c2",
                  header: "الراتب السابق",
                  numeric: true,
                  render: (h) => fmtMoney(h.previous_salary),
                },
                {
                  key: "c3",
                  header: "الراتب الجديد",
                  numeric: true,
                  render: (h) => fmtMoney(h.new_salary),
                },
                {
                  key: "c4",
                  header: "النوع",
                  render: (h) => CHANGE_TYPE_LABELS[h.change_type] ?? h.change_type,
                },
                { key: "c5", header: "السبب", render: (h) => h.reason ?? "—" },
              ]}
              rows={salaryHistory.data ?? []}
              rowKey={(h) => h.id}
  tableClassName="table--mobile-cards"
/>
          )}

          <h3 className="card-subtitle">العقود</h3>
          {contracts.loading ? (
            <Loading />
          ) : (contracts.data ?? []).length === 0 ? (
            <EmptyState title="لا توجد عقود مسجلة." />
          ) : (
            <DataTable
              columns={[
                {
                  key: "c1",
                  header: "النوع",
                  render: (c) => CONTRACT_LABELS[c.contract_type] ?? c.contract_type,
                },
                { key: "c2", header: "من", className: "nowrap", render: (c) => fmtDateDMY(c.start_date) },
                { key: "c3", header: "إلى", className: "nowrap", render: (c) => fmtDateDMY(c.end_date) },
                {
                  key: "c4",
                  header: "الراتب المتعاقد عليه",
                  numeric: true,
                  render: (c) => fmtMoney(c.salary),
                },
              ]}
              rows={contracts.data ?? []}
              rowKey={(c) => c.id}
  tableClassName="table--mobile-cards"
/>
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
                <Button variant="primary" type="submit" disabled={detailBusy}>
                  إضافة عقد
                </Button>
              </div>
            </form>
          )}
          </div>

          <div hidden={cardTab !== "log"}>
            <h3 className="card-subtitle">الإجازات والمكافآت</h3>
            <EmployeeExtras employee={selected} canCreate={canCreate} canViewPayroll={canViewPayroll} />
          </div>

          <div hidden={cardTab !== "log"}>
            <h3 className="card-subtitle">المرفقات</h3>
            {/* عقود ومستندات الموظف: كان hr.employee مسموحًا في الخادم بلا شاشة. */}
            <AttachmentsCard model="hr.employee" objectId={selected.id} title="مرفقات الموظف (عقد، مستندات)" />
          </div>
        </Card>
      )}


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
  canCreate,
  canViewPayroll,
}: {
  employee: Employee;
  canCreate: boolean;
  canViewPayroll: boolean;
}) {
  const [reloadKey, setReloadKey] = useState(0);
  const balance = useLoad<LeaveBalance>(
    () => apiGet<LeaveBalance>(`/hr/employees/${employee.id}/leave_balance/`),
    [employee.id, reloadKey],
  );
  // مكافأة نهاية الخدمة رقم مالي مشتق من الراتب: تُطلب لمشاهدي المرتبات فقط.
  const eos = useLoad<EndOfService | null>(
    () =>
      canViewPayroll
        ? apiGet<EndOfService>(`/hr/employees/${employee.id}/end_of_service/`)
        : Promise.resolve(null),
    [employee.id, reloadKey, canViewPayroll],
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
  const [discDate, setDiscDate] = useState(today());
  const [discType, setDiscType] = useState("warning");
  const [discReason, setDiscReason] = useState("");
  // خصم مالي على الجزاء: الخادم يقبله والشاشة كانت لا ترسله فيُسجَّل الجزاء بلا خصم.
  const [discDeduction, setDiscDeduction] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submitDisciplinary = async (e: FormEvent) => {
    e.preventDefault();
    if (!canCreate) return;
    const actionLabel =
      {
        warning: "إنذار",
        deduction: "خصم",
        suspension: "إيقاف",
        termination: "فصل",
      }[discType] ?? discType;
    if (
      !window.confirm(
        `تسجيل جزاء «${actionLabel}» على الموظف ${employee.full_name_ar} بتاريخ ${fmtDateDMY(discDate)}` +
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
        deduction_amount: discDeduction ? Number(discDeduction) : 0,
      });
      setDiscReason("");
      setDiscDeduction("");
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
        <DataTable
          columns={[
            { key: "c1", header: "النوع", render: (r) => LEAVE_KIND_LABELS[r.kind] ?? r.kind },
            { key: "c2", header: "الاستحقاق", numeric: true, render: (r) => `${r.entitlement} يوم` },
            { key: "c3", header: "المستخدم", numeric: true, render: (r) => `${r.used} يوم` },
            { key: "c4", header: "المتبقي", numeric: true, render: (r) => `${r.remaining} يوم` },
          ]}
          rows={Object.entries(balance.data.balances ?? {}).map(([kind, b]) => ({ kind, ...b }))}
          rowKey={(r) => r.kind}
          tableClassName="table--mobile-cards"
        />
      ) : null}

      {canViewPayroll && (
        <h3 className="card-subtitle">مكافأة نهاية الخدمة (تقديرية حتى اليوم)</h3>
      )}
      {!canViewPayroll ? null : eos.loading ? (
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
      <DataTable
        columns={[
          { key: "c1", header: "النوع", render: (r) => r.kind },
          { key: "c2", header: "التاريخ", className: "nowrap", render: (r) => fmtDateDMY(r.date) },
          { key: "c3", header: "المبلغ/الإجراء", numeric: true, render: (r) => r.amount },
          { key: "c4", header: "السبب", text: true, render: (r) => r.reason },
        ]}
        rows={[
          ...(bonuses.data ?? []).map((b) => ({
            key: `b-${b.id}`,
            kind: "مكافأة",
            date: b.bonus_date,
            amount: fmtMoney(b.amount),
            reason: b.reason ?? "—",
          })),
          ...(disciplinary.data ?? []).map((d) => ({
            key: `d-${d.id}`,
            kind: "جزاء",
            date: d.action_date,
            amount: d.action,
            reason: d.description ?? "—",
          })),
        ]}
        rowKey={(r) => r.key}
        emptyMessage="لا مكافآت ولا جزاءات مسجلة."
        tableClassName="table--mobile-cards"
      />
      {canCreate && (
        <>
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
            <label className="field">
              <span>مبلغ الخصم (اختياري)</span>
              <input
                type="number"
                min="0"
                step="0.01"
                value={discDeduction}
                onChange={(e) => setDiscDeduction(e.target.value)}
                placeholder="صفر = بلا خصم مالي"
              />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={busy}>
                تسجيل الجزاء
              </Button>
            </div>
          </form>
        </>
      )}
    </>
  );
}

/**
 * تاب «بنود المرتبات»: جدولان قصيران — استحقاق واستقطاع — المبلغ جنب الاسم
 * وقابل للتعديل للموظف ده وحده، وزر «شيل» يوقف البند عنده هو بس.
 * البنود المحسوبة بالقواعد (ضريبة/تأمينات) تظهر للعلم فقط: لا مبلغ ولا شيل،
 * لأنها تُحسب من علامة «مؤمّن عليه» وقواعد الضريبة.
 */
export function EmployeeComponentsTab({
  components,
  loading,
  canEdit,
  onChanged,
}: {
  components: EmployeeComponent[];
  loading: boolean;
  canEdit: boolean;
  onChanged: () => Promise<void> | void;
}) {
  const [draft, setDraft] = useState<Record<number, string>>({});
  const [busyId, setBusyId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const active = components.filter((c) => c.is_active !== false);
  const earnings = active.filter((c) => c.component_kind === "earning");
  const deductions = active.filter((c) => c.component_kind === "deduction");
  const employerShare = active.filter((c) => c.component_kind === "employer_share");
  const removed = components.filter((c) => c.is_active === false);
  const totalOf = (rows: EmployeeComponent[]) => rows.reduce((sum, row) => sum + Number(row.value ?? 0), 0);

  const run = async (id: number, body: unknown) => {
    setBusyId(id);
    setError(null);
    try {
      await apiPatch(`/hr/employee-components/${id}/`, body);
      await onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حفظ التعديل");
    } finally {
      setBusyId(null);
    }
  };

  const saveValue = async (row: EmployeeComponent) => {
    const raw = draft[row.id];
    if (raw === undefined) return;
    const current = row.value == null ? "" : String(row.value);
    if (raw.trim() === current.trim()) {
      setDraft((d) => {
        const next = { ...d };
        delete next[row.id];
        return next;
      });
      return;
    }
    await run(row.id, { value: raw.trim() === "" ? null : Number(raw) });
    setDraft((d) => {
      const next = { ...d };
      delete next[row.id];
      return next;
    });
  };

  const section = (title: string, rows: EmployeeComponent[], emptyText: string) => (
    <>
      <h3 className="card-subtitle">{title}</h3>
      {rows.length === 0 ? (
        <p className="muted">{emptyText}</p>
      ) : (
        <div className="comp-list">
          {rows.map((row) => (
            <div
              key={row.id}
              style={{
                display: "flex",
                alignItems: "center",
                gap: "0.75rem",
                padding: "0.35rem 0",
                borderBottom: "1px solid var(--line, #eef1f5)",
              }}
            >
              <span style={{ flex: "0 1 auto" }}>
                {row.component_name ?? row.component}
                {row.is_statutory ? <span className="muted small"> — يُحسب بالقواعد</span> : null}
              </span>
              {row.is_statutory ? (
                <span className="muted small" style={{ minWidth: "7rem", textAlign: "left" }}>
                  بالقواعد
                </span>
              ) : (
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  aria-label={`مبلغ ${row.component_name ?? row.component}`}
                  style={{ width: "8.5rem", textAlign: "left", flex: "0 0 auto" }}
                  value={draft[row.id] ?? (row.value == null ? "" : String(Number(row.value)))}
                  placeholder="الافتراضي"
                  disabled={!canEdit || busyId === row.id}
                  onChange={(e) => setDraft((d) => ({ ...d, [row.id]: e.target.value }))}
                  onBlur={() => void saveValue(row)}
                />
              )}
              <span style={{ flex: "1 1 auto" }} />
              {canEdit && !row.is_statutory ? (
                <Button variant="outline-danger" size="sm" type="button" disabled={busyId === row.id}
                  onClick={() => void run(row.id, { is_active: false })}>
                  شيل
                </Button>
              ) : (
                <span style={{ width: "3.5rem" }} />
              )}
            </div>
          ))}
          <div style={{ display: "flex", justifyContent: "space-between", padding: "0.4rem 0", fontWeight: 700 }}>
            <span>الإجمالي</span>
            <span style={{ textAlign: "left" }}>{fmtMoney(totalOf(rows))}</span>
          </div>
        </div>
      )}
    </>
  );

  if (loading) return <Loading />;
  return (
    <div>
      <ErrorBox message={error} />
      <p className="muted small">
        كل بنود المرتبات النشطة بتنزل على الموظف تلقائيًا. المبلغ هنا للموظف ده لوحده — تعديله
        لا يمسّ تعريف البند ولا باقي الموظفين. «شيل» يوقف البند عند الموظف ده وحده، وترجّعه من
        «البنود المشالة» تحت.
      </p>
      {section("استحقاقات", earnings, "لا استحقاقات مسندة.")}
      {section("استقطاعات", deductions, "لا استقطاعات مسندة.")}
      {employerShare.length > 0 ? section("حصة صاحب العمل", employerShare, "") : null}
      {removed.length > 0 ? (
        <details>
          <summary className="card-subtitle">البنود المشالة ({removed.length})</summary>
          <table className="table table-sm">
            <tbody>
              {removed.map((row) => (
                <tr key={row.id}>
                  <td>{row.component_name ?? row.component}</td>
                  <td className="num">{row.value == null ? "—" : fmtMoney(row.value)}</td>
                  <td>
                    {canEdit ? (
                      <Button size="sm" variant="secondary" type="button" disabled={busyId === row.id}
                        onClick={() => void run(row.id, { is_active: true })}>
                        رجّعه
                      </Button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      ) : null}
    </div>
  );
}
