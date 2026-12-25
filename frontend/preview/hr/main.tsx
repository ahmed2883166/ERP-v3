// معاينة محلية لشاشات «الموارد البشرية» — للقطات الشاشة فقط.
// ليست جزءًا من التطبيق: لا تُستورد من App.tsx ولا تدخل حزمة العميل.
// التشغيل: npx vite build --config preview/hr/vite.config.ts ثم خدمة preview-hr-dist.
import { StrictMode, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import "bootstrap/dist/css/bootstrap.rtl.min.css";
import "../../src/index.css";
import "../../src/look.css";
import "../../src/tables.css";
import { AuthProvider } from "../../src/auth";
import { PermissionsProvider } from "../../src/permissions";
import AttendancePage from "../../src/pages/hr/Attendance";
import LeavePage from "../../src/pages/hr/Leave";
import LoansPage from "../../src/pages/hr/Loans";
import SalaryIncreasesPage from "../../src/pages/hr/SalaryIncreases";
import PayrollPage from "../../src/pages/hr/Payroll";
import PayslipsPage from "../../src/pages/hr/Payslips";
import DepreciationPage from "../../src/pages/assets/Depreciation";
import PhysicalCountsPage from "../../src/pages/assets/PhysicalCounts";
import { DepartmentsPage, JobGradesPage } from "../../src/pages/hr/OrgStructure";
import RulesPage from "../../src/pages/hr/Rules";
import PayrollComponentsPage from "../../src/pages/hr/PayrollComponents";
import PayrollComponentFormPage from "../../src/pages/hr/PayrollComponentForm";
import ComponentApplyPage from "../../src/pages/hr/ComponentAssign";

// ---------------------------------------------------------------- بيانات وهمية

const USER = {
  id: 1,
  username: "admin",
  full_name_ar: "أحمد",
  role: "admin",
  company: { id: 1, name: "شركة النيل للتجارة" },
  branch: 1,
};

const PERMS = [
  "hr:view",
  "hr:create",
  "hr:edit",
  "hr:delete",
  "hr:approve",
  "hr:post",
  "hr:view_payroll",
  "core:branch_all",
  // صلاحية الخزينة: الصرف والعكس — المستخدم في الصور إداري كامل.
  "treasury:post",
  "treasury:reverse",
];

const EMPLOYEES = [
  { id: 1, code: "EMP-001", full_name_ar: "أحمد محمود السيد", status: "active", contract_type: "permanent" },
  { id: 2, code: "EMP-002", full_name_ar: "منى إبراهيم عبد الله", status: "active", contract_type: "permanent" },
  { id: 3, code: "EMP-003", full_name_ar: "طارق فتحي حسن", status: "active", contract_type: "fixed" },
  { id: 4, code: "EMP-004", full_name_ar: "سارة عادل مرسي", status: "active", contract_type: "permanent" },
  { id: 5, code: "EMP-005", full_name_ar: "محمود عبد الرحمن", status: "active", contract_type: "temporary" },
  { id: 6, code: "EMP-006", full_name_ar: "هالة سمير فؤاد", status: "active", contract_type: "permanent" },
  { id: 7, code: "EMP-007", full_name_ar: "خالد عبد العزيز", status: "active", contract_type: "permanent" },
  { id: 8, code: "EMP-008", full_name_ar: "نادية فتحي محمود", status: "active", contract_type: "permanent" },
  { id: 9, code: "EMP-009", full_name_ar: "يوسف صبري علي", status: "active", contract_type: "permanent" },
  { id: 10, code: "EMP-010", full_name_ar: "مصطفى كامل حسن", status: "active", contract_type: "permanent" },
  { id: 11, code: "EMP-011", full_name_ar: "إيمان رضا سليمان", status: "active", contract_type: "permanent" },
  { id: 12, code: "EMP-012", full_name_ar: "عمرو حسام الدين", status: "active", contract_type: "permanent" },
  { id: 13, code: "EMP-013", full_name_ar: "شيماء عبد الله", status: "active", contract_type: "permanent" },
  { id: 14, code: "EMP-014", full_name_ar: "وليد رمضان", status: "active", contract_type: "permanent" },
  { id: 15, code: "EMP-015", full_name_ar: "رانيا مجدي", status: "active", contract_type: "permanent" },
  { id: 16, code: "EMP-016", full_name_ar: "أيمن صلاح", status: "active", contract_type: "permanent" },
  { id: 17, code: "EMP-017", full_name_ar: "دعاء إبراهيم", status: "active", contract_type: "permanent" },
  { id: 18, code: "EMP-018", full_name_ar: "سامح جمال", status: "active", contract_type: "permanent" },
  { id: 19, code: "EMP-019", full_name_ar: "نورا عاطف", status: "active", contract_type: "permanent" },
  { id: 20, code: "EMP-020", full_name_ar: "حسام الدين محمد", status: "active", contract_type: "permanent" },
  { id: 21, code: "EMP-021", full_name_ar: "مي عبد الحميد", status: "active", contract_type: "permanent" },
  { id: 22, code: "EMP-022", full_name_ar: "عمر شريف", status: "active", contract_type: "permanent" },
  { id: 23, code: "EMP-023", full_name_ar: "هدى مصطفى", status: "active", contract_type: "permanent" },
  { id: 24, code: "EMP-024", full_name_ar: "تامر عبد الفتاح", status: "active", contract_type: "permanent" },
  { id: 25, code: "EMP-025", full_name_ar: "أميرة يوسف", status: "active", contract_type: "permanent" },
  { id: 26, code: "EMP-026", full_name_ar: "مؤمن السيد", status: "active", contract_type: "permanent" },
  { id: 27, code: "EMP-027", full_name_ar: "سلمى أنور", status: "active", contract_type: "permanent" },
  { id: 28, code: "EMP-028", full_name_ar: "إسلام طارق", status: "active", contract_type: "permanent" },
  { id: 29, code: "EMP-029", full_name_ar: "بسمة حمدي", status: "active", contract_type: "permanent" },
  { id: 30, code: "EMP-030", full_name_ar: "مازن فؤاد", status: "active", contract_type: "permanent" },
];

/** معاينة قرار العلاوة: ١٢ صفًا و٣ مستبعدين — نفس شكل رد الخادم. */
const PREVIEW = {
  contract_type: "permanent",
  effective_date: "2026-12-01",
  count: 9,
  appliable: 9,
  blocked: 3,
  total: 12,
  rows: [
    { employee: 1, code: "EMP-001", name: "أحمد محمود السيد", contract_type: "permanent", grade: "الدرجة الأولى", position: "مدير مالي", branch: "الفرع الرئيسي", previous_salary: "18000.00", increase: "500.00", new_salary: "18500.00" },
    { employee: 2, code: "EMP-002", name: "منى إبراهيم عبد الله", contract_type: "permanent", grade: "الدرجة الثانية", position: "محاسب أول", branch: "الفرع الرئيسي", previous_salary: "14000.00", increase: "500.00", new_salary: "14500.00" },
    { employee: 4, code: "EMP-004", name: "سارة عادل مرسي", contract_type: "permanent", grade: "الدرجة الثانية", position: "محاسب", branch: "فرع طنطا", previous_salary: "11500.00", increase: "500.00", new_salary: "12000.00" },
    { employee: 6, code: "EMP-006", name: "هالة سمير فؤاد", contract_type: "permanent", grade: "الدرجة الثالثة", position: "مراجع داخلي", branch: "الفرع الرئيسي", previous_salary: "9800.00", increase: "500.00", new_salary: "10300.00" },
    { employee: 7, code: "EMP-007", name: "خالد عبد العزيز", contract_type: "permanent", grade: "الدرجة الثالثة", position: "أمين مخزن", branch: "فرع المنصورة", previous_salary: "7600.00", increase: "500.00", new_salary: "8100.00" },
    { employee: 8, code: "EMP-008", name: "نادية فتحي محمود", contract_type: "permanent", grade: "الدرجة الرابعة", position: "موظف شؤون عاملين", branch: "الفرع الرئيسي", previous_salary: "6900.00", increase: "500.00", new_salary: "7400.00" },
    { employee: 9, code: "EMP-009", name: "يوسف صبري علي", contract_type: "permanent", grade: "الدرجة الرابعة", position: "فني صيانة", branch: "فرع طنطا", previous_salary: "6300.00", increase: "500.00", new_salary: "6800.00" },
    { employee: 10, code: "EMP-010", name: "مصطفى كامل حسن", contract_type: "permanent", grade: "الدرجة الخامسة", position: "عامل إنتاج", branch: "فرع المنصورة", previous_salary: "5600.00", increase: "500.00", new_salary: "6100.00" },
    { employee: 11, code: "EMP-011", name: "إيمان رضا سليمان", contract_type: "permanent", grade: "الدرجة الخامسة", position: "سكرتيرة تنفيذية", branch: "الفرع الرئيسي", previous_salary: "5400.00", increase: "500.00", new_salary: "5900.00" },
  ],
  totals: { previous: "84700.00", increase: "4500.00", new: "89200.00" },
  blockers: [
    { employee: 3, code: "EMP-003", name: "طارق فتحي حسن", message: "له تغيير راتب بسريان لاحق أو مساوٍ لشهر القرار؛ سيُستثنى من هذا التطبيق ولا تُمس رواتبه." },
    { employee: 5, code: "EMP-005", name: "محمود عبد الرحمن", message: "له تغيير راتب بسريان لاحق أو مساوٍ لشهر القرار؛ سيُستثنى من هذا التطبيق ولا تُمس رواتبه." },
    { employee: 12, code: "EMP-012", name: "عمرو حسام الدين", message: "له تغيير راتب بسريان لاحق أو مساوٍ لشهر القرار؛ سيُستثنى من هذا التطبيق ولا تُمس رواتبه." },
  ],
};

/** بنود مرتب تجريبية: استحقاقات واستقطاعات + النظامية. */
const COMPONENTS = [
  { id: 1, code: "INC-PROD", name_ar: "حافز إنتاج", kind: "earning", method: "percent_basic", base: "basic", default_value: "5", affects_taxable_base: true, affects_insurance_base: false, is_recurring: false, is_active: true, used_in_bonus_runs: false, expense_account: 1, payable_account: 2 },
  { id: 2, code: "INC-EID", name_ar: "مكافأة عيد", kind: "earning", method: "fixed", base: "basic", default_value: "1000", affects_taxable_base: true, affects_insurance_base: false, is_recurring: false, is_active: true, used_in_bonus_runs: false, expense_account: 1, payable_account: 2 },
  { id: 3, code: "INC-TRANS", name_ar: "بدل مواصلات", kind: "earning", method: "fixed", base: "basic", default_value: "750", affects_taxable_base: false, affects_insurance_base: false, is_recurring: true, is_active: true, used_in_bonus_runs: false, expense_account: 1, payable_account: 2 },
  { id: 4, code: "DED-LATE", name_ar: "استقطاع تأخير", kind: "deduction", method: "per_hour", base: "basic", default_value: "0", affects_taxable_base: false, affects_insurance_base: false, is_recurring: false, is_active: true, used_in_bonus_runs: false, expense_account: 1, payable_account: 2 },
  { id: 5, code: "DED-PEN", name_ar: "جزاء إداري", kind: "deduction", method: "fixed", base: "basic", default_value: "0", affects_taxable_base: false, affects_insurance_base: false, is_recurring: false, is_active: true, used_in_bonus_runs: false, expense_account: 1, payable_account: 2 },
  { id: 6, code: "SYS-INS", name_ar: "تأمينات الموظف", kind: "deduction", method: "employee_insurance", base: "insurance_wage", default_value: "0", affects_taxable_base: false, affects_insurance_base: false, is_recurring: false, is_active: true, used_in_bonus_runs: false, expense_account: 1, payable_account: 2 },
  { id: 8, code: "INC-OLD", name_ar: "بدل سكن قديم", kind: "earning", method: "fixed", base: "basic", default_value: "1000", affects_taxable_base: false, affects_insurance_base: false, is_recurring: true, is_active: true, used_in_bonus_runs: false, expense_account: 1, payable_account: 2 },
  { id: 7, code: "INC-SEP", name_ar: "حافز إنتاج — كشف منفصل", kind: "earning", method: "fixed", base: "basic", default_value: "500", affects_taxable_base: false, affects_insurance_base: false, is_recurring: false, is_active: true, used_in_bonus_runs: false, expense_account: 1, payable_account: 2, payout_mode: "separate", affects_taxable_base: true },
];

const TREASURY_ACCOUNTS = [
  { id: 1, name: "الصندوق — الفرع الرئيسي" },
  { id: 2, name: "بنك مصر — حساب جاري" },
];

const APPLIED_SEPARATE = {
  id: 21,
  component: 7,
  component_name: "حافز إنتاج — كشف منفصل",
  component_kind: "earning",
  payout_mode: "separate",
  status: "applied",
  period_label: "12/2026",
  mode: "once",
  applied_count: 7,
  total_amount: "3705.00",
  tax_amount: "705.50",
  net_amount: "2999.50",
  skipped: [
    { employee: 3, code: "EMP-003", name: "طارق فتحي حسن", reason: "له كشف منفصل لنفس البند في هذا الشهر؛ لا يُصرف مرتين." },
    { employee: 5, code: "EMP-005", name: "محمود عبد الرحمن", reason: "عقده محدد المدة انتهى قبل أول الشهر." },
  ],
  created_by_name: "أحمد",
};

const APPLICATIONS = [
  { id: 11, component: 1, component_name: "حافز إنتاج", component_kind: "earning", period_label: "2026-11", mode: "once", applied_count: 38, total_amount: "18240.00", skipped: [], created_by_name: "أحمد", created_at: "2026-11-02T10:00:00Z" },
  { id: 12, component: 5, component_name: "جزاء إداري", component_kind: "deduction", period_label: "2026-11", mode: "once", applied_count: 3, total_amount: "1500.00", skipped: [], created_by_name: "أحمد", created_at: "2026-11-20T09:00:00Z" },
  { id: 22, component: 7, component_name: "حافز إنتاج — كشف منفصل", component_kind: "earning", payout_mode: "separate", status: "applied", period_label: "2026-12", mode: "once", applied_count: 7, total_amount: "3705.00", tax_amount: "705.50", net_amount: "2999.50", skipped: [{}, {}], created_by_name: "أحمد", created_at: "2026-12-24T10:00:00Z" },
  { id: 23, component: 7, component_name: "حافز إنتاج — كشف منفصل", component_kind: "earning", payout_mode: "separate", status: "paid", period_label: "2026-11", mode: "once", applied_count: 6, total_amount: "3000.00", tax_amount: "600.00", net_amount: "2400.00", skipped: [], created_by_name: "أحمد", created_at: "2026-11-20T10:00:00Z" },
];

const COMPONENT_PREVIEW = {
  component: 1,
  component_name: "حافز إنتاج",
  component_kind: "earning",
  period: { year: 2026, month: 12, from: "2026-12-01", to: "2026-12-31", label: "12/2026" },
  rows: [
    { employee: 1, code: "EMP-001", name: "أحمد محمود السيد", grade: "الدرجة الأولى", position: "مدير مالي", branch: "الفرع الرئيسي", basic_salary: "18000.00", amount: "900.00", impact: "900.00" },
    { employee: 2, code: "EMP-002", name: "منى إبراهيم عبد الله", grade: "الدرجة الثانية", position: "محاسب أول", branch: "الفرع الرئيسي", basic_salary: "14000.00", amount: "700.00", impact: "700.00" },
    { employee: 4, code: "EMP-004", name: "سارة عادل مرسي", grade: "الدرجة الثانية", position: "محاسب", branch: "فرع طنطا", basic_salary: "11500.00", amount: "575.00", impact: "575.00" },
    { employee: 6, code: "EMP-006", name: "هالة سمير فؤاد", grade: "الدرجة الثالثة", position: "مراجع داخلي", branch: "الفرع الرئيسي", basic_salary: "9800.00", amount: "490.00", impact: "490.00" },
    { employee: 7, code: "EMP-007", name: "خالد عبد العزيز", grade: "الدرجة الثالثة", position: "أمين مخزن", branch: "فرع المنصورة", basic_salary: "7600.00", amount: "380.00", impact: "380.00" },
    { employee: 8, code: "EMP-008", name: "نادية فتحي محمود", grade: "الدرجة الرابعة", position: "موظف شؤون عاملين", branch: "الفرع الرئيسي", basic_salary: "6900.00", amount: "345.00", impact: "345.00" },
    { employee: 9, code: "EMP-009", name: "يوسف صبري علي", grade: "الدرجة الرابعة", position: "فني صيانة", branch: "فرع طنطا", basic_salary: "6300.00", amount: "315.00", impact: "315.00" },
  ],
  excluded: [
    { employee: 3, code: "EMP-003", name: "طارق فتحي حسن", reason: "له إسناد سارٍ لنفس البند في هذا الشهر؛ لا يُطبَّق مرتين." },
    { employee: 5, code: "EMP-005", name: "محمود عبد الرحمن", reason: "عقده محدد المدة انتهى قبل أول الشهر." },
  ],
  totals: { count: 7, amount: "3705.00", excluded: 2 },
};

/** معاينة البند المنفصل: نفس صفوف المعاينة اللي الكشف هيتحفظ بها، والاستبعاد
 *  بسببه الحقيقي (كشف منفصل سابق لنفس البند) لا بسبب إسناد. */
// ضريبة كل صف **من تشغيل الدالة الحقيقية** `bonus_marginal_tax` على جدول
// ٢٠٢٤ (إعفاء 20,000 وشرائح income_max) — الوعاء = الأساسي في هذا العرض.
// الأرقام مطابقة لمخرَج الدالة بالقرش، لا نسبة مسطّحة.
const SHEET_TAX_BY_EMPLOYEE: Record<number, string> = {
  1: "180.00", // 18,000 → 20.00%
  2: "140.00", // 14,000 → 20.00%
  4: "114.00", // 11,500 → 19.83%
  6: "98.00", // 9,800 → 20.00%
  7: "76.00", // 7,600 → 20.00%
  8: "51.00", // 6,900 → 14.78%
  9: "46.50", // 6,300 → 14.76%
};
const SEPARATE_ROWS = COMPONENT_PREVIEW.rows.map((row) => {
  const amount = Number(row.amount);
  const tax = Number(SHEET_TAX_BY_EMPLOYEE[row.employee] ?? 0);
  return { ...row, tax: tax.toFixed(2), net: (amount - tax).toFixed(2), taxable: row.amount };
});
const SEPARATE_TAX = SEPARATE_ROWS.reduce((sum, row) => sum + Number(row.tax), 0);
const SEPARATE_NET = SEPARATE_ROWS.reduce((sum, row) => sum + Number(row.net), 0);

const COMPONENT_PREVIEW_SEPARATE = {
  ...COMPONENT_PREVIEW,
  component: 7,
  component_name: "حافز إنتاج — كشف منفصل",
  payout_mode: "separate",
  rows: SEPARATE_ROWS,
  totals: {
    ...COMPONENT_PREVIEW.totals,
    tax: SEPARATE_TAX.toFixed(2),
    net: SEPARATE_NET.toFixed(2),
  },
  excluded: [
    { employee: 3, code: "EMP-003", name: "طارق فتحي حسن", reason: "له كشف منفصل لنفس البند في هذا الشهر؛ لا يُصرف مرتين." },
    { employee: 5, code: "EMP-005", name: "محمود عبد الرحمن", reason: "عقده محدد المدة انتهى قبل أول الشهر." },
  ],
};

const ATTENDANCE = [
  { id: 1, employee: 1, employee_name: "أحمد محمود السيد", work_date: "2026-12-14", status: "present", worked_hours: 8, overtime_hours: 2, friday_worked: false, late_minutes: 0, notes: "" },
  { id: 2, employee: 2, employee_name: "منى إبراهيم عبد الله", work_date: "2026-12-14", status: "present", worked_hours: 7.5, overtime_hours: 0, friday_worked: false, late_minutes: 15, notes: "تأخير بسبب المواصلات" },
  { id: 3, employee: 3, employee_name: "طارق فتحي حسن", work_date: "2026-12-14", status: "absent", worked_hours: 0, overtime_hours: 0, friday_worked: false, late_minutes: 0, notes: "" },
  { id: 4, employee: 4, employee_name: "سارة عادل مرسي", work_date: "2026-12-13", status: "leave", worked_hours: 0, overtime_hours: 0, friday_worked: false, late_minutes: 0, notes: "إجازة سنوية" },
  { id: 5, employee: 5, employee_name: "محمود عبد الرحمن", work_date: "2026-12-12", status: "holiday", worked_hours: 0, overtime_hours: 0, friday_worked: false, late_minutes: 0, notes: "" },
  { id: 6, employee: 1, employee_name: "أحمد محمود السيد", work_date: "2026-12-12", status: "unpaid_leave", worked_hours: 0, overtime_hours: 0, friday_worked: false, late_minutes: 0, notes: "بدون راتب" },
  { id: 7, employee: 2, employee_name: "منى إبراهيم عبد الله", work_date: "2026-12-11", status: "present", worked_hours: 8, overtime_hours: 1.5, friday_worked: true, late_minutes: 0, notes: "" },
];

const LEAVE = [
  { id: 11, employee: 2, employee_name: "منى إبراهيم عبد الله", kind: "annual", start_date: "2026-12-20", end_date: "2026-12-24", days: 5, reason: "سفر العائلة", status: "pending" },
  { id: 12, employee: 3, employee_name: "طارق فتحي حسن", kind: "sick", start_date: "2026-12-10", end_date: "2026-12-11", days: 2, reason: "إجازة مرضية بموجب تقرير طبي", status: "approved" },
  { id: 13, employee: 5, employee_name: "محمود عبد الرحمن", kind: "unpaid", start_date: "2026-12-06", end_date: "2026-12-06", days: 1, reason: "ظروف خاصة", status: "rejected" },
  { id: 14, employee: 4, employee_name: "سارة عادل مرسي", kind: "emergency", start_date: "2026-12-28", end_date: "2026-12-28", days: 0.5, reason: "ظرف عائلي", status: "pending" },
];

const LOANS = [
  { id: 21, employee: 1, employee_name: "أحمد محمود السيد", reference: "LN-2026-004", issue_date: "2026-09-01", principal: 24000, installment_count: 12, installment_amount: 2000, outstanding_balance: 14000, status: "active", disbursed_at: "2026-09-01T10:12:00Z" },
  { id: 22, employee: 3, employee_name: "طارق فتحي حسن", reference: "LN-2026-006", issue_date: "2026-11-15", principal: 6000, installment_count: 6, installment_amount: 1000, outstanding_balance: 6000, status: "active", disbursed_at: null },
  { id: 23, employee: 4, employee_name: "سارة عادل مرسي", reference: "LN-2025-018", issue_date: "2025-12-01", principal: 12000, installment_count: 12, installment_amount: 1000, outstanding_balance: 0, status: "settled", disbursed_at: "2025-12-01T09:00:00Z" },
  { id: 24, employee: 5, employee_name: "محمود عبد الرحمن", reference: "LN-2026-002", issue_date: "2026-07-20", principal: 9000, installment_count: 9, installment_amount: 1000, outstanding_balance: 9000, status: "cancelled", disbursed_at: null },
];

const DECISIONS = [
  {
    id: 34, title: "علاوة ديسمبر 2026", increase_type: "fixed", value: "500", scope: "all",
    contract_type: "permanent", effective_year: 2026, effective_month: 12, status: "applied",
    lines: [
      { id: 7, employee_name: "أحمد محمود السيد", previous_salary: "18000.00", new_salary: "18500.00" },
      { id: 8, employee_name: "منى إبراهيم عبد الله", previous_salary: "14000.00", new_salary: "14500.00" },
    ],
    skips: [
      {
        id: 1, code: "EMP-003", name: "طارق فتحي حسن",
        reason: "له تغيير راتب بسريان لاحق أو مساوٍ لشهر القرار؛ لم يُطبَّق عليه حتى لا تُحسب زيادتان في نفس الشهر.",
      },
    ],
  },
  {
    id: 31, title: "زيادة سنوية يناير 2027", increase_type: "percent", value: "10", scope: "all",
    contract_type: "permanent", effective_year: 2027, effective_month: 1, status: "draft",
    lines: [
      { id: 1, employee_name: "أحمد محمود السيد", previous_salary: "18000.00", new_salary: "19800.00" },
      { id: 2, employee_name: "منى إبراهيم عبد الله", previous_salary: "14000.00", new_salary: "15400.00" },
      { id: 3, employee_name: "سارة عادل مرسي", previous_salary: "11500.00", new_salary: "12650.00" },
    ],
  },
  {
    id: 32, title: "زيادة إدارة المبيعات", increase_type: "amount", value: "1500", scope: "department",
    contract_type: "permanent", effective_year: 2026, effective_month: 12, status: "approved",
    lines: [
      { id: 4, employee_name: "طارق فتحي حسن", previous_salary: "12500.00", new_salary: "14000.00" },
      { id: 5, employee_name: "محمود عبد الرحمن", previous_salary: "10500.00", new_salary: "12000.00" },
    ],
  },
  {
    id: 33, title: "تسوية عقود محدد المدة", increase_type: "percent", value: "5", scope: "list",
    contract_type: "fixed", effective_year: 2026, effective_month: 10, status: "applied",
    lines: [{ id: 6, employee_name: "طارق فتحي حسن", previous_salary: "11900.00", new_salary: "12495.00" }],
    skips: [],
  },
];

const CYCLES = [
  { id: 41, period_start: "2026-11-01", period_end: "2026-11-30", payment_date: "2026-11-30", status: "paid", status_display: "تم الصرف" },
  { id: 42, period_start: "2026-12-01", period_end: "2026-12-31", payment_date: "2026-12-31", status: "approved", status_display: "معتمدة" },
  { id: 43, period_start: "2026-10-01", period_end: "2026-10-31", payment_date: "2026-10-31", status: "review", status_display: "تحت المراجعة" },
  { id: 44, period_start: "2027-01-01", period_end: "2027-01-31", payment_date: "2027-01-31", status: "draft", status_display: "مسودة" },
];

const PAYSLIPS = {
  company: { currency: "EGP" },
  payslips: [
    { employee: { id: 1, code: "EMP-001", name: "أحمد محمود السيد", job: "محاسب أول", branch: "الفرع الرئيسي" }, net_value: "14500.00", has_loan: true, loan_remaining_value: "14000.00" },
    { employee: { id: 2, code: "EMP-002", name: "منى إبراهيم عبد الله", job: "مدير مبيعات", branch: "الفرع الرئيسي" }, net_value: "17200.00", has_loan: false, loan_remaining_value: "0.00" },
    { employee: { id: 3, code: "EMP-003", name: "طارق فتحي حسن", job: "فني صيانة", branch: "فرع طنطا" }, net_value: "9800.00", has_loan: false, loan_remaining_value: "0.00" },
  ],
};

const BANK = {
  currency: "EGP",
  count: 2,
  rows: [
    { employee_code: "EMP-001", employee_name: "أحمد محمود السيد", bank_name: "البنك الأهلي المصري", reference: "EG380019000500000000263180002", reference_type: "IBAN", amount_value: "14500.00" },
    { employee_code: "EMP-002", employee_name: "منى إبراهيم عبد الله", bank_name: "بنك مصر", reference: "1000234567890", reference_type: "حساب", amount_value: "17200.00" },
  ],
  problems: [
    { employee_code: "EMP-003", employee_name: "طارق فتحي حسن", reason: "لا يوجد آيبان أو رقم حساب مسجّل" },
  ],
};

const DEPRECIATIONS = [
  { id: 51, asset_code: "AST-0004", asset_name: "سيارة نقل هينو", component_code: null, period_date: "2026-11-30", amount: "4166.67", is_partial: false, journal_number: "JV-2026-0412" },
  { id: 52, asset_code: "AST-0004", asset_name: "سيارة نقل هينو", component_code: null, period_date: "2026-12-31", amount: "4166.67", is_partial: false, journal_number: "JV-2026-0478" },
  { id: 53, asset_code: "AST-0007", asset_name: "خط إنتاج بلاستيك", component_code: "C-2", period_date: "2026-12-31", amount: "1250.00", is_partial: true, journal_number: "JV-2026-0479" },
  { id: 54, asset_code: "AST-0009", asset_name: "مكيف سبليت ٣ طن", component_code: null, period_date: "2026-12-31", amount: "375.00", is_partial: false, journal_number: "JV-2026-0480" },
];

const INVENTORIES = [
  {
    id: 61, document_number: "PC-2026-003", count_date: "2026-12-15", branch_name: "الفرع الرئيسي",
    status: "DRAFT", status_label: "مسودة", found_count: 2, missing_count: 1, moved_count: 1, unresolved_count: 1,
    lines: [
      { id: 611, asset_code: "AST-0004", asset_name: "سيارة نقل هينو", expected_branch_name: "الفرع الرئيسي", expected_location: "الجراج", expected_custodian: "محمود عبد الرحمن", found: true, result: "FOUND", resolved: true, resolution_label: "مطابق" },
      { id: 612, asset_code: "AST-0009", asset_name: "مكيف سبليت ٣ طن", expected_branch_name: "الفرع الرئيسي", expected_location: "الدور الثاني", expected_custodian: "سارة عادل مرسي", found: true, result: "FOUND", resolved: true, resolution_label: "مطابق" },
      { id: 613, asset_code: "AST-0011", asset_name: "لابتوب Dell", expected_branch_name: "الفرع الرئيسي", expected_location: "المكتب", expected_custodian: "منى إبراهيم عبد الله", found: false, result: "MISSING", resolved: false, resolution_label: null },
      { id: 614, asset_code: "AST-0015", asset_name: "طابعة ليزر", expected_branch_name: "الفرع الرئيسي", expected_location: "الاستقبال", expected_custodian: "طارق فتحي حسن", found: false, result: "MOVED", resolved: false, resolution_label: null },
    ],
  },
];

const DEPARTMENTS = [
  { id: 1, code: "DEP-01", name_ar: "المبيعات", is_active: true },
  { id: 2, code: "DEP-02", name_ar: "المخازن", is_active: true },
  { id: 3, code: "DEP-03", name_ar: "الحسابات", is_active: true },
  { id: 4, code: "DEP-04", name_ar: "الصيانة", is_active: false },
];

const GRADES = [
  { id: 11, code: "G-1", name_ar: "الدرجة الأولى", min_salary: "15000.00", max_salary: "25000.00", is_active: true },
  { id: 12, code: "G-2", name_ar: "الدرجة الثانية", min_salary: "9000.00", max_salary: "15000.00", is_active: true },
  { id: 13, code: "G-3", name_ar: "الدرجة الثالثة", min_salary: "6000.00", max_salary: "9000.00", is_active: false },
];

const POSITIONS = [
  { id: 1, code: "P1", name_ar: "محاسب" },
  { id: 2, code: "P2", name_ar: "بائع" },
];

const BRANCHES = [
  { id: 1, name: "الفرع الرئيسي" },
  { id: 2, name: "فرع المحلة" },
];

const RULE_SETS = [
  { id: 71, name: "قواعد مرتبات مصر 2026", country: "EG", effective_from: "2026-01-01", effective_to: null, retirement_age: 60, is_active: true },
  { id: 72, name: "قواعد مرتبات مصر 2025", country: "EG", effective_from: "2025-01-01", effective_to: "2025-12-31", retirement_age: 60, is_active: false },
  { id: 73, name: "قواعد مرتبات السعودية 2026", country: "SA", effective_from: "2026-01-01", effective_to: null, retirement_age: 60, is_active: true },
];

const TREASURY = [
  { id: 1, name: "الخزينة الرئيسية" },
  { id: 2, name: "خزينة فرع طنطا" },
];

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function pick(url: string, init?: RequestInit): unknown {
  if (url.includes("/auth/me/")) return USER;
  if (url.includes("/permissions/me/")) return { roles: ["admin"], permissions: PERMS };
  if (url.includes("/hr/salary-increase-decisions/contract-types/")) {
    return {
      country: "EG",
      contract_types: [
        { code: "permanent", name_ar: "دائم" },
        { code: "fixed", name_ar: "محدد المدة" },
        { code: "temporary", name_ar: "مؤقت" },
        { code: "part_time", name_ar: "دوام جزئي" },
        { code: "other", name_ar: "أخرى", manual: true },
      ],
    };
  }
  if (url.includes("/salary-increase-decisions/preview")) return PREVIEW;
  if (url.includes("/employee-components/apply-preview")) {
    let picked: number | null = null;
    try {
      picked = JSON.parse(String((init?.body as string) ?? "{}")).component ?? null;
    } catch {
      picked = null;
    }
    return Number(picked) === 7 ? COMPONENT_PREVIEW_SEPARATE : COMPONENT_PREVIEW;
  }
  if (url.includes("/employee-components/apply/")) return APPLIED_SEPARATE;
  if (url.includes("/treasury/accounts/")) return TREASURY_ACCOUNTS;
  // تحديث ضريبة الكشف قبل فتح حوار الصرف: الرد الوهمي يحمل تغييرًا على
  // الوعاء التراكمي ليظهر الإشعار على الشاشة قبل «تأكيد الصرف».
  if (url.includes("/refresh-tax")) {
    const applied = APPLICATIONS.find((item) => item.status === "applied" && item.payout_mode === "separate");
    return {
      ...(applied ?? APPLICATIONS[0]),
      tax_amount: "750.00",
      net_amount: "2955.00",
      tax_refresh: { from_tax: "705.50", to_tax: "750.00", from_net: "2999.50", to_net: "2955.00" },
    };
  }
  if (url.includes("/employee-components/applications")) return APPLICATIONS;
  if (url.includes("/hr/payroll-components/tax-exempt-review")) {
    return {
      count: 1,
      components: [{ id: 8, code: "INC-OLD", name_ar: "بدل سكن قديم", is_active: true }],
    };
  }
  if (url.includes("/hr/payroll-components/")) return COMPONENTS;
  if (url.includes("/hr/deduction-rules/")) return [];
  if (url.includes("/apply/")) return DECISIONS[0];
  if (url.includes("/hr/salary-increase-decisions/")) return DECISIONS;
  if (url.includes("/hr/payroll-rule-sets/")) return RULE_SETS;
  if (url.includes("/core/companies/")) return [{ id: 1, name: "شركة النيل للتجارة" }];
  if (url.includes("/hr/tax-tables/")) return [];
  if (url.includes("/hr/departments/")) return DEPARTMENTS;
  if (url.includes("/hr/job-grades/")) return GRADES;
  if (url.includes("/hr/job-positions/")) return POSITIONS;
  if (url.includes("/core/branches/")) return BRANCHES;
  if (url.includes("/hr/attendance/")) return ATTENDANCE;
  if (url.includes("/hr/leave-requests/")) return LEAVE;
  if (url.includes("/hr/employee-loans/")) return LOANS;
  if (url.includes("/hr/employees/")) return EMPLOYEES;
  if (url.includes("/payslips/")) return PAYSLIPS;
  if (url.includes("/bank-file/")) return BANK;
  if (url.includes("/hr/payroll-cycles/")) return CYCLES;
  if (url.includes("/assets/depreciations/")) return DEPRECIATIONS;
  if (url.includes("/assets/physical-inventories/")) return INVENTORIES;
  if (url.includes("/treasury/accounts/")) return TREASURY_ACCOUNTS;
  if (url.includes("/accounting/accounts/"))
    return [
      { id: 1, code: "6200", name_ar: "مصروف المرتبات", kind: "expense", parent: null },
      { id: 2, code: "2150", name_ar: "مستحقات الموظفين", kind: "liability", parent: null },
    ];
  return [];
}

const realFetch = window.fetch.bind(window);
window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
  if (url.includes("/api/")) return json(pick(url, init));
  return realFetch(input, init);
};

