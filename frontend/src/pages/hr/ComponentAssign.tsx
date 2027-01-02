// تطبيق بند على موظفين في شهر: تختار البند والشهر والنطاق، تشوف الأثر قبل
// التطبيق (اللي هياخدوا / المستبعدون بسببه)، تطبّق أو تطبع أو تصدّر Excel.
// الاستبعاد تلقائي (إسناد سارٍ · منتهي الخدمة · عقد منتهٍ · لم يُعيَّن بعد)،
// ولا تُحسب المبالغ هنا: الخادم يحسبها بنفس دالة الاحتساب.
import { useEffect, useMemo, useState } from "react";
import { ApiConfirmationError, apiDelete, apiDownload, apiGet, apiPost, companyIdOf, fmtMoney, type Department, type Employee, type PayrollComponent } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";
import { Button } from "../../components/Button";
import { DateInput } from "../../components/DateInput";
import { EmployeeChecklist } from "../../components/EmployeeChecklist";
import { ExtraOptions } from "../../components/ExtraOptions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { methodLabel } from "./payrollComponentOptions";

// «كل الفروع» في فلتر العرض. ثابت مسمّى بدل سلسلة فاضية في مكان الاستدعاء:
// فرع النموذج نفسه يبدأ من ترويسة الشاشة عبر useDefaultBranch، والفحص الساكن
// في defaultBranch.test.tsx بيمنع أي تصفير حرفي لفرع الشاشة حتى لا ترجع شاشة
// إنشاء تفرّغ فرعها — والتفريق بين «فلتر = كل الفروع» و«نموذج بلا فرع» مقصود.
const ALL_BRANCHES = "";

/** تغيير الضريبة على الوعاء التراكمي بين العرض والصرف. */
interface TaxRefresh {
  from_tax: string;
  to_tax: string;
  from_net: string;
  to_net: string;
}

/** كود الخادم: ضريبة الكشف اتغيّرت بعد ما المستخدم شافها (409). */
const SHEET_TAX_CHANGED = "sheet_tax_changed";

type Scope = "all" | "department" | "list";
type Mode = "once" | "recurring";

const SCOPES: { key: Scope; label: string }[] = [
  { key: "all", label: "كل موظفي الشركة" },
  { key: "department", label: "إدارة محددة" },
  { key: "list", label: "قائمة موظفين" },
];

const CONTRACT_LABELS: Record<string, string> = {
  permanent: "دائم",
  fixed: "محدد المدة",
  temporary: "مؤقت",
  part_time: "دوام جزئي",
};

const MONTHS = [
  "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
  "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر",
];

interface PreviewRow {
  employee: number;
  code: string;
  name: string;
  grade: string;
  position: string;
  branch: string;
  basic_salary: string;
  /** القيمة كما أُدخلت لهذا الموظف (مبلغ أو نسبة) — ترجع من المعاينة. */
  input_value?: string;
  amount: string;
  impact: string;
  /** ضريبة الكشف المنفصل وصافيه — «كشف منفصل» طريقة دفع لا إعفاء. */
  tax?: string;
  net?: string;
  taxable?: string;
}
interface ExcludedRow { employee: number; code: string; name: string; reason: string }
/** إسناد قائم لبند على موظف — «فك الارتباط» يحذف السطر ده وحده. */
interface ExistingAssignment {
  id: number;
  employee: number;
  component: number;
  value?: string | null;
  effective_from?: string;
  effective_to?: string | null;
  is_active?: boolean;
}
interface Preview {
  component: number;
  component_name: string;
  component_kind: string;
  payout_mode?: string;
  period: { year: number; month: number; from: string; to: string; label: string };
  rows: PreviewRow[];
  excluded: ExcludedRow[];
  totals: { count: number; amount: string; tax?: string; net?: string; excluded: number };
}
interface TreasuryAccount { id: number; name: string; kind?: string }
interface Application {
  id: number;
  payout_mode: string;
  status: string;
  component: number;
  component_name: string;
  component_kind: string;
  period_label: string;
  mode: string;
  applied_count: number;
  total_amount: string;
  tax_amount?: string;
  net_amount?: string;
  skipped: ExcludedRow[];
  rows?: PreviewRow[];
  created_by_name?: string;
  created_at?: string;
}

