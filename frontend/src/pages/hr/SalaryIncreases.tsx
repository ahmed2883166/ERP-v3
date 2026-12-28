import { useEffect, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { apiDownload, apiGet, apiPost, companyIdOf, fmtMoney, type Department, type Employee } from "../../api";
import { useAuth } from "../../auth";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";
import { usePermissions } from "../../permissions";
import {
  Card,
  CreateLink,
  DataTable,
  ErrorBox,
  Loading,
  PageHeader,
  StatusBadge,
  useLoad,
  type BadgeTone,
} from "../../components/ui";
import { DocumentHistoryPanel } from "../../components/DocumentHistory";
import { Button } from "../../components/Button";
import { ListFilters } from "../../components/ListFilters";
import { RowActions } from "../../components/RowActions";
import { labelOfStatus } from "../../labels";

// قرارات زيادة الراتب الجماعية (فجوة HR 6) — النطاق مربوط بنوع العقد.

interface IncreaseLine {
  id: number; employee_name: string; contract_type?: string; previous_salary: string; new_salary: string;
}
/** موظف استُثني من التطبيق لتعارض في سريان الراتب — الاسم والسبب من الخادم. */
interface SkipRow { id?: number; code: string; name: string; reason: string }
interface Decision {
  id: number; title: string; increase_type: string; value: string; scope: string;
  contract_type?: string;
  effective_year: number; effective_month: number; status: string; lines: IncreaseLine[];
  skips?: SkipRow[];
}
/** نوع عقد معرّف لبلد الشركة — «أخرى» اختيار يدوي للموظفين لا فلتر تلقائي. */
interface ContractType { code: string; name_ar: string; manual?: boolean }
interface PreviewRow {
  employee: number; code: string; name: string; contract_type: string;
  grade?: string; position?: string; branch?: string;
  previous_salary: string; increase: string; new_salary: string;
  /** النوع والقيمة المستخدمة لهذا السطر — الشاشة تعرضهما وتعدّلهما. */
  increase_type?: string;
  value?: string;
  /** أجر التأمين الحالي والمقترح (مقترح فقط في شهر المراجعة). */
  insurance_wage_current?: string;
  insurance_wage_suggested?: string;
}
interface PreviewBlocker { employee: number; code: string; name: string; message: string }
interface Preview {
  contract_type: string; effective_date: string; count: number;
  appliable?: number; blocked?: number; total?: number;
  rows: PreviewRow[];
  totals: { previous: string; increase: string; new: string };
  blockers: PreviewBlocker[];
  /** شهر مراجعة أجر التأمين ونتيجة مطابقته لشهر القرار. */
  insurance_review_month?: number | null;
  insurance_review?: boolean;
}

const STATUS: Record<string, string> = {
  draft: "مسودة", approved: "معتمد", applied: "مُطبَّق", cancelled: "ملغي",
};
// أسماء الشهور بالعربي — قائمة الشهر بدل خانة كتابة حرة.
const MONTHS = [
  "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
  "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر",
];

const SCOPE: Record<string, string> = {
  all: "كل الموظفين",
  department: "قسم",
  branch: "فرع",
  employee: "موظف",
  contract_type: "نوع العقد",
  list: "قائمة",
};

/** نطاق القرار: القيمة تيجي من الخادم بحروف كبيرة أو صغيرة — تترجم دائمًا. */
function scopeLabel(scope: string | null | undefined): string {
  if (!scope) return "—";
  return SCOPE[String(scope).toLowerCase()] ?? String(scope);
}
const CONTRACT_LABELS: Record<string, string> = {
  permanent: "دائم", fixed: "محدد المدة", temporary: "مؤقت", part_time: "دوام جزئي",
};

/** شيبس فلتر الحالة — نفس تسميات الجدول. */
const STATUS_OPTIONS = [
  { value: "draft", label: "مسودة" },
  { value: "approved", label: "معتمد" },
  { value: "applied", label: "مُطبَّق" },
  { value: "cancelled", label: "ملغي" },
];

/** لون شارة حالة القرار: رمادي للمسودة، أخضر للاعتماد، أزرق للتطبيق، أحمر للإلغاء. */
const STATUS_TONE: Record<string, BadgeTone> = {
  draft: "grey",
  approved: "green",
  applied: "blue",
  cancelled: "red",
};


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
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [openLines, setOpenLines] = useState<number | null>(null);
  // صف التفاصيل عند الطلب: صف واحد مفتوح في كل مرة.
  const [expandedId, setExpandedId] = useState<number | null>(null);

  const decisions = useLoad<Decision[]>(() => apiGet(`/hr/salary-increase-decisions/?company=${companyId}`), [companyId, reloadKey]);
  const employees = useLoad<Employee[]>(() => apiGet(`/hr/employees/?company=${companyId}`), [companyId]);
  const departments = useLoad<Department[]>(() => apiGet(`/hr/departments/?company=${companyId}`), [companyId]);
  const grades = useLoad<{ id: number; name_ar: string }[]>(
    () => apiGet(`/hr/job-grades/?company=${companyId}`),
    [companyId],
  );
  const positions = useLoad<{ id: number; name_ar: string; grade?: number | null }[]>(
    () => apiGet(`/hr/job-positions/?company=${companyId}`),
    [companyId],
  );
  // أنواع العقود تأتي من الخادم حسب بلد الشركة: بلد بلا تعريف لا فلتر له.
  const contractTypes = useLoad<{ country: string; contract_types: ContractType[] }>(
    () => apiGet("/hr/salary-increase-decisions/contract-types/"), [],
  );

  const now = new Date();
  const [title, setTitle] = useState("");
  const [increaseType, setIncreaseType] = useState("percent");
  const [value, setValue] = useState("");
  const [scope, setScope] = useState("all");
  const [applyMode, setApplyMode] = useState("merge_basic");
  const [componentName, setComponentName] = useState("");
  const [grade, setGrade] = useState("");
  const [position, setPosition] = useState("");
  // الفرع من هيدر الشاشة (اختيار واحد لا يتكرر في الفورم) — القرار ياخده.
  const [branch] = useDefaultBranch();
  const branches = useLoad<{ id: number; name: string }[]>(
    () => apiGet(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  // فلاتر جدول الاختيار: بتضيّق الموظفين المعروضين، مش نطاق القرار.
  const [branchFilter, setBranchFilter] = useState("");
  const [employeeSearch, setEmployeeSearch] = useState("");
  // تابا جدول الاختيار: المستحقون وغير المستحقين (قرار أحمد ٢٨/١٢).
  const [employeeTab, setEmployeeTab] = useState<"eligible" | "excluded">("eligible");
  const [contractType, setContractType] = useState("");
  const [department, setDepartment] = useState("");
  const [selected, setSelected] = useState<number[]>([]);
  const fiscalYears = useLoad<{ id: number; start_date: string; end_date: string; name: string }[]>(
    () => apiGet(`/core/fiscal-years/?company=${companyId}`),
    [companyId],
  );
  const firstFiscalYear = (fiscalYears.data ?? [])
    .map((fy) => Number((fy.start_date ?? "").slice(0, 4)))
    .filter((y) => Number.isFinite(y) && y > 1900)
    .sort((a, b) => a - b)[0];
  // بلا سنوات مالية مسجَّلة: خمس سنوات للخلف بدل قائمة سنة واحدة.
  const yearFloor = firstFiscalYear ?? now.getFullYear() - 5;
  const yearOptions = Array.from(
    { length: Math.max(1, now.getFullYear() + 2 - yearFloor + 1) },
    (_unused, index) => yearFloor + index,
  );
  const [year, setYear] = useState(String(now.getFullYear()));
  const [month, setMonth] = useState(String(now.getMonth() + 1));
  const [preview, setPreview] = useState<Preview | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  // قيمة كل موظف لوحده (قرار أحمد ٢٨/١٢/٢٠٢٦): مفيش نسبة/مبلغ واحد للكل.
  const [rowValues, setRowValues] = useState<Record<number, { type: string; value: string }>>({});
  // جدولان في المعاينة: اللي هياخدوا، والمستبعدون (تعارض سريان — تلقائي).
  const [previewTab, setPreviewTab] = useState<"rows" | "excluded">("rows");
  const [exporting, setExporting] = useState(false);
  // نتيجة التطبيق: عدد من طُبّق عليه + من استُثني بالاسم والسبب (قرار أحمد).
  const [applyResult, setApplyResult] = useState<{ title: string; applied: number; skips: SkipRow[] } | null>(null);

  const typeOptions = contractTypes.data?.contract_types ?? [];
  const namedTypeCodes = typeOptions.filter((t) => !t.manual).map((t) => t.code);
  const manualType = typeOptions.some((t) => t.code === contractType && t.manual);
  const contractTypeLabel = (code?: string) =>
    (code ? CONTRACT_LABELS[code] ?? typeOptions.find((t) => t.code === code)?.name_ar ?? code : "كل الأنواع");

  /** هل الموظف داخل نوع العقد المختار؟ «أخرى» = من نوعه خارج الأنواع المسماة. */
  const inContractType = (employee: Employee) => {
    if (!contractType) return true;
    if (manualType) return !namedTypeCodes.includes(employee.contract_type ?? "");
    return employee.contract_type === contractType;
  };

  const run = async (fn: () => Promise<unknown>) => {
    setError(null); setBusy(true);
    try { await fn(); setReloadKey((k) => k + 1); }
    catch (err) { setError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء"); }
    finally { setBusy(false); }
  };

  const pickContractType = (code: string) => {
    setContractType(code);
    setPreview(null);
    const manual = typeOptions.some((t) => t.code === code && t.manual);
    // «أخرى» اختيار يدوي: النطاق قائمة موظفين، والاختيار محدود بموظفيها.
    if (manual) setScope("list");
    const keep = (id: number) => {
      const emp = (employees.data ?? []).find((e) => e.id === id);
      if (!emp) return false;
      if (!code) return true;
      if (manual) return !namedTypeCodes.includes(emp.contract_type ?? "");
      return emp.contract_type === code;
    };
    setSelected((list) => list.filter(keep));
  };

  // النطاق «بالاختيار» هو المسار الوحيد بعد حذف قسم «الإدارة»: الموظفون
  // المختارون هم نطاق القرار، والقسم لا يُرسل أبدًا.
  const backendScope = scope;
  const scopeEmployees = scope === "list" ? selected : [];

  const formBody = () => ({
    increase_type: increaseType,
    value: Number(value),
    scope: backendScope,
    apply_mode: applyMode,
    component_name: applyMode === "standalone" ? componentName : "",
    contract_type: contractType,
    department: null,
    grade: grade ? Number(grade) : null,
    position: position ? Number(position) : null,
    branch: branch ? Number(branch) : null,
    employees: scopeEmployees,
    // الاستبعاد تلقائي بالتعارض لا اختيار يدوي (قرار أحمد ٢٤/١٢).
    excluded_employees: [],
    // قيمة كل موظف لوحده: {"<id>": {type, value}} — الفاضي يرجع لقيمة القرار.
    employee_values: Object.fromEntries(
      Object.entries(rowValues)
        .filter(([, entry]) => entry.value !== "")
        .map(([employee, entry]) => [employee, { type: entry.type || increaseType, value: entry.value }]),
    ),
    effective_year: Number(year),
    effective_month: Number(month),
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      await apiPost("/hr/salary-increase-decisions/", {
        title,
        increase_type: increaseType,
        value: Number(value),
        scope: backendScope,
        apply_mode: applyMode,
        component_name: applyMode === "standalone" ? componentName : "",
        contract_type: contractType,
        department: null,
        grade: grade ? Number(grade) : null,
        position: position ? Number(position) : null,
        branch: branch ? Number(branch) : null,
        employees: scopeEmployees,
        excluded_employees: [],
        employee_values: Object.fromEntries(
          Object.entries(rowValues)
            .filter(([, entry]) => entry.value !== "")
            .map(([employee, entry]) => [employee, { type: entry.type || increaseType, value: entry.value }]),
        ),
        effective_year: Number(year),
        effective_month: Number(month),
      });
      setTitle(""); setValue(""); setSelected([]); setPreview(null);
      setComponentName(""); setGrade(""); setPosition("");
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/hr/salary-increases");
    });
  };

  // تغيير نوع العقد/الشهر/النطاق يبدأ بقيم جديدة — قيم قرار سابق ما تنتقلش.
  useEffect(() => {
    setRowValues({});
  }, [contractType, year, month, scope, increaseType]);

  // إجمالي حيّ من الخانات: بيتحدّث مع الكتابة قبل ما الخادم يعيد المعاينة.
  const liveTotals = (preview?.rows ?? []).reduce(
    (acc, row) => {
      const typed = rowValues[row.employee];
      const type = typed?.type || row.increase_type || increaseType;
      const typedValue = typed && typed.value !== "" ? Number(typed.value) : Number(row.value ?? value ?? 0);
      const raw = Number.isFinite(typedValue) ? typedValue : 0;
      const previous = Number(row.previous_salary);
      const next = type === "percent" ? previous * (1 + raw / 100) : previous + raw;
      acc.previous += previous;
      acc.next += next;
      acc.increase += next - previous;
      return acc;
    },
    { previous: 0, next: 0, increase: 0 },
  );

  const runPreview = () => {
    setError(null); setPreviewBusy(true);
    apiPost<Preview>("/hr/salary-increase-decisions/preview/", formBody())
      .then((data) => { setPreview(data); setPreviewTab("rows"); })
      .catch((err) => { setPreview(null); setError(err instanceof Error ? err.message : "تعذّرت المعاينة"); })
      .finally(() => setPreviewBusy(false));
  };

  // المعاينة تتحسب تلقائيًا مع كل تغيير في الفلاتر: الجدول هو الشاشة،
  // لا زر يُنسى ضغطه. التأخير يمنع طلبًا لكل حرف في القيمة.
  useEffect(() => {
    if (!isNew) return;
    if (!contractType || !(Number(value) > 0)) { setPreview(null); return; }
    if (scope === "list" && selected.length === 0) { setPreview(null); return; }
    const timer = setTimeout(() => { runPreview(); }, 450);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    isNew, contractType, value, increaseType, scope, department, branchFilter, grade, position,
    branch, year, month, applyMode, componentName, selected.join(","),
    JSON.stringify(rowValues),
  ]);

  /** تصدير نفس جدول المعاينة Excel — المحاسب يراجع في Excel (قرار أحمد). */
  const exportPreview = async (part: "rows" | "excluded") => {
    setExporting(true); setError(null);
    try {
      const params = new URLSearchParams();
      Object.entries(formBody()).forEach(([key, raw]) => {
        if (raw === null || raw === undefined || raw === "") return;
        if (Array.isArray(raw)) {
          if (raw.length) params.set(key, raw.join(","));
          return;
        }
        params.set(key, String(raw));
      });
      params.set("part", part);
      await apiDownload(
        `/hr/salary-increase-decisions/preview-export/?${params.toString()}`,
        part === "rows" ? "salary-increase-preview.xlsx" : "salary-increase-excluded.xlsx",
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تصدير الملف");
    } finally {
      setExporting(false);
    }
  };

  // اختيار الموظفين بالأسماء — يظهر في نطاق «قائمة موظفين» فقط؛
  // الاستبعاد لم يبق اختيارًا يدويًا: صار تلقائيًا بالتعارض في المعاينة.
  const pickerOptions = (employees.data ?? []).filter(
    (emp) => emp.status === "active" && inContractType(emp),
  );

  // جدول «موظفين بالاختيار»: كل الموظفين المطابقين للفلاتر، والعلامة محددة
  // افتراضيًا — المستخدم بيشيل علامة اللي مش ليه بدل ما يضيف واحد واحد.
  const gradePositionIds = grade
    ? new Set(
        (positions.data ?? [])
          .filter((p) => String(p.grade ?? "") === grade)
          .map((p) => p.id),
      )
    : null;
  const employeeNeedle = employeeSearch.trim();
  // الفرع والإدارة وبحث الاسم فلاتر على القائمتين معًا؛ نوع العقد والدرجة
  // والمسمى معايير استحقاق — واللي يخرج بواحد منها يظهر في تاب «غير
  // المستحقين» بسببه بدل ما يختفي من الشاشة.
  const poolRows = (employees.data ?? []).filter((emp) => {
    if (emp.status !== "active") return false;
    if (branchFilter && String(emp.branch) !== branchFilter) return false;
    if (department && String(emp.department ?? "") !== department) return false;
    if (!employeeNeedle) return true;
    return emp.code.includes(employeeNeedle) || emp.full_name_ar.includes(employeeNeedle);
  });
  const gradeMatches = (emp: Employee) =>
    !gradePositionIds || Boolean(emp.position && gradePositionIds.has(emp.position));
  const positionMatches = (emp: Employee) => !position || String(emp.position ?? "") === position;
  const eligibleRows = poolRows.filter(
    (emp) => inContractType(emp) && gradeMatches(emp) && positionMatches(emp),
  );
  const exclusionReason = (emp: Employee) => {
    if (!inContractType(emp)) {
      return `نوع العقد: ${contractTypeLabel(emp.contract_type)} — القرار ${contractTypeLabel(contractType)}`;
    }
    if (!gradeMatches(emp)) return "الدرجة: غير مطابقة";
    return "المسمى الوظيفي: غير مطابق";
  };
  const excludedRows = poolRows
    .filter((emp) => !eligibleRows.includes(emp))
    .map((emp) => ({ employee: emp, reason: exclusionReason(emp) }));
  const tableRows = employeeTab === "eligible" ? eligibleRows : excludedRows.map((row) => row.employee);

  /** قيمة الزيادة لموظف: نسبة من أساسه أو مبلغ ثابت — نفس حساب الخادم. */
  const increaseOf = (basic: number) => {
    const numeric = Number(value);
    if (!Number.isFinite(numeric) || numeric <= 0) return 0;
    return increaseType === "percent" ? (Number(basic) * numeric) / 100 : numeric;
  };
  const selectedEmployees = poolRows.filter((emp) => selected.includes(emp.id));
  const tableTotalAfterIncrease = selectedEmployees
    .reduce((total, emp) => total + Number(emp.basic_salary) + increaseOf(emp.basic_salary), 0);
  const tableTotalIncrease = selectedEmployees
    .reduce((total, emp) => total + increaseOf(emp.basic_salary), 0);

  // تغيير أي فلتر يعيد التحديد إلى «كل المطابقين» (الافتراضي المطلوب).
  const filterSignature = [contractType, branchFilter, department, grade, position].join("|");
  useEffect(() => {
    if (!isNew || scope !== "list") return;
    setSelected(eligibleRows.map((emp) => emp.id));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filterSignature, scope, isNew, employees.data]);

  // بحث بالعنوان وفلتر الحالة على العميل — القائمة تُجلب للشركة كاملة.
  const rows = (decisions.data ?? []).filter((d) => {
    if (statusFilter && d.status !== statusFilter) return false;
    const needle = search.trim();
    return !needle || d.title.includes(needle);
  });

  return (
    <div>
      <PageHeader
        title={isNew ? "قرار زيادة جديد" : "قرارات زيادة الراتب الجماعية"}
        subtitle={isNew
          ? "نوع العقد يحدد من يدخل القرار. الحساب يجري على الراتب الأساسي الساري لكل موظف، وترجع للقائمة بعد الحفظ."
          : "نسبة أو مبلغ ثابت بنطاق ونوع عقد وشهر سريان — تُطبَّق مرة واحدة وتسري من شهرها فقط، ومن له تغيير راتب بنفس الشهر أو بعده يُستثنى تلقائيًا"}
      />
      <ErrorBox message={error} />
      {isNew && canCreate && (
        <Card title="بيانات القرار">
          <form className="form-grid" onSubmit={submit}>
            <label className="field"><span>العنوان *</span><input value={title} onChange={(e) => setTitle(e.target.value)} required /></label>
            <label className="field"><span>النوع</span>
              <select
                value={increaseType}
                onChange={(e) => { setIncreaseType(e.target.value); setPreview(null); }}
              >
                <option value="percent">نسبة مئوية من الأساسي</option>
                <option value="fixed">مبلغ ثابت</option>
              </select>
              {applyMode === "standalone" && (
                <small className="muted">
                  غير مضمومة: النوع هنا نسبة من الأساس أو مبلغ ثابت، والبند ما يلمسش الأساس.
                </small>
              )}</label>
            <label className="field"><span>القيمة *</span><input type="number" step="0.01" min="0" value={value} onChange={(e) => { setValue(e.target.value); setPreview(null); }} required /></label>
            {typeOptions.length > 0 && (
              <label className="field"><span>نوع العقد *</span>
                <select value={contractType} onChange={(e) => pickContractType(e.target.value)} required>
                  <option value="">— اختر نوع العقد —</option>
                  {typeOptions.map((t) => <option key={t.code} value={t.code}>{t.name_ar}</option>)}
                </select></label>
            )}
            <label className="field"><span>النطاق</span>
              <select
                value={scope}
                onChange={(e) => {
                  const next = e.target.value;
                  setScope(next);
                  setPreview(null);
                }}
                disabled={manualType}
              >
                <option value="all">كل موظفي هذا النوع</option>
                <option value="list">موظفين بالاختيار</option>
              </select></label>
            {manualType && (
              <div className="field" style={{ gridColumn: "1 / -1" }}>
                <span className="small muted">نوع العقد «أخرى» لا يُفلتر تلقائيًا: علّم الموظفين بنفسك من القائمة بالأسفل.</span>
              </div>
            )}
            <label className="field"><span>الإدارة (فلتر)</span>
              <select value={department} onChange={(e) => setDepartment(e.target.value)}>
                <option value="">كل الإدارات</option>
                {(departments.data ?? []).map((d) => <option key={d.id} value={String(d.id)}>{d.name_ar}</option>)}
              </select></label>
            <label className="field"><span>طريقة التطبيق *</span>
              <select
                value={applyMode}
                onChange={(e) => {
                  // تغيير طريقة التطبيق ما يمسحش اختيار الموظفين — الجدول
                  // يعيد حساب أعمدته على الأساس الجديد.
                  setApplyMode(e.target.value);
                  setPreview(null);
                }}
              >
                <option value="merge_basic">تضم على الأساسي</option>
                <option value="standalone">غير مضمومة (بند مستقل)</option>
              </select></label>
            {applyMode === "standalone" && (
              <label className="field"><span>اسم البند المستقل *</span>
                <input value={componentName} onChange={(e) => { setComponentName(e.target.value); setPreview(null); }} required placeholder="مثال: علاوة غلاء معيشة" />
                <small className="muted">
                  البند المستقل <strong>خاضع لضريبة المرتبات</strong> (م ٩ — قانون ٩١/٢٠٠٥) و
                  <strong>معزول عن الأساس وعن أجر التأمين ووعاء نهاية الخدمة</strong>: «غير مضمومة»
                  ما تلمسش الأساس ولا التأمين ولا نهاية الخدمة. اختيار «نسبة من الأساس» يجعل البند
                  يرتفع مع الأساسي تلقائيًا.
                </small>
              </label>
            )}
            <label className="field"><span>الدرجة الوظيفية</span>
              <select value={grade} onChange={(e) => { setGrade(e.target.value); setPreview(null); }}>
                <option value="">كل الدرجات</option>
                {(grades.data ?? []).map((g) => <option key={g.id} value={String(g.id)}>{g.name_ar}</option>)}
              </select></label>
            <label className="field"><span>المسمى الوظيفي</span>
              <select value={position} onChange={(e) => { setPosition(e.target.value); setPreview(null); }}>
                <option value="">كل المسميات</option>
                {(positions.data ?? []).map((p) => <option key={p.id} value={String(p.id)}>{p.name_ar}</option>)}
              </select></label>
            <label className="field"><span>الفرع (فلتر)</span>
              <select value={branchFilter} onChange={(e) => setBranchFilter(e.target.value)}>
                <option value="">كل الفروع</option>
                {(branches.data ?? []).map((b) => <option key={b.id} value={String(b.id)}>{b.name}</option>)}
              </select></label>
            <div style={{ gridColumn: "1 / -1" }}>
              <div className="form-grid">
                <label className="field"><span>شهر السريان *</span>
                  <select value={month} onChange={(e) => { setMonth(e.target.value); setPreview(null); }} required>
                    {MONTHS.map((name, index) => (
                      <option key={name} value={String(index + 1)}>{index + 1} — {name}</option>
                    ))}
                  </select></label>
                <label className="field"><span>سنة السريان *</span>
                  <select value={year} onChange={(e) => { setYear(e.target.value); setPreview(null); }} required>
                    {yearOptions.map((y) => <option key={y} value={String(y)}>{y}</option>)}
                  </select></label>
              </div>
            </div>
            {scope === "list" && (
              <div style={{ gridColumn: "1 / -1" }}>
                <div
                  style={{
                    display: "flex", gap: "0.5rem", alignItems: "center",
                    flexWrap: "wrap", marginBottom: "0.5rem",
                  }}
                >
                  <Button
                    variant={employeeTab === "eligible" ? "primary" : "outline-secondary"}
                    size="sm"
                    type="button"
                    onClick={() => setEmployeeTab("eligible")}
                  >
                    المستحقون ({eligibleRows.length})
                  </Button>
                  <Button
                    variant={employeeTab === "excluded" ? "primary" : "outline-secondary"}
                    size="sm"
                    type="button"
                    onClick={() => setEmployeeTab("excluded")}
                  >
                    غير المستحقين ({excludedRows.length})
                  </Button>
                  <input
                    value={employeeSearch}
                    onChange={(e) => setEmployeeSearch(e.target.value)}
                    placeholder="ابحث بالكود أو الاسم…"
                    aria-label="بحث الموظفين"
                  />
                  <Button
                    variant="outline-secondary"
                    size="sm"
                    type="button"
                    onClick={() => setSelected(tableRows.map((emp) => emp.id))}
                  >
                    تحديد الكل
                  </Button>
                  <Button
                    variant="outline-secondary"
                    size="sm"
                    type="button"
                    onClick={() => setSelected([])}
                  >
                    إلغاء الكل
                  </Button>
                </div>
                <DataTable
                  dense
                  columns={[
                    {
                      key: "pick",
                      header: "☑",
                      className: "nowrap",
                      render: (emp: Employee) => (
                        <input
                          type="checkbox"
                          checked={selected.includes(emp.id)}
                          aria-label={`اختيار ${emp.full_name_ar}`}
                          onChange={(e) =>
                            setSelected((current) =>
                              e.target.checked
                                ? [...current, emp.id]
                                : current.filter((id) => id !== emp.id),
                            )
                          }
                        />
                      ),
                    },
                    { key: "code", header: "الكود", className: "nowrap", render: (emp: Employee) => emp.code },
                    ...(employeeTab === "excluded"
                      ? [
                          {
                            key: "reason",
                            header: "سبب الاستبعاد",
                            render: (emp: Employee) =>
                              excludedRows.find((row) => row.employee.id === emp.id)?.reason ?? "",
                          },
                        ]
                      : []),
                    { key: "name", header: "اسم الموظف", text: true, render: (emp: Employee) => emp.full_name_ar },
                    {
                      key: "basic",
                      header: "الأساسي الحالي",
                      numeric: true,
                      render: (emp: Employee) => fmtMoney(emp.basic_salary),
                    },
                    {
                      key: "increase",
                      header: "قيمة الزيادة",
                      numeric: true,
                      render: (emp: Employee) => (Number(value) > 0 ? fmtMoney(increaseOf(emp.basic_salary)) : "—"),
                    },
                    applyMode === "standalone"
                      ? {
                          key: "standalone_line",
                          header: "الزيادة كبند",
                          render: (emp: Employee) =>
                            Number(value) > 0
                              ? `${fmtMoney(increaseOf(emp.basic_salary))} — بند مستقل`
                              : "—",
                        }
                      : {
                          key: "after",
                          header: "الأساسي بعد",
                          numeric: true,
                          render: (emp: Employee) =>
                            Number(value) > 0
                              ? fmtMoney(Number(emp.basic_salary) + increaseOf(emp.basic_salary))
                              : "—",
                        },
                  ]}
                  rows={tableRows}
                  rowKey={(emp: Employee) => emp.id}
                  searchable={false}
                  emptyMessage="لا موظفين مطابقين للفلاتر."
                  tableClassName="table--excel table--mobile-cards"
                  footer={[
                    `متحدد ${selected.length} من ${poolRows.length}`,
                    "",
                    "",
                    "",
                    applyMode === "standalone"
                      ? `الأساسي زي ما هو · إجمالي بند الزيادة الشهرية: ${fmtMoney(tableTotalIncrease)}`
                      : `الأساسي الجديد بعد الزيادة: ${fmtMoney(tableTotalAfterIncrease)} · إجمالي الزيادة الشهرية: ${fmtMoney(tableTotalIncrease)}`,
                    "",
                  ]}
                />
              </div>
            )}
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={busy}>إنشاء مسودة</button>
              <Link className="btn btn-outline-secondary" to="/hr/salary-increases">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}
      {isNew && previewBusy && !preview && (
        <Card title="معاينة الأثر"><Loading label="جارٍ حساب المعاينة…" /></Card>
      )}
      {isNew && preview && (
        <Card title={`معاينة الأثر — ${contractTypeLabel(preview.contract_type)}`}>
          <div className="small" style={{ marginBottom: "0.5rem" }}>
            عدد الموظفين المتأثرين: <strong>{preview.appliable ?? preview.count}</strong> · إجمالي الزيادة
            الشهرية: <strong>{fmtMoney(preview.totals.increase)}</strong>
            {" · "}إجمالي الأساسي بعد الزيادة: <strong>{fmtMoney(preview.totals.new)}</strong>
          </div>
          <div
            style={{
              display: "flex", gap: "0.5rem", alignItems: "center",
              flexWrap: "wrap", justifyContent: "space-between", marginBottom: "0.6rem",
            }}
          >
            <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
              <Button
                variant={previewTab === "rows" ? "primary" : "outline-secondary"}
                size="sm"
                type="button"
                onClick={() => setPreviewTab("rows")}
              >
                اللي هياخدوا ({preview.rows.length})
              </Button>
              <Button
                variant={previewTab === "excluded" ? "primary" : "outline-secondary"}
                size="sm"
                type="button"
                onClick={() => setPreviewTab("excluded")}
              >
                المستبعدون ({preview.blockers.length})
              </Button>
            </div>
            <Button
              variant="outline-secondary"
              size="sm"
              type="button"
              disabled={exporting}
              onClick={() => { void exportPreview(previewTab === "rows" ? "rows" : "excluded"); }}
            >
              {exporting ? "جارٍ التصدير…" : "تصدير Excel"}
            </Button>
          </div>
          {previewTab === "rows" ? (
            <>
            <DataTable
              dense
              columns={[
                { key: "c1", header: "الاسم", text: true, render: (row) => row.name },
                { key: "c2", header: "الكود", className: "nowrap", render: (row) => row.code },
                { key: "c3", header: "الدرجة", render: (row) => row.grade || "—" },
                { key: "c4", header: "المسمى", render: (row) => row.position || "—" },
                { key: "c5", header: "الفرع", render: (row) => row.branch || "—" },
                {
                  key: "c5t",
                  header: "نوع الزيادة",
                  render: (row: PreviewRow) => (
                    <select
                      value={rowValues[row.employee]?.type ?? row.increase_type ?? increaseType}
                      onChange={(e) =>
                        setRowValues((current) => ({
                          ...current,
                          [row.employee]: {
                            type: e.target.value,
                            value: current[row.employee]?.value ?? row.value ?? "",
                          },
                        }))
                      }
                      aria-label={`نوع زيادة ${row.name}`}
                    >
                      <option value="percent">نسبة %</option>
                      <option value="fixed">مبلغ</option>
                    </select>
                  ),
                },
                {
                  key: "c5v",
                  header: "القيمة",
                  numeric: true,
                  render: (row: PreviewRow) => (
                    <input
                      type="number"
                      min="0"
                      step="0.01"
                      inputMode="decimal"
                      aria-label={`قيمة زيادة ${row.name}`}
                      placeholder={row.value ?? (value === "" ? "" : value)}
                      value={rowValues[row.employee]?.value ?? ""}
                      onChange={(e) =>
                        setRowValues((current) => ({
                          ...current,
                          [row.employee]: {
                            type: current[row.employee]?.type ?? row.increase_type ?? increaseType,
                            value: e.target.value,
                          },
                        }))
                      }
                      style={{ width: "6.5rem", textAlign: "center" }}
                    />
                  ),
                },
                { key: "c6", header: "الأساسي قبل", numeric: true, render: (row) => fmtMoney(row.previous_salary) },
                { key: "c7", header: "الأساسي بعد", numeric: true, render: (row) => fmtMoney(row.new_salary) },
                {
                  key: "c8",
                  header: "الفرق",
                  numeric: true,
                  render: (row) => (
                    <span
                      style={{
                        color: Number(row.increase) < 0 ? "var(--danger)" : "var(--success)",
                        fontWeight: 600,
                      }}
                    >
                      {fmtMoney(row.increase)}
                    </span>
                  ),
                },
              ]}
              rows={preview.rows}
              rowKey={(row) => row.employee}
              searchPlaceholder="ابحث بالاسم أو الكود…"
              emptyMessage="لا موظفين في نطاق هذا القرار."
              footer={[
                `الإجمالي — ${preview.rows.length} موظف`,
                "",
                "",
                "",
                "",
                "",
                "",
                fmtMoney(liveTotals.previous.toFixed(2)),
                fmtMoney(liveTotals.next.toFixed(2)),
                fmtMoney(liveTotals.increase.toFixed(2)),
              ]}
              tableClassName="table--excel table--mobile-cards"
            />
            {preview.insurance_review && (
              <p className="small muted" style={{ marginTop: "0.5rem" }}>
                شهر {preview.insurance_review_month} هو شهر مراجعة أجر التأمين: أجر التأمين ما بيتغيّرش مع العلاوة،
                والتعديل المقترح ظاهر لكل موظف ويُعتمد من شاشة أجر التأمين.
              </p>
            )}
            </>
          ) : (
            <DataTable
              dense
              columns={[
                { key: "c1", header: "الاسم", text: true, render: (row) => row.name },
                { key: "c2", header: "الكود", className: "nowrap", render: (row) => row.code },
                { key: "c3", header: "سبب الاستبعاد", render: (row) => row.message },
              ]}
              rows={preview.blockers}
              rowKey={(row) => row.employee}
              searchPlaceholder="ابحث بالاسم أو الكود…"
              emptyMessage="لا مستبعدين في هذا القرار."
              footer={[`الإجمالي — ${preview.blockers.length} موظف`, "", ""]}
              tableClassName="table--excel table--mobile-cards"
            />
          )}
          <div className="small muted">
            معاينة فقط — لم يُحفظ شيء. الأساسي هو الراتب الساري قبل شهر السريان بيوم،
            والمستبعد من له تغيير راتب بسريان لاحق أو مساوٍ لشهر القرار.
          </div>
        </Card>
      )}
      {!isNew && applyResult && (
        <Card title="نتيجة التطبيق">
          <div className="success-box">
            تم تطبيق قرار «{applyResult.title}» على {applyResult.applied} موظف.
          </div>
          {applyResult.skips.length > 0 && (
            <div className="notice-box" style={{ marginTop: "0.5rem" }}>
              <div style={{ fontWeight: 600, marginBottom: "0.35rem" }}>
                لم يُطبَّق على {applyResult.skips.length}:
              </div>
              <ul style={{ margin: 0, paddingInlineStart: "1.1rem" }}>
                {applyResult.skips.map((skip) => (
                  <li key={skip.code}>{skip.name} ({skip.code}) — {skip.reason}</li>
                ))}
              </ul>
            </div>
          )}
          <div className="form-actions">
            <Button variant="outline-secondary" size="sm" type="button" onClick={() => setApplyResult(null)}>
              إغلاق
            </Button>
          </div>
        </Card>
      )}
      {!isNew && (
        <>
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/hr/salary-increases/new">+ جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث بعنوان القرار…"
          statusOptions={STATUS_OPTIONS}
          status={statusFilter}
          onStatusChange={setStatusFilter}
          count={rows.length}
          onClear={() => {
            setSearch("");
            setStatusFilter("");
          }}
        />
        {decisions.loading ? <Loading /> : decisions.error ? <ErrorBox message={decisions.error} /> : (
          <DataTable
            columns={[
              { key: "c1", header: "العنوان", text: true, render: (d) => d.title },
              {
                key: "c2",
                header: "الزيادة",
                numeric: true,
                render: (d) => (d.increase_type === "percent" ? `${d.value}%` : fmtMoney(d.value)),
              },
              { key: "c3", header: "نوع العقد", render: (d) => contractTypeLabel(d.contract_type) ?? "—" },
              { key: "c4", header: "السريان", className: "nowrap", render: (d) => (d.effective_month && d.effective_year ? `${d.effective_month}/${d.effective_year}` : "—") },
              {
                key: "c5",
                header: "الحالة",
                render: (d) => (
                  <StatusBadge tone={STATUS_TONE[d.status] ?? "grey"} dot>
                    {labelOfStatus(STATUS, d.status)}
                  </StatusBadge>
                ),
              },
              {
                key: "actions",
                header: "إجراءات",
                render: (d) => (
                  <RowActions
                    primary={
                      String(d.status).toLowerCase() === "draft" && canApprove ? (
                        <Button variant="outline-primary" size="sm" type="button" disabled={busy} onClick={() => {
                          if (!window.confirm(`اعتماد قرار زيادة المرتبات «${d.title}»؟`)) return;
                          void run(() => apiPost(`/hr/salary-increase-decisions/${d.id}/approve/`, {}));
                        }}>اعتماد</Button>
                      ) : String(d.status).toLowerCase() === "approved" && canPost ? (
                        <Button
                          variant="primary"
                          size="sm"
                          type="button"
                          disabled={busy}
                          onClick={() => {
                            if (!window.confirm("تطبيق القرار يحدّث رواتب المشمولين من شهر السريان ولا يُعاد، ويستثني من له تغيير راتب بنفس الشهر أو بعده. متابعة؟")) return;
                            void run(async () => {
                              const result = await apiPost<Decision>(`/hr/salary-increase-decisions/${d.id}/apply/`, {});
                              setApplyResult({
                                title: d.title,
                                applied: (result.lines ?? []).length,
                                skips: result.skips ?? [],
                              });
                            });
                          }}
                        >
                          تطبيق
                        </Button>
                      ) : undefined
                    }
                  >
                    {(d.lines ?? []).length > 0 && (
                      <Button
                        variant="outline-secondary"
                        size="sm"
                        type="button"
                        aria-expanded={openLines === d.id}
                        onClick={() => setOpenLines(openLines === d.id ? null : d.id)}
                      >
                        الأسطر ({(d.lines ?? []).length})
                      </Button>
                    )}
                    <Button variant="outline-secondary" size="sm" type="button" onClick={() => setHistoryDoc(historyDoc?.id === d.id ? null : d)}>سجل</Button>
                    <Button variant="outline-secondary" size="sm" type="button" onClick={() => setExpandedId(expandedId === d.id ? null : d.id)}>
                      {expandedId === d.id ? "إخفاء التفاصيل" : "التفاصيل"}
                    </Button>
                  </RowActions>
                ),
              },
            ]}
            rows={rows}
            rowKey={(d) => d.id}
            renderDetailRow={(d) =>
              expandedId === d.id ? (
              <div>
                <div className="muted small">النطاق: <strong>{scopeLabel(d.scope)}</strong></div>
                {openLines === d.id && (d.lines ?? []).length > 0 && (
                  <div
                    className="small"
                    style={{
                      display: "grid",
                      gap: "0.25rem",
                      marginTop: "0.35rem",
                      textAlign: "start",
                      color: "var(--text)",
                      borderInlineStart: "3px solid var(--accent)",
                      paddingInlineStart: "0.6rem",
                    }}
                  >
                    {(d.lines ?? []).map((l) => (
                      <div key={l.id}>
                        {l.employee_name}: {fmtMoney(l.previous_salary)} ← {fmtMoney(l.new_salary)}
                      </div>
                    ))}
                  </div>
                )}
                {(d.skips ?? []).length > 0 && (
                  <div
                    className="small"
                    style={{
                      display: "grid",
                      gap: "0.25rem",
                      marginTop: "0.35rem",
                      textAlign: "start",
                      color: "var(--warning)",
                      borderInlineStart: "3px solid var(--warning)",
                      paddingInlineStart: "0.6rem",
                    }}
                  >
                    <strong>لم يُطبَّق على {(d.skips ?? []).length}:</strong>
                    {(d.skips ?? []).map((skip) => (
                      <div key={skip.code}>
                        {skip.name} ({skip.code}) — {skip.reason}
                      </div>
                    ))}
                  </div>
                )}
              </div>
              ) : null
            }
            emptyMessage={
              rows.length === 0 && (decisions.data ?? []).length > 0
                ? "لا توجد قرارات مطابقة للفلاتر."
                : "لا توجد بيانات بعد."
            }
            tableClassName="table--mobile-cards"
          />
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
