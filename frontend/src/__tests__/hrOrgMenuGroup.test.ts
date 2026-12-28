// تقسيم قسم «الموارد البشرية» في القائمة الجانبية كما حدده أحمد:
// «القواعد» فيها كل ما يُبنى عليه حساب المرتب، و«التأمينات والضرائب» فيها
// التسويات والتقريران، و«المكافآت» فيها دورات المكافآت وحدها.
// تجميع في القائمة فقط: المسارات والصلاحيات كما هي.
import { describe, expect, it } from "vitest";

import type { MenuItem } from "../api";
import { flattenNavItems, groupMenus, isMenuVisible, openKeysForPath } from "../nav";

const menu = (module: string, path: string, label: string): MenuItem =>
  ({ key: path.replace(/\//g, "-"), label_ar: label, path, module }) as MenuItem;

// بنود الموارد البشرية والتقريرين كما يعيدها /api/modules/my-menus/
// (backend/hr/module_meta.py + سجل التقارير).
const HR_PATHS: Array<[string, string]> = [
  ["/hr/employees", "الموظفون"],
  ["/hr/departments", "الإدارات"],
  ["/hr/job-grades", "الدرجات الوظيفية"],
  ["/hr/job-positions", "المسميات الوظيفية"],
  ["/hr/leave-policy", "سياسة الإجازات"],
  ["/hr/attendance", "الحضور"],
  ["/hr/leave", "الإجازات"],
  ["/hr/leave-provision", "مخصص الإجازات"],
  ["/hr/eos-provision", "مخصص نهاية الخدمة"],
  ["/hr/loans", "السلف"],
  ["/hr/payroll", "دورات المرتبات"],
  ["/hr/payroll-components", "تعريف البنود"],
  ["/hr/payroll-components/assign", "تطبيق بند"],
  ["/hr/payslips", "قسائم الرواتب والتحويل البنكي"],
  ["/hr/rules", "قواعد المرتبات والضرائب"],
  ["/hr/insurance", "التأمينات الاجتماعية"],
  ["/hr/tax-settings", "ضريبة المرتبات"],
  ["/hr/settlements", "تسويات الالتزامات"],
  ["/hr/insurance-settlements", "تسويات التأمينات"],
  ["/hr/recruitment", "التوظيف"],
  ["/hr/salary-increases", "زيادات الرواتب"],
  ["/hr/end-of-service", "تسويات نهاية الخدمة"],
  ["/hr/bonus-runs", "دورات المكافآت"],
  ["/hr/business-trips", "مهمات العمل"],
  ["/hr/disciplinary", "الجزاءات والخصومات"],
];

const REPORT_PATHS: Array<[string, string]> = [
  ["/reports/social-insurance", "تقرير التأمينات الاجتماعية"],
  ["/reports/payroll-tax", "تقرير ضريبة المرتبات"],
];

const MENUS: MenuItem[] = [
  ...HR_PATHS.map(([path, label]) => menu("hr", path, label)),
  ...REPORT_PATHS.map(([path, label]) => menu("reports", path, label)),
  // بند التكامل الذي يسكن قسم الموارد البشرية (بصمة الحضور).
  menu("integrations", "/integrations/fingerprint", "بصمة الحضور"),
];

const ORG_PATHS = ["/hr/departments", "/hr/job-grades", "/hr/job-positions"];

function hrGroup() {
  const group = groupMenus(MENUS).find((entry) => entry.key === "hr");
  expect(group).toBeTruthy();
  return group!;
}

function childGroup(key: string) {
  const child = hrGroup().children?.find((entry) => entry.key === key);
  expect(child, `المجموعة ${key} غير موجودة`).toBeTruthy();
  return child!;
}

/** بنود المجموعة الفرعية مرتبة — الترتيب داخل المجموعة يتبع ترتيب الخادم. */
function childPaths(key: string): string[] {
  return childGroup(key).items.map((item) => item.path).sort();
}

/** كل بنود مجموعة (المباشرة وأبناء أبنائها) — للمقارنة بالكامل. */
function allPathsOf(group: { items: MenuItem[]; children?: Array<{ items: MenuItem[] }> }): string[] {
  const out = group.items.map((item) => item.path);
  for (const child of group.children ?? []) out.push(...child.items.map((item) => item.path));
  return out.sort();
}

describe("قسم الموارد البشرية في القائمة الجانبية", () => {
  it("الإدارات والدرجات والمسميات في مجموعة فرعية واحدة باسم «الهيكل التنظيمي»", () => {
    const child = hrGroup().children?.find((entry) => entry.key === "hr-org");
    expect(child?.label).toBe("الهيكل التنظيمي");
    expect(childPaths("hr-org")).toEqual([...ORG_PATHS].sort());
  });

  it("«القواعد»: تعريف البنود وتطبيق بند بندين مباشرين فيها", () => {
    const rules = childGroup("hr-rules");
    // البنود المباشرة (بدون بنود المرتب التي انتقلت للتاب الفرعي)
    // «تعريف البنود» و«تطبيق بند» بندين مباشرين: تاب «بنود المرتب» اتشال.
    expect(rules.items.map((item) => item.path).sort()).toEqual(
      [
        "/hr/rules",
        "/hr/payroll-components",
        "/hr/payroll-components/assign",
        "/hr/loans",
        "/hr/leave-policy",
        "/hr/salary-increases",
        "/hr/disciplinary",
      ].sort(),
    );
    expect(rules.children ?? []).toEqual([]);
  });

  it("«التأمينات والضرائب» فيها التسويات (التعريفان انتقلا لقسم «الإعدادات»)", () => {
    // ٢٨/١٢: «إعدادات التأمينات» و«إعدادات ضريبة المرتبات» إعدادات شركة،
    // مكانها قسم «الإعدادات» — انظر navGroups.test.ts.
    expect(childPaths("hr-insurance-tax")).toEqual(
      ["/hr/insurance-settlements", "/hr/settlements"].sort(),
    );
  });

  // «الكشف السنوي للموظف» بقى نوع طرف في «كشف حساب» الموحّد (٢٧/١٢).
  it("تاب «التقارير» في الموارد البشرية فيه تقاريره الثلاثة", () => {
    const reports = childGroup("hr-reports");
    expect(reports.label).toBe("التقارير");
    expect(allPathsOf(reports)).toEqual(
      ["/hr/payslips", "/reports/payroll-tax", "/reports/social-insurance"].sort(),
    );
  });

  it("«احتساب المكافآت والمرتبات»: احتساب المرتبات والمكافآت ونهاية الخدمة", () => {
    const payroll = childGroup("hr-payroll");
    expect(payroll.label).toBe("احتساب المكافآت والمرتبات");
    expect(payroll.items).toEqual([]);
    expect(payroll.children?.map((child) => child.label)).toEqual([
      "احتساب المرتبات",
      "احتساب المكافآت",
      "نهاية الخدمة",
    ]);
    expect(allPathsOf(payroll)).toEqual(
      ["/hr/payroll", "/hr/bonus-runs", "/hr/end-of-service"].sort(),
    );
    // «العلاوات» قاعدة حساب: في القواعد لا في تاب الاحتساب.
    expect(allPathsOf(payroll)).not.toContain("/hr/salary-increases");
  });

  it("«شؤون الموظفين» و«الحضور والإجازات» بعد سحب ما انتقل", () => {
    expect(childPaths("hr-people")).toEqual(["/hr/employees"]);
    expect(childPaths("hr-attendance")).toEqual(
      ["/hr/attendance", "/hr/leave", "/integrations/fingerprint"].sort(),
    );
  });

  it("«أخرى» بقت للتوظيف ومهمات العمل فقط", () => {
    expect(childPaths("hr-other")).toEqual(["/hr/business-trips", "/hr/recruitment"]);
  });

  it("لا يضيع بند ولا يظهر بند مرتين", () => {
    const shown = flattenNavItems([hrGroup()]).map((item) => item.path);
    // بندا الإعدادات (/hr/insurance و/hr/tax-settings) خارج قسم الموارد
    // البشرية بقرار ٢٨/١٢ — يظهران في «الإعدادات» بلا تكرار.
    const expected = MENUS.map((item) => item.path)
      .filter((path) => path !== "/hr/insurance" && path !== "/hr/tax-settings")
      .sort();
    expect(shown.sort()).toEqual(expected);
    expect(new Set(shown).size).toBe(shown.length);
  });

  it("تقرير ضريبة المرتبات خرج من قسم «الضرائب» إلى «التأمينات والضرائب»", () => {
    const groups = groupMenus(MENUS);
    const finance = groups.find((group) => group.key === "finance");
    const taxes = finance?.children?.find((child) => child.key === "taxes");
    expect(taxes?.items.map((item) => item.path) ?? []).not.toContain("/reports/payroll-tax");
  });

  it("الصلاحية لم تتغير: كل بنود القسم ما زالت على صلاحية موديولها", () => {
    // شاشات المرتبات الثلاث تشترط hr:view_payroll لا hr:view — قاعدة قائمة
    // قبل هذا التقسيم وتبقى كما هي.
    const payrollOnly = ["/hr/payroll", "/hr/payslips", "/hr/rules"];
    for (const item of MENUS) {
      const code = payrollOnly.includes(item.path) ? "hr:view_payroll" : `${item.module}:view`;
      expect(isMenuVisible(item, (permission) => permission === code)).toBe(true);
      expect(isMenuVisible(item, () => false)).toBe(false);
    }
  });
});

describe("فتح القائمة على الصفحة الحالية", () => {
  it("يفتح سلسلة الأقسام حتى الصفحة داخل تاب فرعي من العمق الثالث", () => {
    const groups = groupMenus(MENUS);
    expect(openKeysForPath(groups, "/hr/payslips")).toEqual(["hr", "hr-reports"]);
    expect(openKeysForPath(groups, "/hr/payroll-components")).toEqual(["hr", "hr-rules"]);
    expect(openKeysForPath(groups, "/hr/employees")).toEqual(["hr", "hr-people"]);
    expect(openKeysForPath(groups, "/no/such/screen")).toEqual([]);
  });
});
