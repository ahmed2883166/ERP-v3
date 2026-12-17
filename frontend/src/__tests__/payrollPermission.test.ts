// بند ١٠١ (تقرير ١٦ ديسمبر): دور «مشاهدة فقط» كان يرى بند المرتبات
// ويفتح شاشته، ثم ترد البيانات 403 — لأن الخادم يشترط hr:view_payroll
// والقائمة وحارس المسارات كانا يفحصان hr:view وحدها.
import { describe, expect, it } from "vitest";
import { isMenuVisible, pathNeedsViewPayroll } from "../nav";

const has = (granted: string[]) => (code: string) => granted.includes(code);

const menuItem = (path: string) => ({
  key: path.replace(/\//g, "-"),
  label_ar: "بند",
  path,
  module: "hr",
});

describe("١٠١ — شاشات المرتبات تُحرس بـhr:view_payroll", () => {
  it("يميّز مسارات المرتبات عن بقية مسارات الموارد البشرية", () => {
    for (const p of ["/hr/payroll", "/hr/payroll/new", "/hr/payslips", "/hr/rules", "/hr/rules/new"]) {
      expect(pathNeedsViewPayroll(p), p).toBe(true);
    }
    for (const p of ["/hr/employees", "/hr/attendance", "/hr/leave", "/hr/salary-increases", "/hr/end-of-service"]) {
      expect(pathNeedsViewPayroll(p), p).toBe(false);
    }
  });

  it("viewer (hr:view بلا hr:view_payroll) لا يرى بنود المرتبات", () => {
    const can = has(["hr:view"]);
    expect(isMenuVisible(menuItem("/hr/payroll"), can)).toBe(false);
    expect(isMenuVisible(menuItem("/hr/payslips"), can)).toBe(false);
    expect(isMenuVisible(menuItem("/hr/rules"), can)).toBe(false);
    // بقية الموارد البشرية تبقى ظاهرة له.
    expect(isMenuVisible(menuItem("/hr/employees"), can)).toBe(true);
  });

  it("صاحب hr:view_payroll يرى بنود المرتبات", () => {
    const can = has(["hr:view", "hr:view_payroll"]);
    expect(isMenuVisible(menuItem("/hr/payroll"), can)).toBe(true);
    expect(isMenuVisible(menuItem("/hr/payslips"), can)).toBe(true);
    expect(isMenuVisible(menuItem("/hr/rules"), can)).toBe(true);
  });

  it("الحارس المركزي يطلب hr:view_payroll على مسار المرتبات لا hr:view", () => {
    // نفس التعبير المستخدم في RoutePermissionGate: صلاحية المسار =
    // hr:view_payroll إن كان مسار مرتبات، وإلا `${module}:view`.
    const needed = (path: string, module: string) =>
      pathNeedsViewPayroll(path) ? "hr:view_payroll" : `${module}:view`;
    expect(needed("/hr/payslips", "hr")).toBe("hr:view_payroll");
    expect(needed("/hr/payroll", "hr")).toBe("hr:view_payroll");
    expect(needed("/hr/employees", "hr")).toBe("hr:view");
    // صاحب hr:view وحده لا يمر على مسار المرتبات، وصاحبه يمر.
    expect(has(["hr:view"])(needed("/hr/payslips", "hr"))).toBe(false);
    expect(has(["hr:view", "hr:view_payroll"])(needed("/hr/payslips", "hr"))).toBe(true);
  });
});