localStorage.setItem("erp_token", "preview-token");
localStorage.setItem("erp_user", JSON.stringify(USER));

/** تعبئة الفورم تلقائيًا لالتقاط الشاشة: نوع العقد والقيمة يشغّلان المعاينة،
 *  و?tab=excluded يفتح جدول المستبعدين، و?scope=list يفتح اختيار الأسماء. */
function fillField(needle: string, value: string) {
  const label = Array.from(document.querySelectorAll("label.field")).find((el) =>
    (el.textContent ?? "").includes(needle),
  );
  const select = label?.querySelector("select") as HTMLSelectElement | null;
  const input = label?.querySelector("input") as HTMLInputElement | null;
  const element: HTMLSelectElement | HTMLInputElement | null = select ?? input;
  if (!element || element.value === value) return Boolean(element);
  const proto = select ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, "value")?.set?.call(element, value);
  element.dispatchEvent(new Event(select ? "change" : "input", { bubbles: true }));
  if (!select) element.dispatchEvent(new Event("change", { bubbles: true }));
  return true;
}

function AllowanceRulePreview() {
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    let tries = 0;
    const tick = () => {
      tries += 1;
      const ready = fillField("نوع العقد", "permanent") && fillField("القيمة", "500");
      if (!ready) {
        if (tries < 60) setTimeout(tick, 100);
        return;
      }
      if (params.get("scope") === "list") fillField("النطاق", "list");
      if (params.get("apply") === "standalone") fillField("طريقة التطبيق", "standalone");
    };
    tick();
  }, []);
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("tab") !== "excluded") return;
    let tries = 0;
    const tick = () => {
      tries += 1;
      const button = Array.from(document.querySelectorAll("button")).find((el) =>
        (el.textContent ?? "").startsWith("المستبعدون"),
      ) as HTMLButtonElement | undefined;
      if (!button) {
        if (tries < 80) setTimeout(tick, 100);
        return;
      }
      button.click();
    };
    tick();
  }, []);
  return <SalaryIncreasesPage />;
}

