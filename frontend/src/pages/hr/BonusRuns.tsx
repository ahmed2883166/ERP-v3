// ══ النسخة النهائية الكاملة (٢٨/١٢/٢٠٢٦) — تشمل كل تعديلات اليوم ══
// ١) طريقة «عدد أيام»: أيام الكشف × أجر اليوم، بلقطات (days/daily_rate) على السطر.
// ٢) تابات الأهلية (المستحقون/المستبعدون) مع نقل تلقائي وتحديد الكل افتراضيًا.
// ٣) حدود المكافأة: حد أدنى/أقصى (مبلغ أو نسبة من أساسي كل موظف) — فاضية = بلا قيد،
//    والتحقق لما يتملّوا بس.
// ٤) حساب المبلغ في جدول الاختيار (amountOf) مظبوط بنفس منطق الخادم بعد الحدود،
//    فالمعروض = المحفوظ.
import { useEffect, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiOpenHtml,
  apiPatch,
  apiPost,
  companyIdOf,
  fmtMoney,
  type Department,
  type Employee,
  type PayrollComponent,
} from "../../api";
import { useAuth } from "../../auth";
import {
  AddAllButton,
  EligibilityMoveButton,
  EligibilityMoveLog,
  recordMove,
  type EligibilityMove,
} from "../../components/EligibilityMoves";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink,
  DataTable,
} from "../../components/ui";
import { DocumentHistoryPanel } from "../../components/DocumentHistory";
import { DocumentTable } from "../../components/DocumentTable";
import { Button } from "../../components/Button";
import { labelOfStatus } from "../../labels";
import { DateInput } from "../../components/DateInput";
import { ExtraOptions } from "../../components/ExtraOptions";
import { SearchSelect } from "../../components/SearchSelect";
import { hireDateOf, serialMap, sortByHireDate } from "./employeeTable";

// كشوف المكافآت المربوطة بالمرتبات (فجوة HR 8).

interface BonusLineRow {
  id: number; employee_name: string; amount: string; included_cycle: number | null; included_at: string | null;
}
interface BonusRun {
  id: number; title: string; component_name: string; scope: string; calculation: string;
  value: string; status: string; total_amount: string; lines: BonusLineRow[];
  // كشف المرتبات التي سحبت المكافأة وحالتها: القيد يُرحَّل معها لا مع
  // كشف المكافآت، فلينك «قيود اليومية» يظهر بعد ترحيلها فقط.
  payroll_cycle: number | null;
  payroll_cycle_status: string | null;
  payroll_cycle_period: string | null;
  payroll_cycle_label: string | null;
  // الفترة المستهدفة: أي كشف مرتبات تُسحب فيها المكافأة (اختيارية، بطرفيها معًا).
  target_period_start: string | null; target_period_end: string | null;
}

const STATUS: Record<string, string> = {
  draft: "مسودة", approved: "معتمدة — بانتظار كشف مرتبات", included: "أُدرجت في المرتبات", cancelled: "ملغاة",
};
const SCOPE: Record<string, string> = { all: "الكل", department: "إدارة", list: "قائمة" };
// حالات الموظف المعروضة — نفس قيم شاشة الموظفين (Employees.tsx: EMP_STATUS_LABELS).
// التمييز مهم هنا: «في إجازة» ليس «غير نشط»، والشاشة تقبل الإجازة والخادم كذلك.
const EMPLOYEE_STATUS: Record<string, string> = {
  active: "نشط",
  leave: "في إجازة",
  unpaid_leave: "إجازة بدون راتب",
  suspended: "موقوف",
  resigned: "مستقيل",
  retired: "معاش",
};