/** تهريب النص قبل كتابته في نافذة الطباعة — الأسماء تأتي من قاعدة البيانات. */
function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export default function ComponentApplyPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const canApply = hasPerm("hr:create");
  // صرف الكشف يخرج نقدًا: صلاحية خزينة، وعكسه صلاحية عكس خزينة.
  const canPay = hasPerm("treasury:post");
  // اعتماد كشف البند المنفصل يُرحّل الاستحقاق في الدفاتر: صلاحية اعتماد.
  const canApprove = hasPerm("hr:approve");
  const canReverse = hasPerm("treasury:reverse");

  const components = useLoad<PayrollComponent[]>(
    () => apiGet<PayrollComponent[]>(`/hr/payroll-components/?company=${companyId ?? 0}`),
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
  const grades = useLoad<{ id: number; name_ar: string }[]>(
    () => apiGet(`/hr/job-grades/?company=${companyId ?? 0}`),
    [companyId],
  );
  const positions = useLoad<{ id: number; name_ar: string }[]>(
    () => apiGet(`/hr/job-positions/?company=${companyId ?? 0}`),
    [companyId],
  );
  const branches = useLoad<{ id: number; name: string }[]>(
    () => apiGet(`/core/branches/?company=${companyId ?? 0}`),
    [companyId],
  );
  const treasury = useLoad<TreasuryAccount[]>(
    () => apiGet(`/treasury/accounts/?company=${companyId ?? 0}`),
    [companyId],
  );
  const [payAccount, setPayAccount] = useState("");
  const [payDate, setPayDate] = useState("");
  const [reloadKey, setReloadKey] = useState(0);
  const applications = useLoad<Application[]>(
    () => apiGet(`/hr/employee-components/applications/?company=${companyId ?? 0}`),
    [companyId, reloadKey],
  );
  const now = new Date();
  const [componentId, setComponentId] = useState("");
  const [year, setYear] = useState(String(now.getFullYear()));
  const [month, setMonth] = useState(String(now.getMonth() + 1));
  const [mode, setMode] = useState<Mode>("once");
  // تاريخان اختياريان يغلبان حدود الشهر — بند يبدأ من نص الشهر وارد.
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [value, setValue] = useState("");
  const [scope, setScope] = useState<Scope>("all");
  const [departmentId, setDepartmentId] = useState("");
  const [selected, setSelected] = useState<number[]>([]);
  const [contractType, setContractType] = useState("");
  const [grade, setGrade] = useState("");
  const [position, setPosition] = useState("");
  // الفرع يبدأ من فرع المستخدم (أو النشط في الترويسة) — لا شاشة تبدأ بفرع فارغ.
  const [branch, setBranch] = useDefaultBranch();

  const [preview, setPreview] = useState<Preview | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  // قيمة كل سطر لوحده (قرار أحمد ٢٨/١٢/٢٠٢٦): مفيش «مبلغ واحد للكل».
  const [rowValues, setRowValues] = useState<Record<number, string>>({});
  // إسنادات البند المختار: الموظف اللي عنده البند يبان معلَّم، وسلّته تفك
  // الارتباط بدل ما التطبيق يكرّر السطر (قرار أحمد ٢٨/١٢/٢٠٢٦).
  const existing = useLoad<ExistingAssignment[]>(
    async () => {
      if (!componentId) return [];
      const data = await apiGet<ExistingAssignment[] | { results: ExistingAssignment[] }>(
        `/hr/employee-components/?component=${componentId}`,
      );
      return Array.isArray(data) ? data : data.results ?? [];
    },
    [componentId, reloadKey],
  );

  // تابّان: «تطبيق» للشغل، و«السجل» لآخر التطبيقات — الشاشة مش كشف حساب.
  const [view, setView] = useState<"apply" | "log">("apply");
  // كارت القيد المفتوح من سجل التطبيقات (مصدر component_application).
  const [journalApp, setJournalApp] = useState<number | null>(null);
  const [showExcluded, setShowExcluded] = useState(false);
  const [showResultExcluded, setShowResultExcluded] = useState(false);
  const [payTarget, setPayTarget] = useState<Application | null>(null);
  // إشعار تحديث الضريبة على الوعاء التراكمي — يُعرض على الشاشة قبل الصرف،
  // فالمستخدم يشوف الرقم النهائي لا يكتشفه بعد الخصم.
  const [payNotice, setPayNotice] = useState<string | null>(null);
  const [result, setResult] = useState<Application | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const assignable = useMemo(
    () =>
      (components.data ?? []).filter(
        (component) =>
          component.is_active !== false &&
          !["employee_insurance", "employer_insurance", "progressive_tax"].includes(component.method),
      ),
    [components.data],
  );
  const component = assignable.find((item) => String(item.id) === componentId) ?? null;
  // الكشف المنفصل: طريقة دفع — الضريبة تُستقطع منه ويُصرف الصافي.
  const separate = component?.payout_mode === "separate";
  const activeEmployees = (employees.data ?? []).filter((employee) => employee.status === "active");
  // الخانة تتبدّل حسب طريقة البند (قرار أحمد ٢٨/١٢/٢٠٢٦): مبلغ ثابت → جنيه،
  // نسبة → % والقيمة المحسوبة تظهر جنبها. الطرق المحسوبة من النظام
  // (تأمينات/ضريبة/حسب الأيام) مالهاش خانة يدوية.
  const percentMethod = component?.method === "percent_basic";
  const perRowEditable = ["fixed", "percent_basic", "manual"].includes(component?.method ?? "");
  const typedRowAmount = (row: PreviewRow) => {
    const typed = rowValues[row.employee];
    if (typed === undefined || typed === "" || !Number.isFinite(Number(typed))) return Number(row.amount);
    if (percentMethod) return (Number(row.basic_salary) * Number(typed)) / 100;
    return Number(typed);
  };
  const liveTotal = preview
    ? preview.rows.reduce((sum, row) => sum + (perRowEditable ? typedRowAmount(row) : Number(row.amount)), 0)
    : 0;
  const liveTotalText = liveTotal.toFixed(2);
  // الموظف اللي عنده البند أصلًا: يتعلَّم، وسلّته تفك الارتباط (مش تكرّر).
  const existingByEmployee = new Map(
    (existing.data ?? []).filter((item) => item.is_active !== false).map((item) => [item.employee, item]),
  );
  const removeRow = async (row: PreviewRow) => {
    const link = existingByEmployee.get(row.employee);
    if (!link) {
      setSelected((current) => current.filter((id) => id !== row.employee));
      return;
    }
    const ok = window.confirm(
      `فك ارتباط «${row.code} ${row.name}» بالبند؟\n` +
        "ده بيفك ارتباط الموظف بالبند بس — الموظف نفسه مش هيتحذف من البرنامج.",
    );
    if (!ok) return;
    setBusy(true);
    setError(null);
    try {
      await apiDelete(`/hr/employee-components/${link.id}/`);
      setReloadKey((key) => key + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر فك الارتباط");
    } finally {
      setBusy(false);
    }
  };
  const addEmployee = () => {
    setScope("list");
  };

  const body = () => ({
    component: Number(componentId),
    year: Number(year),
    month: Number(month),
    mode,
    value: value === "" ? null : Number(value),
    values: Object.entries(rowValues)
      .filter(([, typed]) => typed !== "" && Number.isFinite(Number(typed)))
      .map(([employee, typed]) => ({ employee: Number(employee), value: Number(typed) })),
    scope,
    department: scope === "department" ? Number(departmentId) : null,
    employees: scope === "list" ? selected : [],
    grade: grade ? Number(grade) : null,
    position: position ? Number(position) : null,
    branch: branch ? Number(branch) : null,
    contract_type: contractType,
    from_date: fromDate || null,
    to_date: toDate || null,
  });

  const ready =
    componentId !== "" &&
    (scope !== "department" || departmentId !== "") &&
    (scope !== "list" || selected.length > 0);

  // تغيير البند أو الشهر يبدأ بقيم جديدة — قيم شهر سابق ما تنتقلش لشهر تاني.
  useEffect(() => {
    setRowValues({});
  }, [componentId, year, month]);

  // المعاينة تتحسب تلقائيًا مع كل تغيير: الجدول هو الشاشة، مش خطوة يدوية.
  useEffect(() => {
    if (!ready) { setPreview(null); return; }
    const timer = setTimeout(() => {
      setPreviewBusy(true);
      apiPost<Preview>("/hr/employee-components/apply-preview/", body())
        .then((data) => { setPreview(data); setShowExcluded(false); setError(null); })
        .catch((err) => { setPreview(null); setError(err instanceof Error ? err.message : "تعذّرت المعاينة"); })
        .finally(() => setPreviewBusy(false));
    }, 450);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [componentId, year, month, mode, value, scope, departmentId, selected.join(","), contractType, grade, position, branch, fromDate, toDate, JSON.stringify(rowValues)]);

  const apply = async () => {
    if (!preview || preview.rows.length === 0) return;
    const label = `${preview.component_name} — ${preview.period.label}`;
    if (!window.confirm(`تطبيق «${label}» على ${preview.rows.length} موظف بإجمالي ${fmtMoney(preview.totals.amount)}؟`)) return;
    setBusy(true); setError(null);
    try {
      const application = await apiPost<Application>("/hr/employee-components/apply/", body());
      setResult(application);
      setReloadKey((key) => key + 1);
      setPreview(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر التطبيق");
    } finally {
      setBusy(false);
    }
  };

  const exportApplication = async (application: Application, part: "rows" | "excluded") => {
    setError(null);
    try {
      await apiDownload(
        `/hr/employee-components/applications/${application.id}/export/?part=${part}`,
        `component-application-${application.period_label}-${part}.xlsx`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر التصدير");
    }
  };

  /**
   * حوار الصرف: يفتح عند الضغط على «صرف».
   *
   * أول ما يفتح نعيد حساب ضريبة الكشف على الوعاء التراكمي حتى تاريخ الصرف:
   * الرقم اللي المستخدم بيشوفه هو الرقم اللي هيتدفع، ولو اتغيّر يظهر
   * الإشعار على الشاشة قبل ما يدوس «تأكيد الصرف».
   */
  const openPay = async (application: Application) => {
    const accounts = treasury.data ?? [];
    setPayAccount((current) => current || (accounts.length === 1 ? String(accounts[0].id) : ""));
    setPayNotice(null);
    setPayTarget(application);
    try {
      const fresh = await apiPost<Application & { tax_refresh?: TaxRefresh | null }>(
        `/hr/employee-components/applications/${application.id}/refresh-tax/`,
        {},
      );
      setPayTarget(fresh);
      const change = fresh.tax_refresh;
      if (change) {
        setPayNotice(
          `الضريبة اتحدثت على الوعاء التراكمي: من ${fmtMoney(change.from_tax)} لـ${fmtMoney(change.to_tax)} — الصافي بقى ${fmtMoney(change.to_net)} بدل ${fmtMoney(change.from_net)}.`,
        );
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تحديث ضريبة الكشف");
    }
  };

  const paySheet = async (application: Application, confirmTax = false) => {
    if (!payAccount) { setError("اختر حساب الخزينة أو البنك للصرف."); return; }
    setBusy(true); setError(null);
    try {
      const updated = await apiPost<Application>(
        `/hr/employee-components/applications/${application.id}/pay/`,
        {
          treasury_account: Number(payAccount),
          payment_date: payDate || null,
          ...(confirmTax ? { confirm_tax_correction: true } : {}),
        },
      );
      setResult(updated);
      setPayTarget(null);
      setPayNotice(null);
      setReloadKey((key) => key + 1);
    } catch (err) {
      // شبكة الأمان الأخيرة: كشف تاني اتصرف في نفس اللحظة. نقف مرة واحدة
      // بالرقمين ونسأل — مسار للأمام، لا شاشة مسدودة ولا تغيير صامت.
      if (!confirmTax && err instanceof ApiConfirmationError && err.code === SHEET_TAX_CHANGED) {
        setBusy(false);
        if (window.confirm(err.message)) await paySheet(application, true);
        return;
      }
      setError(err instanceof Error ? err.message : "تعذّر صرف الكشف");
    } finally {
      setBusy(false);
    }
  };

  /** اعتماد كشف منفصل: يُثبت الاستحقاق (مصروف/التزام) قبل الصرف. */
  const approveSheet = async (application: Application) => {
    if (!window.confirm(
      `اعتماد كشف «${application.component_name}» بإجمالي ${fmtMoney(application.total_amount)}؟ `
      + "يُثبت الاستحقاق في الدفاتر (مصروف البند / التزامه) قبل الصرف.",
    )) return;
    setBusy(true); setError(null);
    try {
      const updated = await apiPost<Application>(
        `/hr/employee-components/applications/${application.id}/approve/`,
        {},
      );
      setResult(updated);
      setReloadKey((key) => key + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر اعتماد الكشف");
    } finally {
      setBusy(false);
    }
  };

  /** إلغاء اعتماد كشف لم يُصرف: يُعكس قيد الاستحقاق ويعود «مُطبَّق». */
  const cancelApproval = async (application: Application) => {
    if (!window.confirm(`إلغاء اعتماد كشف «${application.component_name}» وعكس قيد استحقاقه؟`)) return;
    setBusy(true); setError(null);
    try {
      const updated = await apiPost<Application>(
        `/hr/employee-components/applications/${application.id}/cancel-approval/`,
        {},
      );
      setResult(updated);
      setReloadKey((key) => key + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر إلغاء الاعتماد");
    } finally {
      setBusy(false);
    }
  };

  const reverseSheet = async (application: Application) => {
    if (!window.confirm(`عكس صرف كشف «${application.component_name}» وإرجاعه بانتظار الصرف؟`)) return;
    setBusy(true); setError(null);
    try {
      const updated = await apiPost<Application>(
        `/hr/employee-components/applications/${application.id}/cancel-payment/`,
        {},
      );
      setResult(updated);
      setReloadKey((key) => key + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر عكس الصرف");
    } finally {
      setBusy(false);
    }
  };

  /** طباعة ورقة التطبيق من نفس الأرقام المعروضة — بلا حوار طباعة داخلي. */
  const printApplication = (application: Application, rows: PreviewRow[], excluded: ExcludedRow[], total: string) => {
    const win = window.open("", "_blank");
    if (!win) return;
    // الكشف المنفصل: الضريبة والصافي يُطبعان مع الإجمالي — نفس أرقام الشاشة.
    const separate = application.payout_mode === "separate";
    const lines = rows
      .map(
        (row) => `<tr><td>${escapeHtml(row.name)}</td><td>${escapeHtml(row.code)}</td><td>${escapeHtml(row.grade)}</td>
          <td>${escapeHtml(row.position)}</td><td>${escapeHtml(row.branch)}</td><td class="num">${fmtMoney(row.basic_salary)}</td>
          <td class="num">${fmtMoney(row.amount)}</td><td class="num">${fmtMoney(row.impact)}</td>
          ${separate ? `<td class="num">${fmtMoney(row.tax ?? "0")}</td><td class="num">${fmtMoney(row.net ?? row.amount)}</td>` : ""}</tr>`,
      )
      .join("");
    const excludedLines = excluded
      .map(
        (row) =>
          `<tr><td>${escapeHtml(row.name)}</td><td>${escapeHtml(row.code)}</td><td>${escapeHtml(row.reason)}</td></tr>`,
      )
      .join("");
    win.document.write(`<!doctype html><html dir="rtl" lang="ar"><head><meta charset="utf-8">
      <title>تطبيق بند — ${escapeHtml(application.component_name)}</title>
      <style>
        body{font-family:system-ui,sans-serif;padding:16px;color:#111}
        h1{font-size:16px;margin:0 0 4px}
        .meta{font-size:12px;color:#555;margin-bottom:12px}
        table{width:100%;border-collapse:collapse;font-size:12px;margin-bottom:14px}
        th,td{border:1px solid #ccc;padding:4px 6px;text-align:right}
        th{background:#f1f3f5}
        .num{font-variant-numeric:tabular-nums}
        tfoot td{font-weight:700;background:#f8f9fa}
        h2{font-size:13px;margin:10px 0 6px}
      </style></head><body>
      <h1>تطبيق بند: ${escapeHtml(application.component_name)}</h1>
      <div class="meta">الشهر: ${escapeHtml(application.period_label)} · عدد الموظفين: ${application.applied_count} · الإجمالي: ${fmtMoney(total)}${
        separate
          ? ` · الضريبة: ${fmtMoney(application.tax_amount ?? "0")} · الصافي: ${fmtMoney(application.net_amount ?? total)}`
          : ""
      }</div>
      <table><thead><tr><th>الاسم</th><th>الكود</th><th>الدرجة</th><th>المسمى</th><th>الفرع</th><th>الأساسي</th><th>قيمة البند</th><th>الأثر على الصافي</th>${
        separate ? "<th>الضريبة</th><th>الصافي بعد الضريبة</th>" : ""
      }</tr></thead>
      <tbody>${lines}</tbody>
      <tfoot><tr><td>الإجمالي — ${application.applied_count} موظف</td><td></td><td></td><td></td><td></td><td></td><td class="num">${fmtMoney(total)}</td><td class="num">${fmtMoney(total)}</td>${
        separate
          ? `<td class="num">${fmtMoney(application.tax_amount ?? "0")}</td><td class="num">${fmtMoney(application.net_amount ?? total)}</td>`
          : ""
      }</tr></tfoot>
      </table>
      ${excluded.length ? `<h2>لم يُطبَّق على ${excluded.length}</h2><table><thead><tr><th>الاسم</th><th>الكود</th><th>سبب الاستبعاد</th></tr></thead><tbody>${excludedLines}</tbody></table>` : ""}
      </body></html>`);
    win.document.close();
    win.focus();
    win.print();
  };

  const payDialog = payTarget && (
    <div className="notice-box" style={{ marginTop: "0.5rem" }}>
      <div style={{ fontWeight: 600, marginBottom: "0.35rem" }}>
        صرف كشف «{payTarget.component_name}» — صافي {fmtMoney(payTarget.net_amount ?? payTarget.total_amount)}
      </div>
      <div className="small muted" style={{ marginBottom: "0.35rem" }}>
        الإجمالي {fmtMoney(payTarget.total_amount)} − ضريبة {fmtMoney(payTarget.tax_amount ?? "0")} ={" "}
        صافي {fmtMoney(payTarget.net_amount ?? payTarget.total_amount)}. الضريبة تُرحَّل على حساب ضريبة كسب العمل المستحقة.
      </div>
      {payNotice && (
        <div className="small" style={{ marginBottom: "0.35rem", color: "#8a6d3b", fontWeight: 600 }}>
          {payNotice}
        </div>
      )}
      <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap", alignItems: "center" }}>
        <select value={payAccount} onChange={(e) => setPayAccount(e.target.value)} style={{ maxWidth: "16rem" }}>
          <option value="">— اختر الخزينة أو البنك —</option>
          {(treasury.data ?? []).map((item) => (
            <option key={item.id} value={String(item.id)}>{item.name}</option>
          ))}
        </select>
        {/* DateInput لا <input type="date">: المتصفح يرسم الخانة الخام بصيغة
            لغته (mm/dd/yyyy) داخل واجهة عربية. */}
        <DateInput value={payDate} onChange={setPayDate} ariaLabel="تاريخ الصرف" />
        <Button
          variant="primary"
          size="sm"
          type="button"
          disabled={!canPay || busy || !payAccount}
          title={canPay ? undefined : "الصرف من الخزينة يحتاج صلاحية خزينة"}
          onClick={() => void paySheet(payTarget)}
        >
          تأكيد الصرف
        </Button>
        <Button variant="outline-secondary" size="sm" type="button" onClick={() => setPayTarget(null)}>
          إلغاء
        </Button>
      </div>
      {!canPay && <div className="small muted" style={{ marginTop: "0.3rem" }}>الصرف يحتاج صلاحية خزينة.</div>}
    </div>
  );

  if (components.loading) return <Loading />;

  return (
    <div>
      <PageHeader
        title="تطبيق بند"
        subtitle="اختر البند والشهر والموظفين — تشوف الأثر قبل التطبيق، وتطبّق أو تطبع أو تصدّر. الاستبعاد تلقائي بالسبب."
      />
      <div className="tabs" role="tablist" aria-label="أقسام تطبيق البند">
        <button
          type="button"
          role="tab"
          aria-selected={view === "apply"}
          className={`tab${view === "apply" ? " active" : ""}`}
          onClick={() => setView("apply")}
        >
          تطبيق
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={view === "log"}
          className={`tab${view === "log" ? " active" : ""}`}
          onClick={() => setView("log")}
        >
          السجل
          <span className="tab-count">{applications.data?.length ?? 0}</span>
        </button>
      </div>
      <ErrorBox message={error} />

      {view === "apply" && (
        <>
          <Card title="بيانات التطبيق">
            <div className="form-grid">
              <label className="field">
                <span>البند *</span>
                <select value={componentId} onChange={(e) => setComponentId(e.target.value)}>
                  <option value="">— اختر بندًا —</option>
                  {assignable.map((item) => (
                    <option key={item.id} value={String(item.id)}>
                      {item.code} — {item.name_ar}
                    </option>
                  ))}
                </select>
                {component && (
                  <small className="muted">
                    {component.kind === "deduction" ? "استقطاع" : component.kind === "employer_share" ? "حصة صاحب العمل" : "استحقاق"}
                    {" — "}
                    {methodLabel(component.method)}
                  </small>
                )}
              </label>
              <label className="field">
                <span>الشهر *</span>
                <select value={month} onChange={(e) => setMonth(e.target.value)}>
                  {MONTHS.map((label, index) => (
                    <option key={label} value={String(index + 1)}>{label}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>السنة *</span>
                <input type="number" value={year} onChange={(e) => setYear(e.target.value)} />
              </label>
              <label className="field">
                <span>طريقة الإسناد *</span>
                <select value={mode} onChange={(e) => setMode(e.target.value as Mode)}>
                  <option value="once">مرة واحدة في هذا الشهر</option>
                  <option value="recurring">مستمر من هذا الشهر</option>
                </select>
              </label>
              <label className="field">
                <span>قيمة افتراضية (تُستخدم للسطر اللي اتساب فاضي)</span>
                <input type="number" step="0.01" min="0" value={value} onChange={(e) => setValue(e.target.value)} />
              </label>
              <label className="field">
                <span>من تاريخ (فارغ = أول الشهر)</span>
                <DateInput value={fromDate} onChange={setFromDate} />
              </label>
              <label className="field">
                <span>إلى تاريخ (فارغ = آخر الشهر / مفتوح)</span>
                <DateInput value={toDate} onChange={setToDate} />
              </label>
              <label className="field">
                <span>النطاق</span>
                <select value={scope} onChange={(e) => { setScope(e.target.value as Scope); setSelected([]); }}>
                  {SCOPES.map((item) => (
                    <option key={item.key} value={item.key}>{item.label}</option>
                  ))}
                </select>
              </label>
              {/* فلترة زيادة (قرار ٢ يناير): نوع العقد والدرجة والمسمى والفرع
                  مخفيين افتراضيًا — الشاشة كانت ١٢ حقلًا في ٣ صفوف. «كل
                  الموظفين» يمسح الفلترة فترجع القائمة كاملة. */}
              <ExtraOptions
                label="فلتر"
                activeCount={[contractType, grade, position, branch].filter(Boolean).length}
                action={
                  <Button
                    variant="outline-secondary"
                    size="sm"
                    type="button"
                    onClick={() => {
                      setContractType("");
                      setGrade("");
                      setPosition("");
                      setBranch(ALL_BRANCHES);
                      setSelected([]);
                    }}
                  >
                    كل الموظفين
                  </Button>
                }
              >
              <label className="field">
                <span>نوع العقد</span>
                <select value={contractType} onChange={(e) => setContractType(e.target.value)}>
                  <option value="">كل الأنواع</option>
                  {Object.entries(CONTRACT_LABELS).map(([code, label]) => (
                    <option key={code} value={code}>{label}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>الدرجة الوظيفية</span>
                <select value={grade} onChange={(e) => setGrade(e.target.value)}>
                  <option value="">كل الدرجات</option>
                  {(grades.data ?? []).map((item) => <option key={item.id} value={String(item.id)}>{item.name_ar}</option>)}
                </select>
              </label>
              <label className="field">
                <span>المسمى الوظيفي</span>
                <select value={position} onChange={(e) => setPosition(e.target.value)}>
                  <option value="">كل المسميات</option>
                  {(positions.data ?? []).map((item) => <option key={item.id} value={String(item.id)}>{item.name_ar}</option>)}
                </select>
              </label>
              <label className="field">
                <span>الفرع</span>
                <select value={branch} onChange={(e) => setBranch(e.target.value)}>
                  <option value="">كل الفروع</option>
                  {(branches.data ?? []).map((item) => <option key={item.id} value={String(item.id)}>{item.name}</option>)}
                </select>
              </label>
              </ExtraOptions>
              {scope === "department" && (
                <label className="field">
                  <span>الإدارة *</span>
                  <select value={departmentId} onChange={(e) => setDepartmentId(e.target.value)}>
                    <option value="">— اختر الإدارة —</option>
                    {(departments.data ?? []).map((item) => (
                      <option key={item.id} value={String(item.id)}>{item.name_ar}</option>
                    ))}
                  </select>
                </label>
              )}
              {scope === "list" && (
                <EmployeeChecklist
                  title="الموظفون المشمولون"
                  noun="مشمول"
                  options={activeEmployees}
                  selected={selected}
                  onChange={setSelected}
                  contractLabel={(code) => (code ? CONTRACT_LABELS[code] ?? code : "—")}
                />
              )}
            </div>
          </Card>

          {component?.payout_mode === "separate" && (
            <div className="small muted" style={{ marginTop: "0.4rem" }}>
              كشف منفصل — لا يُسند ولا يدخل دورة المرتبات ولا تأميناتها. يُعتمد أولًا فيُثبت استحقاقه
              (مصروف البند / التزامه)، ثم يُصرف من الخزينة أو البنك على حساب الالتزام لا المصروف.
            </div>
          )}

          {previewBusy && !preview && (
            <Card title="المعاينة"><Loading label="جارٍ حساب المعاينة…" /></Card>
          )}

          {preview && (
            <Card title={`المعاينة — ${preview.component_name} · ${preview.period.label}`}>
              <div style={{ display: "flex", gap: "0.5rem", alignItems: "center", flexWrap: "wrap", justifyContent: "space-between", marginBottom: "0.6rem" }}>
                <div className="small muted">
                  {preview.rows.length} موظف · الإجمالي {fmtMoney(liveTotalText)}
                  {separate && (
                    <>
                      {" · "}الضريبة {fmtMoney(preview.totals.tax ?? "0")}
                      {" · "}
                      <strong>الصافي {fmtMoney(preview.totals.net ?? preview.totals.amount)}</strong>
                    </>
                  )}
                </div>
                <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
                  <Button
                    variant="outline-secondary"
                    size="sm"
                    type="button"
                    onClick={addEmployee}
                    title="اختيار موظف بالبحث وإضافته للقائمة"
                  >
                    + إضافة موظف
                  </Button>
                  <Button
                    variant="outline-secondary"
                    size="sm"
                    type="button"
                    onClick={() =>
                      printApplication(
                        {
                          id: 0, component: preview.component, component_name: preview.component_name,
                          component_kind: preview.component_kind, period_label: preview.period.label,
                          payout_mode: preview.payout_mode ?? "payroll", status: "applied",
                          mode, applied_count: preview.rows.length, total_amount: preview.totals.amount,
                          skipped: preview.excluded,
                        },
                        preview.rows,
                        preview.excluded,
                        preview.totals.amount,
                      )
                    }
                  >
                    طباعة
                  </Button>
                  <Button variant="primary" size="sm" type="button" disabled={!canApply || busy || preview.rows.length === 0} onClick={() => void apply()}>
                    {busy ? "جارٍ التطبيق…" : "تطبيق"}
                  </Button>
                </div>
              </div>
              <DataTable
                dense
                columns={[
                  {
                    key: "c1",
                    header: "الاسم",
                    text: true,
                    render: (row) => (
                      <>
                        {row.name}
                        {existingByEmployee.has(row.employee) && (
                          <span className="badge" style={{ marginInlineStart: "0.4rem", opacity: 0.8 }}>
                            مُسند
                          </span>
                        )}
                      </>
                    ),
                  },
                  { key: "c2", header: "الكود", className: "nowrap", render: (row) => row.code },
                  { key: "c3", header: "الدرجة", render: (row) => row.grade || "—" },
                  { key: "c4", header: "المسمى", render: (row) => row.position || "—" },
                  { key: "c5", header: "الفرع", render: (row) => row.branch || "—" },
                  { key: "c6", header: "الأساسي", numeric: true, render: (row) => fmtMoney(row.basic_salary) },
                  {
                    key: "c7i",
                    header: percentMethod ? "النسبة %" : "المبلغ",
                    numeric: true,
                    render: (row: PreviewRow) =>
                      perRowEditable ? (
                        <input
                          type="number"
                          min="0"
                          step="0.01"
                          inputMode="decimal"
                          aria-label={`قيمة ${row.name}`}
                          placeholder={row.input_value ?? (value === "" ? "" : value)}
                          value={rowValues[row.employee] ?? ""}
                          onChange={(e) =>
                            setRowValues((current) => ({ ...current, [row.employee]: e.target.value }))
                          }
                          style={{ width: "6.5rem", textAlign: "center" }}
                        />
                      ) : (
                        "—"
                      ),
                  },
                  { key: "c7", header: "قيمة البند", numeric: true, render: (row) => fmtMoney(row.amount) },
                  {
                    key: "c8",
                    header: "الأثر على الصافي",
                    numeric: true,
                    render: (row) => (
                      <span style={{ color: Number(row.impact) < 0 ? "var(--danger)" : Number(row.impact) > 0 ? "var(--success)" : "var(--muted)", fontWeight: 600 }}>
                        {fmtMoney(row.impact)}
                      </span>
                    ),
                  },
                  ...(separate
                    ? [
                        {
                          key: "c9",
                          header: "الضريبة",
                          numeric: true,
                          render: (row: PreviewRow) => fmtMoney(row.tax ?? "0"),
                        },
                        {
                          key: "c10",
                          header: "الصافي بعد الضريبة",
                          numeric: true,
                          render: (row: PreviewRow) => (
                            <span style={{ fontWeight: 600 }}>{fmtMoney(row.net ?? row.amount)}</span>
                          ),
                        },
                      ]
                    : []),
                  {
                    key: "c99",
                    header: "",
                    render: (row: PreviewRow) => (
                      <Button
                        variant="outline-secondary"
                        size="sm"
                        type="button"
                        disabled={busy}
                        title={
                          existingByEmployee.has(row.employee)
                            ? "فك ارتباط الموظف بالبند"
                            : "استبعاد الموظف من التطبيق"
                        }
                        aria-label={`فك ارتباط ${row.name}`}
                        onClick={() => void removeRow(row)}
                      >
                        🗑
                      </Button>
                    ),
                  },
                ]}
                rows={preview.rows}
                rowKey={(row) => row.employee}
                searchPlaceholder="ابحث بالاسم أو الكود…"
                emptyMessage="لا موظفين في هذا النطاق."
                footer={
                  separate
                    ? [
                        `الإجمالي — ${preview.rows.length} موظف`,
                        "", "", "", "", "", "",
                        fmtMoney(liveTotalText),
                        fmtMoney(liveTotalText),
                        fmtMoney(preview.totals.tax ?? "0"),
                        fmtMoney(preview.totals.net ?? preview.totals.amount),
                        "",
                      ]
                    : [
                        `الإجمالي — ${preview.rows.length} موظف`,
                        "", "", "", "", "", "",
                        fmtMoney(liveTotalText),
                        fmtMoney(liveTotalText),
                        "",
                      ]
                }
                tableClassName="table--excel table--mobile-cards"
              />
              <div className="small" style={{ marginTop: "0.5rem" }}>
                {preview.excluded.length > 0 ? (
                  <button type="button" className="link-toggle" onClick={() => setShowExcluded((open) => !open)}>
                    {preview.excluded.length} مستبعدين — {showExcluded ? "اخفِ" : "اعرض"}
                  </button>
                ) : (
                  <span className="muted">لا مستبعدين في هذا النطاق.</span>
                )}
                {showExcluded && preview.excluded.length > 0 && (
                  <ul style={{ margin: "0.4rem 0 0", paddingInlineStart: "1.1rem" }}>
                    {preview.excluded.map((item) => (
                      <li key={item.code}>
                        {item.name} ({item.code}) — {item.reason}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <div className="small muted" style={{ marginTop: "0.4rem" }}>
                معاينة فقط — لم يُحفظ شيء. «مرة واحدة» يُسند الشهر المختار وحده، و«مستمر» يُسند من أوله بلا نهاية.
              </div>
            </Card>
          )}

          {result && (
            <Card>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.75rem", flexWrap: "wrap" }}>
                <div>
                  <div style={{ fontWeight: 600 }}>{result.component_name} — {result.period_label}</div>
                  <div className="small muted">
                    {result.applied_count} موظف · الإجمالي {fmtMoney(result.total_amount)}
                    {result.payout_mode === "separate" && (
                      <>
                        {" · "}الضريبة {fmtMoney(result.tax_amount ?? "0")}
                        {" · "}
                        <strong>الصافي {fmtMoney(result.net_amount ?? result.total_amount)}</strong>
                      </>
                    )}
                  </div>
                </div>
                <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
                  {result.payout_mode === "separate" && result.status === "applied" && (
                    <Button
                      variant="primary"
                      size="sm"
                      type="button"
                      disabled={!canApprove || busy}
                      title={canApprove ? undefined : "اعتماد الكشف يحتاج صلاحية اعتماد"}
                      onClick={() => void approveSheet(result)}
                    >
                      اعتماد
                    </Button>
                  )}
                  {result.payout_mode === "separate" && result.status === "approved" && (
                    <>
                      <span className="badge bg-info">معتمد — استحقاقه مُقيَّد</span>
                      <Button
                        variant="primary"
                        size="sm"
                        type="button"
                        disabled={!canPay || busy}
                        title={canPay ? undefined : "الصرف من الخزينة يحتاج صلاحية خزينة"}
                        onClick={() => void openPay(result)}
                      >
                        صرف
                      </Button>
                      <Button
                        variant="outline-secondary"
                        size="sm"
                        type="button"
                        disabled={!canApprove || busy}
                        onClick={() => void cancelApproval(result)}
                      >
                        إلغاء الاعتماد
                      </Button>
                    </>
                  )}
                  {result.payout_mode === "separate" && result.status === "paid" && (
                    <>
                      <span className="badge bg-success">مصروف</span>
                      <Button
                        variant="outline-secondary"
                        size="sm"
                        type="button"
                        disabled={!canReverse || busy}
                        title={canReverse ? undefined : "عكس الصرف يحتاج صلاحية عكس حركات الخزينة"}
                        onClick={() => void reverseSheet(result)}
                      >
                        عكس الصرف
                      </Button>
                    </>
                  )}
                  <Button variant="outline-secondary" size="sm" type="button" onClick={() => setResult(null)}>
                    إغلاق
                  </Button>
                </div>
              </div>
              {result.payout_mode === "separate" && result.status !== "paid" && !canPay && (
                <div className="small muted" style={{ marginTop: "0.35rem" }}>الصرف يحتاج صلاحية خزينة.</div>
              )}
              {payTarget?.id === result.id && payDialog}
              {result.skipped.length > 0 && (
                <div className="small" style={{ marginTop: "0.4rem" }}>
                  <button type="button" className="link-toggle" onClick={() => setShowResultExcluded((open) => !open)}>
                    {result.skipped.length} مستبعدين — {showResultExcluded ? "اخفِ" : "اعرض"}
                  </button>
                  {showResultExcluded && (
                    <ul style={{ margin: "0.4rem 0 0", paddingInlineStart: "1.1rem" }}>
                      {result.skipped.map((item) => (
                        <li key={item.code}>{item.name} ({item.code}) — {item.reason}</li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
            </Card>
          )}
        </>
      )}

      {view === "log" && (
        <Card title="آخر التطبيقات">
          <DataTable
            columns={[
              { key: "c1", header: "البند", text: true, render: (row) => row.component_name },
              { key: "c2", header: "الشهر", className: "nowrap", render: (row) => row.period_label },
              { key: "c3", header: "طريقة الإسناد", render: (row) => (row.mode === "recurring" ? "مستمر" : "مرة واحدة") },
              { key: "c3b", header: "الصرف", render: (row) => (row.payout_mode === "separate" ? "كشف منفصل" : "مع المرتب") },
              {
                key: "c3c",
                header: "الحالة",
                render: (row) =>
                  <>
                    {row.payout_mode === "separate" ? (
                      <span
                        className={`badge ${
                          row.status === "paid" ? "bg-success" : row.status === "approved" ? "bg-info" : "bg-warning text-dark"
                        }`}
                      >
                        {row.status === "paid" ? "مصروف" : row.status === "approved" ? "معتمد" : "بانتظار الاعتماد"}
                      </span>
                    ) : (
                      <span className="badge bg-secondary">داخل المرتب</span>
                    )}
                    {row.status !== "applied" ? (
                      <div>
                        <JournalInlineLink onClick={() => setJournalApp(row.id)} />
                      </div>
                    ) : null}
                  </>,
              },
              { key: "c4", header: "عدد الموظفين", numeric: true, render: (row) => String(row.applied_count) },
              { key: "c5", header: "الإجمالي", numeric: true, render: (row) => fmtMoney(row.total_amount) },
              {
                key: "c5b",
                header: "الضريبة",
                numeric: true,
                render: (row) =>
                  row.payout_mode === "separate" ? fmtMoney(row.tax_amount ?? "0") : "—",
              },
              {
                key: "c5c",
                header: "الصافي",
                numeric: true,
                render: (row) =>
                  row.payout_mode === "separate" ? fmtMoney(row.net_amount ?? row.total_amount) : "—",
              },
              { key: "c6", header: "مستبعدون", numeric: true, render: (row) => String(row.skipped.length) },
              { key: "c7", header: "طبّقه", render: (row) => row.created_by_name || "—" },
              {
                key: "actions",
                header: "إجراءات",
                render: (row) => (
                  <div style={{ display: "flex", gap: "0.3rem", flexWrap: "wrap" }}>
                    <Button variant="outline-secondary" size="sm" type="button" onClick={() => void exportApplication(row, "rows")}>
                      تصدير
                    </Button>
                    <Button
                      variant="outline-secondary"
                      size="sm"
                      type="button"
                      onClick={() => printApplication(row, row.rows ?? [], row.skipped, row.total_amount)}
                    >
                      طباعة
                    </Button>
                    {row.payout_mode === "separate" && row.status === "applied" && (
                      <Button
                        variant="primary"
                        size="sm"
                        type="button"
                        disabled={!canApprove || busy}
                        title={canApprove ? undefined : "اعتماد الكشف يحتاج صلاحية اعتماد"}
                        onClick={() => void approveSheet(row)}
                      >
                        اعتماد
                      </Button>
                    )}
                    {row.payout_mode === "separate" && row.status === "approved" && (
                      <>
                        <Button
                          variant="primary"
                          size="sm"
                          type="button"
                          disabled={!canPay || busy}
                          title={canPay ? undefined : "الصرف من الخزينة يحتاج صلاحية خزينة"}
                          onClick={() => void openPay(row)}
                        >
                          صرف
                        </Button>
                        <Button
                          variant="outline-secondary"
                          size="sm"
                          type="button"
                          disabled={!canApprove || busy}
                          onClick={() => void cancelApproval(row)}
                        >
                          إلغاء الاعتماد
                        </Button>
                      </>
                    )}
                    {row.payout_mode === "separate" && row.status === "paid" && (
                      <Button
                        variant="outline-secondary"
                        size="sm"
                        type="button"
                        disabled={!canReverse || busy}
                        onClick={() => void reverseSheet(row)}
                      >
                        عكس الصرف
                      </Button>
                    )}
                  </div>
                ),
              },
            ]}
            rows={applications.data ?? []}
            rowKey={(row) => row.id}
            searchPlaceholder="ابحث بالبند أو الشهر…"
            emptyMessage="لا تطبيقات بعد."
            tableClassName="table--excel table--mobile-cards"
          />
          {payTarget && <div style={{ marginTop: "0.5rem" }}>{payDialog}</div>}
        </Card>
      )}
      {journalApp != null && (
        <JournalEntryCard
          sourceType="component_application"
          sourceId={journalApp}
          title="قيد تطبيق البند"
          onClose={() => setJournalApp(null)}
        />
      )}
    </div>
  );
}