/** تعبئة شاشة «تطبيق بند» لالتقاط الصورة: يختار أول بند ثم تاب المستبعدين لو طُلب. */
function ComponentApplyPreview() {
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    // أزرار التابات لها نفس النص («تطبيق») — نستثنيها حتى نضغط زر الفعل.
    const clickButton = (text: string) =>
      Array.from(document.querySelectorAll("button")).find(
        (el) => (el.textContent ?? "").trim() === text && el.getAttribute("role") !== "tab",
      ) as HTMLButtonElement | undefined;
    let tries = 0;
    const tick = () => {
      tries += 1;
      // حوار الصرف من تاب السجل: نفتح التاب ثم نضغط «صرف» (الزر مش في تاب التطبيق).
      if (params.get("sheetpay") === "1") {
        const logTab = Array.from(document.querySelectorAll("button[role=tab]")).find((el) =>
          (el.textContent ?? "").startsWith("السجل"),
        ) as HTMLButtonElement | undefined;
        if (logTab && logTab.getAttribute("aria-selected") !== "true") {
          logTab.click();
          if (tries < 90) setTimeout(tick, 150);
          return;
        }
        const pay = clickButton("صرف");
        if (pay && !pay.disabled) {
          pay.click();
          return;
        }
        if (tries < 90) setTimeout(tick, 150);
        return;
      }
      const ready = fillField("البند *", params.get("sep") === "1" ? "7" : "1");
      if (!ready) {
        if (tries < 80) setTimeout(tick, 100);
        return;
      }
      // تاب «السجل»: آخر التطبيقات مش قايمة تحت الفورم.
      if (params.get("log") === "1") {
        const logTab = Array.from(document.querySelectorAll("button[role=tab]")).find((el) =>
          (el.textContent ?? "").startsWith("السجل"),
        ) as HTMLButtonElement | undefined;
        if (logTab) { logTab.click(); return; }
        if (tries < 80) setTimeout(tick, 120);
        return;
      }
      // «المستبعدون» بقت سطر يتفتح — نضغطه للصورة.
      if (params.get("expand") === "1") {
        const expander = Array.from(document.querySelectorAll("button.link-toggle")).find((el) =>
          (el.textContent ?? "").includes("اعرض"),
        ) as HTMLButtonElement | undefined;
        if (expander) { expander.click(); return; }
        if (tries < 90) setTimeout(tick, 150);
        return;
      }
      if (params.get("apply") === "1") {
        window.confirm = () => true;
        const apply = clickButton("تطبيق");
        if (apply && !apply.disabled) {
          apply.click();
          // بعد التطبيق: «صرف» يفتح حوار التأكيد (مش بلوك دايم).
          if (params.get("pay") === "1") {
            setTimeout(() => {
              const pay = clickButton("صرف");
              if (pay && !pay.disabled) pay.click();
            }, 700);
          }
          return;
        }
        if (tries < 90) setTimeout(tick, 150);
        return;
      }
      // حوار الصرف: نضغط «صرف» فيُفتح الحوار (مش بلوك دايم في الشاشة).
      if (params.get("pay") === "1") {
        const pay = clickButton("صرف");
        if (pay && !pay.disabled) {
          pay.click();
          return;
        }
        if (tries < 90) setTimeout(tick, 150);
        return;
      }
    };
    tick();
  }, []);
  return <ComponentApplyPage />;
}

