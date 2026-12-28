// «إعدادات المرتبات» — خمس تابات في شاشة واحدة، والبند في قسم «الإعدادات».
import { describe, expect, it } from "vitest";

import type { MenuItem } from "../api";
import { groupMenus } from "../nav";
import { PAYROLL_SETTINGS_TABS, isPayrollSettingsTab } from "../pages/hr/payrollSettingsTabs";

const menu = (module: string, path: string, label: string): MenuItem =>
  ({ key: path.replace(/\//g, "-"), label_ar: label, path, module }) as MenuItem;

const allPaths = (groups: ReturnType<typeof groupMenus>): string[] => {
  const out: string[] = [];
  for (const group of groups) {
    for (const item of group.items) out.push(item.path);
    if (group.children) out.push(...allPaths(group.children));
  }
  return out;
};

const MENUS: MenuItem[] = [
  menu("hr", "/hr/employees", "الموظفون"),
  menu("hr", "/hr/payroll", "دورات المرتبات"),
  menu("hr", "/hr/payroll-settings", "إعدادات المرتبات"),
  menu("hr", "/hr/insurance-settlements", "سداد التأمينات للمصلحة"),
  menu("reports", "/reports/social-insurance", "تقرير التأمينات الاجتماعية"),
  menu("reports", "/reports/payroll-tax", "تقرير ضريبة كسب العمل"),
  menu("accounting", "/accounting/journals", "القيود اليومية"),
  menu("audit", "/audit-log", "سجل التدقيق"),
];

describe("إعدادات المرتبات", () => {
  it("التابات الخمسة بترتيبها المطلوب", () => {
    expect(PAYROLL_SETTINGS_TABS.map((tab) => tab.label)).toEqual([
      "البنود",
      "تطبيق بند",
      "التأمينات",
      "شرائح ضريبة المرتبات",
      "قواعد الحساب والحوافز",
    ]);
  });

  it("مفاتيح التابات فريدة", () => {
    const keys = PAYROLL_SETTINGS_TABS.map((tab) => tab.key);
    expect(new Set(keys).size).toBe(keys.length);
  });

  it("التاب غير المعروف يرجع للتاب الأول بدل شاشة فاضية", () => {
    expect(isPayrollSettingsTab("insurance")).toBe(true);
    expect(isPayrollSettingsTab("rules")).toBe(true);
    expect(isPayrollSettingsTab("nope")).toBe(false);
    expect(isPayrollSettingsTab(null)).toBe(false);
  });

  it("البند تحت «الإعدادات» ومش تحت الموارد البشرية", () => {
    const groups = groupMenus(MENUS);
    const admin = groups.find((group) => group.key === "admin");
    const settings = admin?.children?.find((group) => group.key === "settings");
    const settingsPaths = (settings?.items ?? []).map((item) => item.path);
    expect(settingsPaths).toContain("/hr/payroll-settings");
    const hr = groups.find((group) => group.key === "hr");
    expect(hr ? allPaths([hr]) : []).not.toContain("/hr/payroll-settings");
  });

  it("البند ظاهر مرة واحدة في القائمة", () => {
    const shown = allPaths(groupMenus(MENUS));
    expect(shown.filter((path) => path === "/hr/payroll-settings")).toHaveLength(1);
  });
});
