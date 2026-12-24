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
];

const EMPLOYEES = [
  { id: 1, code: "EMP-001", full_name_ar: "أحمد محمود السيد", status: "active", contract_type: "permanent" },
  { id: 2, code: "EMP-002", full_name_ar: "منى إبراهيم عبد الله", status: "active", contract_type: "permanent" },
  { id: 3, code: "EMP-003", full_name_ar: "طارق فتحي حسن", status: "active", contract_type: "fixed" },
  { id: 4, code: "EMP-004", full_name_ar: "سارة عادل مرسي", status: "active", contract_type: "permanent" },
  { id: 5, code: "EMP-005", full_name_ar: "محمود عبد الرحمن", status: "active", contract_type: "temporary" },
];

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

function pick(url: string): unknown {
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
  if (url.includes("/treasury/accounts/")) return TREASURY;
  if (url.includes("/accounting/accounts/")) return [];
  return [];
}

const realFetch = window.fetch.bind(window);
window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
  if (url.includes("/api/")) return json(pick(url));
  return realFetch(input, init);
};

localStorage.setItem("erp_token", "preview-token");
localStorage.setItem("erp_user", JSON.stringify(USER));

/** معاينة شاشة قاعدة العلاوة: تختار «بند مستقل» تلقائيًا لصورة الحالة الثانية. */
function AllowanceRulePreview() {
  useEffect(() => {
    if (new URLSearchParams(window.location.search).get("apply") !== "standalone") return;
    let tries = 0;
    const tick = () => {
      tries += 1;
      const labels = Array.from(document.querySelectorAll("label.field"));
      const target = labels.find((label) => (label.textContent ?? "").includes("طريقة التطبيق"));
      const select = target?.querySelector("select") as HTMLSelectElement | null;
      if (!select) {
        if (tries < 40) setTimeout(tick, 100);
        return;
      }
      const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value")?.set;
      setter?.call(select, "standalone");
      select.dispatchEvent(new Event("change", { bubbles: true }));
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
              <Route path="/hr/salary-increases" element={<SalaryIncreasesPage />} />
              <Route path="/hr/salary-increases/new" element={<AllowanceRulePreview />} />
              <Route path="/hr/payroll" element={<PayrollPage />} />
              <Route path="/hr/payslips" element={<PayslipsPage />} />
              <Route path="/assets/depreciation" element={<DepreciationPage />} />
              <Route path="/assets/physical-counts" element={<PhysicalCountsPage />} />
              <Route path="/hr/departments" element={<DepartmentsPage />} />
              <Route path="/hr/job-grades" element={<JobGradesPage />} />
              <Route path="/hr/rules" element={<RulesPage />} />
            </Routes>
          </main>
        </PermissionsProvider>
      </AuthProvider>
    </MemoryRouter>
  </StrictMode>,
);