/** شاشة البند بنوع «استقطاع» حتى يظهر قسم قواعد التطبيق في الصورة. */
function ComponentFormPreview() {
  useEffect(() => {
    const earning = new URLSearchParams(window.location.search).get("earning") === "1";
    let tries = 0;
    const tick = () => {
      tries += 1;
      if (!fillField("النوع *", earning ? "earning" : "deduction")) {
        if (tries < 80) setTimeout(tick, 100);
        return;
      }
      fillField("الكود *", earning ? "INC-SEP" : "DED-LATE");
      fillField("الاسم *", earning ? "حافز إنتاج — كشف منفصل" : "استقطاع تأخير");
      if (earning) fillField("طريقة الصرف", "separate");
      // ?exempt=1: صورة حالة الإعفاء — الحقل يطلب سندًا قبل الحفظ.
      if (new URLSearchParams(window.location.search).get("exempt") === "1") {
        const box = Array.from(document.querySelectorAll("label.field")).find((el) =>
          (el.textContent ?? "").includes("خاضع لضريبة المرتبات"),
        )?.querySelector("input[type=checkbox]") as HTMLInputElement | null;
        if (box && box.checked) box.click();
      }
    };
    tick();
  }, []);
  return <PayrollComponentFormPage />;
}

/** صورة نتيجة التطبيق: يضغط «تطبيق» على القرار المعتمد ويسمح بالتأكيد،
 *  فالرد الوهمي يحمل من طُبّق عليه ومن استُثني. */