export default function BonusRunsPage() {
  const [historyDoc, setHistoryDoc] = useState<{ id: number; number?: string | null; display_number?: string | null } | null>(null);
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/hr/bonus-runs/new"));
  const navigate = useNavigate();
  const canCreate = hasPerm("hr:create");
  const canEdit = hasPerm("hr:edit");
  const canApprove = hasPerm("hr:approve");
  // حذف بند يحتاج hr:delete في الخادم، والتعديل hr:edit — الزر يظهر بصلاحيته.
  const canDeleteLine = hasPerm("hr:delete");
  // قيود المكافأة تُفتح في شاشة قيود اليومية، فتحتاج صلاحية عرض الحسابات.
  const canViewJournals = hasPerm("accounting:view");
  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const runs = useLoad<BonusRun[]>(() => apiGet(`/hr/bonus-runs/?company=${companyId}`), [companyId, reloadKey]);
  const components = useLoad<PayrollComponent[]>(() => apiGet(`/hr/payroll-components/?company=${companyId}`), [companyId]);
  const employees = useLoad<Employee[]>(() => apiGet(`/hr/employees/?company=${companyId}`), [companyId]);
  // سطور كشف المكافأة بترجع اسم الموظف بدون معرّفه، فنجيب تاريخ التعيين من
  // قائمة الموظفين ونرتّب بيها السطور (طلب أحمد ٧:٤٧ م).
  const hireByName = new Map<string, string>();
  (employees.data ?? []).forEach((emp) => hireByName.set(emp.full_name_ar, hireDateOf(emp)));
  const sortedBonusLines = (lines: BonusLineRow[]) =>
    sortByHireDate(lines, (line) => hireByName.get(line.employee_name) ?? "");
  const bonusLineSerials = (lines: BonusLineRow[]) => serialMap(lines, (line) => line.id);
  const departments = useLoad<Department[]>(() => apiGet(`/hr/departments/?company=${companyId}`), [companyId]);

  const [title, setTitle] = useState("");
  const [component, setComponent] = useState("");
  const [scope, setScope] = useState("list");
  const [department, setDepartment] = useState("");
  const [selected, setSelected] = useState<number[]>([]);
  // تابا قايمة الموظفين: التقسيم على **حالة الاختيار** لا على الأهلية —
  // «المستحقين» من اخترتهم للكشف، و«غير مستحقين» باقي موظفي الشركة
  // للإضافة منهم. الافتراضي: المستحقين، وإن لم يُختر أحد فالباقي مباشرة.
  // تابا الموظفين: مستحقون (يقبلهم الخادم) وغير مستحقين (بسبب مكتوب).
  const [employeeTab, setEmployeeTab] = useState<"eligible" | "excluded" | null>(null);
  // اسم المنفّذ في سجل الحركات: الاسم الأول ثم اسم المستخدم.
  const userName = [user?.first_name, user?.username].filter(Boolean).join(" ") || "المستخدم";
  // سجل حركات النقل في هذه الجلسة: «مين نقل ومتى» ظاهر تحت التابات.
  const [moves, setMoves] = useState<EligibilityMove[]>([]);
  // نتيجة «إضافة الكل»: كم اتضاف وكم اتجاهل (غير النشط لا يقبله الخادم).
  const [calculation, setCalculation] = useState("fixed");
  // طريقة «عدد أيام»: الأيام على مستوى الكشف (قرار أحمد ٢٨/١٢).
  const [days, setDays] = useState("");
  // حدود المكافأة (اختيارية): فاضية = بلا قيد.
  const [minValue, setMinValue] = useState("");
  const [minType, setMinType] = useState("fixed");
  const [maxValue, setMaxValue] = useState("");
  const [maxType, setMaxType] = useState("fixed");
  const [value, setValue] = useState("");
  // الفترة المستهدفة: بلا طرفيها تبقى المكافأة على السلوك القديم (أول كشف
  // مرتبات تشمل الموظف بعد الاعتماد)، فالحقلان اختياريان.
  const [targetStart, setTargetStart] = useState("");
  const [targetEnd, setTargetEnd] = useState("");
  const [selectedRun, setSelectedRun] = useState<number | null>(null);
  // سطور المكافآت: الكشف تولّدها من النطاق عند الاعتماد، أو تُدخل يدويًا
  // في المسودة (سطر لكل موظف بمبلغ مختلف). الخادم يسمح بالإضافة والتعديل
  // في المسودة فقط، والإجمالي محسوب من السطور فلا يتضارب.
  const [lineAmounts, setLineAmounts] = useState<Record<number, string>>({});
  // مبلغ لكل موظف (قرار أحمد ٢ يناير): بدل قيمة واحدة للكشف كله، كل سطر
  // بمبلغه يُدخل في الجدول ويُرسل مع الكشف في `lines_input`.
  const [perEmployeeAmounts, setPerEmployeeAmounts] = useState(false);
  const [manualAmounts, setManualAmounts] = useState<Record<number, string>>({});
  const [newLineEmployee, setNewLineEmployee] = useState("");
  const [newLineAmount, setNewLineAmount] = useState("");
  // «مكافأة فردية»: سجل مكافأة لموظف واحد (EmployeeBonus) — نفس مكان
  // المكافأة في الشاشة، بدل فورم كان مكررًا داخل كارت الموظف (قرار أحمد ٢٦/١٢).
  // أكثر من موظف في عملية واحدة (طلب أحمد ٦:٣٨ م): المبلغ والتاريخ والسبب
  // مرة واحدة، وكل موظف يتسجل له مستند مستقل في السجل.
  // سطور زي بنود الفاتورة (طلب أحمد ٧:١١ م): كل سطر فيه خانة بحث بالموظف،
  // والمبلغ مشترك فوق، و✕ يحذف السطر.
  const [singleRows, setSingleRows] = useState<string[]>([""]);
  // فلتر جدول الموظفين المضافين: بيفلتر المعروض بس، ومبيمسحش اللي اتضاف.
  const [singleFilter, setSingleFilter] = useState("");
  const [singleAmount, setSingleAmount] = useState("");
  const [singleDate, setSingleDate] = useState("");
  const [singleReason, setSingleReason] = useState("");
  const [singleSaved, setSingleSaved] = useState<string | null>(null);

  const run = async (fn: () => Promise<unknown>) => {
    setError(null); setBusy(true);
    try { await fn(); setReloadKey((k) => k + 1); }
    catch (err) { setError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء"); }
    finally { setBusy(false); }
  };

  // اسم بديل: داخل لوحة التفاصيل يوجد متغير محلي باسم run (الكشف المختارة).
  const performRun = run;

  /** تسجيل مكافأة لموظف واحد — سجل فقط، لا يدخل المرتب ولا يصرف. */
  const submitSingleBonus = (e: FormEvent) => {
    e.preventDefault();
    setSingleSaved(null);
    const picked = Array.from(new Set(singleRows.filter((row) => row !== "")));
    if (picked.length === 0) {
      setError("اختر موظفًا واحدًا على الأقل.");
      return;
    }
    void run(async () => {
      // مستند لكل موظف على حدة — لا مستند واحد مجمّع، عشان التقارير
      // والطباعة لكل واحد تطلع صح (طلب أحمد ٦:٣٨ م).
      let saved = 0;
      const failed: string[] = [];
      for (const value of picked) {
        const id = Number(value);
        try {
          await apiPost("/hr/employee-bonuses/", {
            employee: id,
            bonus_date: singleDate,
            amount: Number(singleAmount),
            reason: singleReason,
          });
          saved += 1;
        } catch {
          const emp = (employees.data ?? []).find((item) => item.id === id);
          failed.push(emp ? emp.full_name_ar : String(id));
        }
      }
      setSingleSaved(
        failed.length === 0
          ? `اتسجلت ${saved} مكافأة — مستند مستقل لكل موظف.`
          : `اتسجل ${saved} وفشل ${failed.length}: ${failed.join(" · ")}`,
      );
      if (failed.length === 0) {
        setSingleRows([""]);
        setSingleFilter("");
        setSingleAmount("");
        setSingleReason("");
      }
      setReloadKey((key) => key + 1);
    });
  };

  // نطاق «قائمة موظفين»: العلامة محددة افتراضيًا لكل مستحق، والمستخدم
  // بيشيل علامة اللي مش ليه فينتقل لتاب «غير مستحقين».
  useEffect(() => {
    if (!isNew || scope !== "list") return;
    const active = (employees.data ?? []).filter(
      (emp) =>
        ["active", "leave", "unpaid_leave"].includes(emp.status ?? "") &&
        !["resigned", "retired"].includes(emp.employment_status ?? ""),
    );
    setSelected(active.map((emp) => emp.id));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isNew, scope, employees.data]);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    // نفس تحقق الخادم: الفترة بطرفيها معًا، والنهاية لا تسبق البداية.
    if ((targetStart && !targetEnd) || (!targetStart && targetEnd)) {
      setError("الفترة المستهدفة تُحدَّد بطرفيها معًا (بداية ونهاية).");
      return;
    }
    if (targetStart && targetEnd && targetEnd < targetStart) {
      setError("نهاية الفترة المستهدفة قبل بدايتها.");
      return;
    }
    // الحدود اختيارية: التحقق لما يتملّوا بس — نفس قاعدة الخادم.
    if (minValue && maxValue && minType === maxType && Number(minValue) > Number(maxValue)) {
      setError("الحد الأقصى أقل من الحد الأدنى — راجع القيمتين.");
      return;
    }
    // مبلغ لكل موظف: كل سطر بمبلغه، ولا يُقبل سطر بلا مبلغ موجب.
    const manualLines: { employee: number; amount: number }[] = [];
    if (perEmployeeAmounts) {
      if (scope !== "list" || selected.length === 0) {
        setError("المبلغ لكل موظف يحتاج قائمة موظفين محددة.");
        return;
      }
      for (const id of selected) {
        const amount = Number(manualAmounts[id] ?? "");
        if (!Number.isFinite(amount) || amount <= 0) {
          const emp = (employees.data ?? []).find((item) => item.id === id);
          setError(`أدخل مبلغًا أكبر من صفر للموظف ${emp?.full_name_ar ?? id}.`);
          return;
        }
        manualLines.push({ employee: id, amount });
      }
    }
    setError(null);
    void run(async () => {
      await apiPost("/hr/bonus-runs/", {
        title, component: Number(component), scope,
        department: scope === "department" ? Number(department) : null,
        employees: scope === "list" ? selected : [],
        // الحقول الثلاثة تُرسل دائمًا (ولو بقيم افتراضية): عقد شاشة الإنشاء
        // يفحص أن كل حقل يقبله الخادم ترسله الشاشة أو له سبب مكتوب.
        calculation: perEmployeeAmounts ? "fixed" : calculation,
        value: perEmployeeAmounts ? 0 : Number(value),
        lines_input: perEmployeeAmounts ? manualLines : [],
        days: calculation === "days" ? Number(days || 0) : 0,
        min_value: minValue ? Number(minValue) : null,
        min_type: minType,
        max_value: maxValue ? Number(maxValue) : null,
        max_type: maxType,
        target_period_start: targetStart || null,
        target_period_end: targetEnd || null,
      });
      setTitle(""); setValue(""); setDays(""); setSelected([]); setTargetStart(""); setTargetEnd("");
      setManualAmounts({}); setPerEmployeeAmounts(false);
      setMinValue(""); setMaxValue("");
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/hr/bonus-runs");
    });
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "كشف مكافآت جديدة" : "كشوف المكافآت"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "المعتمدة تُسحب في أول احتساب مرتبات يشمل الموظف — مرة واحدة فقط"}
      />
      <ErrorBox message={error} />
      {isNew && canCreate && (
        <Card title="بيانات الكشف">
          <form className="form-grid" onSubmit={submit}>
            <label className="field"><span>العنوان *</span><input value={title} onChange={(e) => setTitle(e.target.value)} required /></label>
            <label className="field"><span>عنصر المرتب (استحقاق) *</span>
              <select value={component} onChange={(e) => setComponent(e.target.value)} required>
                <option value="">— اختر العنصر —</option>
                {(components.data ?? []).filter((c) => c.kind === "earning").map((c) => (
                  <option key={c.id} value={String(c.id)}>{c.name_ar} ({c.code})</option>
                ))}
              </select></label>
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
            <label className="field"><span>طريقة الاحتساب</span>
              <select value={calculation} onChange={(e) => setCalculation(e.target.value)}>
                <option value="fixed">مبلغ ثابت لكل موظف</option>
                <option value="percent_basic">نسبة من الراتب الأساسي</option>
                <option value="days">عدد أيام × أجر اليوم</option>
              </select></label>
            {calculation === "days" && (
              <label className="field"><span>عدد الأيام *</span>
                <input type="number" min="1" step="1" value={days}
                  onChange={(e) => setDays(e.target.value)} required />
                <small className="muted">
                  أجر اليوم = الأساسي الساري في شهر الاستحقاق ÷ مقسم مجموعة القواعد (٣٠ افتراضيًا).
                </small>
              </label>
            )}
            <label className="field"><span>مبلغ لكل موظف</span>
              <input type="checkbox" checked={perEmployeeAmounts}
                aria-label="مبلغ لكل موظف"
                onChange={(e) => setPerEmployeeAmounts(e.target.checked)} />
              <small className="muted">كل سطر بمبلغه في جدول الموظفين بدل قيمة واحدة للكشف.</small>
            </label>
            {!perEmployeeAmounts && (
              <label className="field"><span>القيمة *</span><input type="number" step="0.01" min="0" value={value} onChange={(e) => setValue(e.target.value)} required /></label>
            )}
            {/* حدود المكافأة والفترة المستهدفة ثانوية: الفورم كان ٩ حقول في
                صف واحد. الأساسي (العنوان · العنصر · النطاق · طريقة الاحتساب
                · القيمة) ظاهر دايمًا، والباقي ورا «خيارات إضافية» (٢ يناير). */}
            <ExtraOptions label="خيارات إضافية (حدود المكافأة والفترة المستهدفة)">
            <label className="field"><span>الحد الأدنى (اختياري)</span>
              <div style={{ display: "flex", gap: "0.4rem" }}>
                <input type="number" step="0.01" min="0" value={minValue} onChange={(e) => setMinValue(e.target.value)} />
                <select value={minType} onChange={(e) => setMinType(e.target.value)}>
                  <option value="fixed">مبلغ</option>
                  <option value="percent">نسبة من الأساسي</option>
                </select>
              </div>
            </label>
            <label className="field"><span>الحد الأقصى (اختياري)</span>
              <div style={{ display: "flex", gap: "0.4rem" }}>
                <input type="number" step="0.01" min="0" value={maxValue} onChange={(e) => setMaxValue(e.target.value)} />
                <select value={maxType} onChange={(e) => setMaxType(e.target.value)}>
                  <option value="fixed">مبلغ</option>
                  <option value="percent">نسبة من الأساسي</option>
                </select>
              </div>
            </label>
            <label className="field"><span>بداية الفترة المستهدفة</span>
              <DateInput value={targetStart} onChange={setTargetStart} /></label>
            <label className="field"><span>نهاية الفترة المستهدفة</span>
              <DateInput value={targetEnd} onChange={setTargetEnd} /></label>
            </ExtraOptions>
            {scope === "list" && (() => {
              const all = employees.data ?? [];
              // «مستحق» = من يقبله الخادم في الكشف (نشط/إجازة/إجازة بدون راتب)،
              // و«غير مستحق» = الباقي بسبب مكتوب (استقالة · تقاعد · موقوف).
              // الاختيار بعلامة في التابين، والإجمالي على المتحدد فعلًا.
              const serverAccepts = (emp: Employee) =>
                ["active", "leave", "unpaid_leave"].includes(emp.status ?? "") &&
                !["resigned", "retired"].includes(emp.employment_status ?? "");
              const eligibilityReason = (emp: Employee) => {
                const statusLabel = labelOfStatus(EMPLOYEE_STATUS, emp.status);
                if (["resigned", "retired"].includes(emp.employment_status ?? "")) {
                  return `الحالة الوظيفية: ${emp.employment_status === "retired" ? "تقاعد" : "استقالة"}`;
                }
                if (!["active", "leave", "unpaid_leave"].includes(emp.status ?? "")) {
                  return `الحالة: ${statusLabel}`;
                }
                return "";
              };
              const eligible = all.filter((emp) => serverAccepts(emp));
              const ruleExcluded = all
                .filter((emp) => !serverAccepts(emp))
                .map((emp) => ({ employee: emp, reason: eligibilityReason(emp) || "—" }));
              // شيل العلامة = استبعاد يدوي: الصف ينتقل فورًا لتاب «غير المستحقين»
              // بسببه، ويرجع لتاب «مستحقون» أول ما تترجع العلامة (قرار أحمد ٢٨/١٢).
              const manualExcluded = eligible
                .filter((emp) => !selected.includes(emp.id))
                .map((emp) => ({ employee: emp, reason: "مستبعد يدويًا" }));
              const excluded = [...manualExcluded, ...ruleExcluded];
              const activeTab = employeeTab ?? "eligible";
              const rows =
                activeTab === "eligible"
                  ? eligible.filter((emp) => selected.includes(emp.id))
                  : excluded.map((row) => row.employee);
              const componentName = components.data?.find((c) => String(c.id) === component)?.name_ar ?? "";
              // نفس حساب الخادم + نفس تظبيط الحدود، فالمبلغ المعروض = المحفوظ.
              const amountOf = (emp: Employee) => {
                const basic = Number(emp.basic_salary || 0);
                let amount =
                  calculation === "percent_basic"
                    ? (Number(value || 0) * basic) / 100
                    : calculation === "days"
                      ? (basic / 30) * Number(days || 0)
                      : Number(value || 0);
                const low = minValue
                  ? minType === "percent"
                    ? (basic * Number(minValue)) / 100
                    : Number(minValue)
                  : null;
                const high = maxValue
                  ? maxType === "percent"
                    ? (basic * Number(maxValue)) / 100
                    : Number(maxValue)
                  : null;
                if (low !== null && amount < low) amount = low;
                if (high !== null && amount > high) amount = high;
                return amount;
              };
              const selectedEmployees = all.filter((emp) => selected.includes(emp.id));
              const amountFor = (emp: Employee) =>
                perEmployeeAmounts ? Number(manualAmounts[emp.id] || 0) : amountOf(emp);
              const totalSelected = selectedEmployees.reduce((total, emp) => total + amountFor(emp), 0);
              const toggle = (id: number) =>
                setSelected((ids) => (ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]));
              return (
                <div className="field" style={{ gridColumn: "1 / -1" }}>
                  <div className="chip-tabs" role="tablist" aria-label="قائمة الموظفين" style={{ marginBottom: "0.5rem" }}>
                    <button type="button" role="tab" className="chip-tab"
                      aria-selected={activeTab === "eligible"} onClick={() => setEmployeeTab("eligible")}>
                      مستحقون {eligible.length}
                    </button>
                    <button type="button" role="tab" className="chip-tab"
                      aria-selected={activeTab === "excluded"} onClick={() => setEmployeeTab("excluded")}>
                      غير مستحقون {excluded.length}
                    </button>
                  </div>
                  <EligibilityMoveLog moves={moves} />
                  <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap", marginBottom: "0.4rem" }}>
                    <Button
                      variant="outline-secondary"
                      size="sm"
                      type="button"
                      onClick={() => setSelected(rows.map((emp) => emp.id))}
                    >
                      تحديد الكل
                    </Button>
                    <Button variant="outline-secondary" size="sm" type="button" onClick={() => setSelected([])}>
                      إلغاء الكل
                    </Button>
                    {activeTab === "excluded" && (
                      <AddAllButton
                        count={rows.length}
                        onClick={() => {
                          setSelected((ids) => {
                            const next = [...ids];
                            rows.forEach((emp) => {
                              if (!next.includes(emp.id)) {
                                next.push(emp.id);
                                setMoves((log) => [
                                  ...log,
                                  recordMove(emp.id, emp.full_name_ar, "add", userName),
                                ]);
                              }
                            });
                            return next;
                          });
                        }}
                      />
                    )}
                  </div>
                  <DataTable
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
                            onChange={() => toggle(emp.id)}
                          />
                        ),
                      },
                      {
                        // أزرار صريحة بالاسم بدل الاعتماد على العلامة وحدها
                        // (قرار أحمد ٢ يناير): كل صف له زرار يقول هو بيعمل إيه.
                        key: "move",
                        header: "النقل",
                        className: "nowrap",
                        render: (emp: Employee) => (
                          <EligibilityMoveButton
                            direction={activeTab === "eligible" ? "remove" : "add"}
                            employeeName={emp.full_name_ar}
                            onClick={() => {
                              const adding = activeTab !== "eligible";
                              setSelected((ids) =>
                                adding
                                  ? ids.includes(emp.id)
                                    ? ids
                                    : [...ids, emp.id]
                                  : ids.filter((x) => x !== emp.id),
                              );
                              setMoves((log) => [
                                ...log,
                                recordMove(emp.id, emp.full_name_ar, adding ? "add" : "remove", userName),
                              ]);
                            }}
                          />
                        ),
                      },
                      {
                        key: "name",
                        header: "اسم الموظف",
                        text: true,
                        render: (emp: Employee) => emp.full_name_ar,
                      },
                      ...(activeTab === "excluded"
                        ? [
                            {
                              key: "reason",
                              header: "سبب الاستبعاد",
                              render: (emp: Employee) =>
                                excluded.find((row) => row.employee.id === emp.id)?.reason ||
                                eligibilityReason(emp) ||
                                "—",
                            },
                          ]
                        : [
                            {
                              key: "amount",
                              header: "المبلغ",
                              numeric: true,
                              render: (emp: Employee) =>
                                perEmployeeAmounts ? (
                                  <input
                                    type="number"
                                    min="0"
                                    step="0.01"
                                    style={{ width: "7rem" }}
                                    aria-label={`مبلغ ${emp.full_name_ar}`}
                                    value={manualAmounts[emp.id] ?? ""}
                                    placeholder={fmtMoney(amountOf(emp))}
                                    onChange={(e) =>
                                      setManualAmounts((rows) => ({ ...rows, [emp.id]: e.target.value }))
                                    }
                                  />
                                ) : (
                                  fmtMoney(amountOf(emp))
                                ),
                            },
                          ]),
                    ]}
                    rows={rows}
                    rowKey={(emp) => emp.id}
                    searchable={false}
                    wrapClassName="table-wrap--scroll"
                    emptyMessage={
                      activeTab === "eligible"
                        ? "لا موظفين مستحقين."
                        : `لا موظفين غير مستحقين${componentName ? ` — ${componentName}` : ""}.`
                    }
                    footer={[
                      `متحدد ${selected.length} من ${all.length}`,
                      "",
                      activeTab === "excluded" ? "" : `إجمالي المكافآت: ${fmtMoney(totalSelected)}`,
                    ]}
                  />
                </div>
              );
            })()}
            <div className="form-actions"><button className="btn btn-primary" type="submit" disabled={busy}>إنشاء مسودة</button><Link className="btn btn-outline-secondary" to="/hr/bonus-runs">رجوع للقائمة</Link></div>
          </form>
        </Card>
      )}
      {!isNew && canCreate && (
        <Card title="مكافأة فردية">
          <form className="form-grid" onSubmit={submitSingleBonus}>
            {(() => {
              // سطور الموظفين بنفس نظام بنود الفاتورة: عمود الموظف فيه خانة
              // بحث، وعمود المبلغ، وعمود حذف ✕. الجدول بارتفاع ثابت وسكرول
              // داخلي عشان ١٠٠ اسم ما يطولوش الشاشة.
              const q = singleFilter.trim().toLocaleLowerCase("ar");
              const labelled = singleRows.map((value, index) => {
                const emp = (employees.data ?? []).find((item) => String(item.id) === value);
                return {
                  value,
                  index,
                  code: emp?.code ?? "",
                  name: emp?.full_name_ar ?? "",
                };
              });
              const visible = q
                ? labelled.filter((row) =>
                    `${row.code} ${row.name}`.toLocaleLowerCase("ar").includes(q),
                  )
                : labelled;
              const filled = singleRows.filter((row) => row !== "").length;
              const updateRow = (index: number, value: string) =>
                setSingleRows((rows) => {
                  if (rows.includes(value) && value !== "") return rows;
                  const next = [...rows];
                  next[index] = value;
                  return next;
                });
              return (
                <div className="field" style={{ gridColumn: "1 / -1" }}>
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: "0.5rem",
                      flexWrap: "wrap",
                      marginBottom: "0.4rem",
                    }}
                  >
                    <strong style={{ fontSize: "0.9rem" }}>الموظفون المضافون: {filled}</strong>
                    {q ? (
                      <span className="muted small">
                        — ظاهر {visible.filter((row) => row.value !== "").length} من {filled}
                      </span>
                    ) : null}
                    <input
                      value={singleFilter}
                      onChange={(e) => setSingleFilter(e.target.value)}
                      placeholder="فلتر الأسماء المضافة"
                      aria-label="فلتر الأسماء المضافة"
                      style={{ flex: "1 1 12rem", minWidth: 0 }}
                    />
                    <Button
                      variant="outline-secondary"
                      size="sm"
                      type="button"
                      onClick={() => setSingleRows((rows) => [...rows, ""])}
                    >
                      + إضافة موظف
                    </Button>
                    <Button
                      variant="outline-secondary"
                      size="sm"
                      type="button"
                      onClick={() => {
                        setSingleRows([""]);
                        setSingleFilter("");
                      }}
                    >
                      تفريغ الكل
                    </Button>
                  </div>
                  {/* ارتفاع يشيل ٥ صفوف كاملة والرأس، وأي زيادة بتسكرول. */}
                  <div style={{ maxHeight: "18.6rem", overflowY: "auto" }}>
                    <DocumentTable
                      label="الموظفون في المكافأة"
                      className="bonus-employees-table"
                      columns={[
                        { key: "serial", label: "#" },
                        { key: "employee", label: "الموظف" },
                        { key: "amount", label: "المبلغ" },
                        { key: "action", label: "حذف" },
                      ]}
                    >
                      {visible.length === 0 ? (
                        <tr>
                          <td colSpan={4} className="muted">
                            لا أسماء مطابقة للفلتر.
                          </td>
                        </tr>
                      ) : (
                        visible.map((row, position) => (
                          <tr key={row.index}>
                            <td className="num muted">{position + 1}</td>
                            <td>
                              <SearchSelect
                                bare
                                hideClear
                                ariaLabel={`الموظف في السطر ${row.index + 1}`}
                                value={row.value}
                                onChange={(next) => updateRow(row.index, next)}
                                placeholder="اكتب اسم الموظف أو كوده"
                                emptyLabel="— اختر الموظف —"
                                options={(employees.data ?? [])
                                  .filter((emp) => emp.status === "active")
                                  .map((emp) => ({
                                    value: String(emp.id),
                                    label: emp.full_name_ar,
                                    // الكود مخفي في الخانة (طلب أحمد ٧:٢١ م)
                                    // لكنه لسه بيتلقط في البحث عبر extra.
                                    extra: emp.code,
                                  }))}
                              />
                            </td>
                            <td className="num">{fmtMoney(singleAmount || 0)}</td>
                            <td>
                              <Button
                                variant="outline-secondary"
                                size="sm"
                                type="button"
                                aria-label={`حذف السطر ${row.index + 1}`}
                                disabled={singleRows.length === 1 && row.value === ""}
                                onClick={() =>
                                  setSingleRows((rows) => {
                                    const next = rows.filter((_, i) => i !== row.index);
                                    return next.length === 0 ? [""] : next;
                                  })
                                }
                              >
                                ✕
                              </Button>
                            </td>
                          </tr>
                        ))
                      )}
                    </DocumentTable>
                  </div>
                </div>
              );
            })()}
            <label className="field">
              <span>المبلغ *</span>
              <input type="number" step="0.01" min="0" value={singleAmount}
                onChange={(e) => setSingleAmount(e.target.value)} required />
            </label>
            <label className="field">
              <span>التاريخ *</span>
              <DateInput value={singleDate} onChange={setSingleDate} required />
            </label>
            <label className="field">
              <span>السبب</span>
              <input value={singleReason} onChange={(e) => setSingleReason(e.target.value)} />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={busy}>تسجيل المكافأة</Button>
            </div>
          </form>
          {singleSaved ? <p className="muted">{singleSaved}</p> : null}
        </Card>
      )}
      {!isNew && (
        <>
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/hr/bonus-runs/new">+ جديد</CreateLink>
        </div>
        {runs.loading ? <Loading /> : runs.error ? <ErrorBox message={runs.error} /> : (
          <DataTable
            columns={[
              {
                key: "c1",
                header: "الكشف",
                text: true,
                // النطاق كان عمودًا كاملًا وكان بيوسّع الجدول بره الشاشة؛ بقى
                // سطرًا ثانويًا تحت اسم الكشف — نفس المعلومة بلا عمود زيادة.
                render: (r) => (
                  <>
                    <div>{r.title}</div>
                    <div className="muted small">{SCOPE[r.scope] ?? r.scope}</div>
                  </>
                ),
              },
              { key: "c2", header: "العنصر", render: (r) => r.component_name },
              {
                key: "c4",
                header: "الإجمالي",
                numeric: true,
                render: (r) => fmtMoney(r.total_amount),
              },
              {
                key: "c5",
                header: "الحالة",
                render: (r) => labelOfStatus(STATUS, r.status),
              },
              {
                key: "actions",
                header: "إجراءات",
                render: (r) => (
                  <>{r.status === "draft" && canApprove && (
                    <Button variant="primary" size="sm" type="button" disabled={busy} onClick={() => {
                        if (!window.confirm(
                          `اعتماد كشف المكافآت «${r.title}» بإجمالي ${fmtMoney(r.total_amount)}؟ المعتمدة تُسحب في أول احتساب مرتبات يشمل الموظف مرة واحدة، ولا تُعدَّل بعد الاعتماد.`,
                        )) return;
                        void run(() => apiPost(`/hr/bonus-runs/${r.id}/approve/`, {}));
                      }}>اعتماد</Button>
                  )}{" "}{r.status === "approved" && canEdit && r.lines.some((l) => l.included_cycle && !l.included_at) && (
                    <Button variant="primary" size="sm" type="button" disabled={busy} onClick={() => { if (window.confirm("فك قفل السطور المسحوبة في كشف مرتبات لم تُعتمد بعد؟")) void run(() => apiPost(`/hr/bonus-runs/${r.id}/release/`, {})); }}>
                      فك القفل
                    </Button>
                  )}{r.lines.length > 0 && (
                    <>
                      {/* ورقة يوقّعها الموظف: الكود · الاسم · المستحق · التوقيع —
                          وزيادة الأساسي في كشف «نسبة من الأساسي». */}
                      <Button variant="outline-secondary" size="sm" type="button" onClick={() => {
                          void apiOpenHtml(`/hr/bonus-runs/${r.id}/print/`).catch((err) =>
                            setError(err instanceof Error ? err.message : "تعذّر فتح ورقة الطباعة"),
                          );
                        }}>طباعة</Button>{" "}
                      <Button variant="primary" size="sm" type="button" onClick={() => setSelectedRun(selectedRun === r.id ? null : r.id)}>
                        {selectedRun === r.id ? "إخفاء" : "التفاصيل"}
                      </Button>{" "}
                      <Button variant="outline-secondary" size="sm" type="button" onClick={() => setHistoryDoc(historyDoc?.id === r.id ? null : r)}>
                        سجل
                      </Button>
                    </>
                  )}</>
                ),
              },
            ]}
            rows={runs.data ?? []}
            rowKey={(r) => r.id}
            emptyMessage="لا توجد بيانات بعد."
  tableClassName="table--mobile-cards"
/>
        )}
        {(() => {
          const run = (runs.data ?? []).find((x) => x.id === selectedRun);
          if (!run) return null;
          return (
            <div style={{ marginTop: "0.9rem" }}>
              <h3 style={{ fontSize: "0.95rem", marginBottom: "0.5rem" }}>
                بنود كشف «{run.title}» — {run.lines.length} موظف بإجمالي {fmtMoney(run.total_amount)}
              </h3>
              {/* قيود المكافأة: كشف المكافآت لا تُقيَّد بنفسها — تُسحب في كشف
                  مرتبات والقيد يُرحَّل معها. فاللينك يظهر بعد ترحيل تلك الكشف
                  فقط (نفس نمط المرتبات)، وقبلها تنبيه بالكشف التي تحملها. */}
              {(run.payroll_cycle_status === "posted" || run.payroll_cycle_status === "paid") && canViewJournals && (
                <div style={{ marginBottom: "0.6rem" }}>
                  <Link
                    className="btn btn-sm btn-outline-secondary"
                    to={`/accounting/journals?source_type=payroll&source_id=${run.payroll_cycle}`}
                  >
                    قيود اليومية — قيود كشف المرتبات الذي ضمّ المكافأة
                  </Link>
                </div>
              )}
              {run.status === "included" && run.payroll_cycle && !(run.payroll_cycle_status === "posted" || run.payroll_cycle_status === "paid") && (
                <p style={{ color: "#667085", fontSize: "0.85rem", marginBottom: "0.6rem" }}>
                  المكافأة محمّلة على كشف المرتبات «{run.payroll_cycle_label}» ({run.payroll_cycle_period}) — القيود تظهر بعد ترحيل الكشف.
                </p>
              )}
              <DataTable
                columns={[
                  { key: "c0", header: "#", className: "nowrap", render: (l) => bonusLineSerials(sortedBonusLines(run.lines)).get(l.id) ?? "" },
                  { key: "c1", header: "الموظف", text: true, render: (l) => l.employee_name },
                  {
                    key: "c2",
                    header: "المبلغ",
                    numeric: true,
                    render: (l) => {
                      const editable = run.status === "draft" && canEdit;
                      const value = lineAmounts[l.id] ?? String(l.amount);
                      return editable ? (
                        <input
                          type="number"
                          step="0.01"
                          min="0"
                          value={value}
                          style={{ maxWidth: 120 }}
                          onChange={(e) => setLineAmounts({ ...lineAmounts, [l.id]: e.target.value })}
                        />
                      ) : (
                        fmtMoney(l.amount)
                      );
                    },
                  },
                  {
                    key: "c3",
                    header: "الحالة",
                    render: (l) =>
                      l.included_at
                        ? "أُدرجت في كشف مرتبات"
                        : l.included_cycle
                          ? "مسحوبة بانتظار اعتماد الكشف"
                          : "لم تُسحب بعد",
                  },
                  ...(run.status === "draft" && (canEdit || canDeleteLine)
                    ? [{
                        key: "actions",
                        header: "تعديل",
                        render: (l: BonusLineRow) => {
                          const editable = run.status === "draft" && canEdit;
                          const value = lineAmounts[l.id] ?? String(l.amount);
                          return (
                            <>
                              {editable && (
                                <Button variant="outline-secondary" size="sm" type="button" disabled={busy || Number(value) === Number(l.amount)} onClick={() =>
                                    void performRun(async () => {
                                      await apiPatch(`/hr/bonus-lines/${l.id}/`, { amount: Number(value) });
                                      setLineAmounts((prev) => {
                                        const next = { ...prev };
                                        delete next[l.id];
                                        return next;
                                      });
                                    })
                                  }
                                >
                                  حفظ
                                </Button>
                              )}{" "}
                              {canDeleteLine && (
                                <Button variant="outline-danger" size="sm" type="button" disabled={busy} onClick={() => {
                                    if (!window.confirm(`حذف بند ${l.employee_name} من كشف «${run.title}»؟`)) return;
                                    void performRun(() => apiDelete(`/hr/bonus-lines/${l.id}/`));
                                  }}
                                >
                                  حذف
                                </Button>
                              )}
                            </>
                          );
                        },
                      }]
                    : []),
                ]}
                rows={sortedBonusLines(run.lines)}
                rowKey={(l) => l.id}
                tableClassName="table--mobile-cards"
              />
              {run.status === "draft" && canCreate && (
                <div className="form-grid" style={{ marginTop: "0.75rem" }}>
                  <label className="field">
                    <span>إضافة بند: الموظف</span>
                    <select value={newLineEmployee} onChange={(e) => setNewLineEmployee(e.target.value)}>
                      <option value="">— اختر الموظف —</option>
                      {(employees.data ?? [])
                        .filter((emp) => emp.status === "active")
                        .filter((emp) => !run.lines.some((l) => l.employee_name === emp.full_name_ar))
                        .map((emp) => (
                          <option key={emp.id} value={String(emp.id)}>{emp.full_name_ar} ({emp.code})</option>
                        ))}
                    </select>
                  </label>
                  <label className="field">
                    <span>المبلغ</span>
                    <input type="number" step="0.01" min="0" value={newLineAmount} onChange={(e) => setNewLineAmount(e.target.value)} />
                  </label>
                  <div className="form-actions">
                    <Button variant="outline-secondary" type="button" disabled={busy || !newLineEmployee || !(Number(newLineAmount)> 0)}
                      onClick={() =>
                        void performRun(async () => {
                          await apiPost("/hr/bonus-lines/", {
                            run: run.id,
                            employee: Number(newLineEmployee),
                            amount: Number(newLineAmount),
                          });
                          setNewLineEmployee("");
                          setNewLineAmount("");
                        })
                      }
                    >
                      إضافة البند
                    </Button>
                  </div>
                </div>
              )}
            </div>
          );
        })()}
      </Card>
        </>
      )}
      {historyDoc && (
        <Card title={`سجل كشف المكافآت رقم ${historyDoc.number ?? historyDoc.id}`}>
          <DocumentHistoryPanel endpoint={`/hr/bonus-runs/${historyDoc.id}/history/`} />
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