function SalaryIncreasesListPreview() {
  useEffect(() => {
    if (new URLSearchParams(window.location.search).get("apply") !== "1") return;
    window.confirm = () => true;
    let tries = 0;
    const tick = () => {
      tries += 1;
      const button = Array.from(document.querySelectorAll("button")).find(
        (el) => (el.textContent ?? "").trim() === "تطبيق",
      ) as HTMLButtonElement | undefined;
      if (!button) {
        if (tries < 80) setTimeout(tick, 100);
        return;
      }
      button.click();
    };
    tick();
  }, []);
  return <SalaryIncreasesPage />;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <MemoryRouter
      initialEntries={[new URLSearchParams(window.location.search).get("route") ?? "/hr/attendance"]}
    >
      <AuthProvider>
        <PermissionsProvider>
          <main className="content" style={{ maxWidth: "none" }}>
            <Routes>
              <Route path="/hr/attendance" element={<AttendancePage />} />
              <Route path="/hr/leave" element={<LeavePage />} />
              <Route path="/hr/loans" element={<LoansPage />} />
              <Route path="/hr/salary-increases" element={<SalaryIncreasesListPreview />} />
              <Route path="/hr/salary-increases/new" element={<AllowanceRulePreview />} />
              <Route path="/hr/payroll" element={<PayrollPage />} />
              <Route path="/hr/payslips" element={<PayslipsPage />} />
              <Route path="/assets/depreciation" element={<DepreciationPage />} />
              <Route path="/assets/physical-counts" element={<PhysicalCountsPage />} />
              <Route path="/hr/departments" element={<DepartmentsPage />} />
              <Route path="/hr/job-grades" element={<JobGradesPage />} />
              <Route path="/hr/rules" element={<RulesPage />} />
              <Route path="/hr/payroll-components" element={<PayrollComponentsPage />} />
              <Route path="/hr/payroll-components/new" element={<ComponentFormPreview />} />
              <Route path="/hr/payroll-components/assign" element={<ComponentApplyPreview />} />
            </Routes>
          </main>
        </PermissionsProvider>
      </AuthProvider>
    </MemoryRouter>
  </StrictMode>,
);
