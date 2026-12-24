// «الإدارات» و«الدرجات الوظيفية» و«المسميات الوظيفية» كانت ثلاثة بنود
// متفرقة تحت «شؤون الموظفين» في القائمة الجانبية. صارت مجموعة فرعية واحدة
// باسم «الهيكل التنظيمي»: تجميع في القائمة فقط — المسارات والصلاحيات كما هي.
import { describe, expect, it } from "vitest";

import type { MenuItem } from "../api";
import { groupMenus, isMenuVisible } from "../nav";

const menu = (module: string, path: string, label: string): MenuItem =>
  ({ key: path.replace(/\//g, "-"), label_ar: label, path, module }) as MenuItem;

// بنود الموارد البشرية كما يعيدها /api/modules/my-menus/ (backend/hr/module_meta.py).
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
  ["/hr/payroll-components", "بنود المرتب"],
  ["/hr/payslips", "قسائم الرواتب والتحويل البنكي"],
  ["/hr/rules", "قواعد المرتبات والضرائب"],
  ["/hr/insurance", "التأمينات الاجتماعية"],
  ["/hr/tax-settings", "ضريبة المرتبات"],
  ["/hr/settlements", "تسويات الالتزامات"],
  ["/hr/recruitment", "التوظيف"],
  ["/hr/salary-increases", "زيادات الرواتب"],
  ["/hr/end-of-service", "تسويات نهاية الخدمة"],
  ["/hr/bonus-types", "أنواع المكافآت"],
  ["/hr/bonus-runs", "دورات المكافآت"],
  ["/hr/business-trips", "مهمات العمل"],
  ["/hr/annual-ledger", "الكشف السنوي للموظف"],
];

const MENUS: MenuItem[] = HR_PATHS.map(([path, label]) => menu("hr", path, label));

const ORG_PATHS = ["/hr/departments", "/hr/job-grades", "/hr/job-positions"];

function hrGroup() {
  const group = groupMenus(MENUS).find((entry) => entry.key === "hr");
  expect(group).toBeTruthy();
  return group!;
}

describe("مجموعة الهيكل التنظيمي في القائمة الجانبية", () => {
  it("الإدارات والدرجات والمسميات في مجموعة فرعية واحدة باسم «الهيكل التنظيمي»", () => {
    const child = hrGroup().children?.find((entry) => entry.key === "hr-org");
    expect(child).toBeTruthy();
    expect(child?.label).toBe("الهيكل التنظيمي");
    expect(child?.items.map((item) => item.path)).toEqual(ORG_PATHS);
  });

  it("لم تعد أي من الثلاثة بندًا مباشرًا في «شؤون الموظفين»", () => {
    const people = hrGroup().children?.find((entry) => entry.key === "hr-people");
    expect(people?.items.map((item) => item.path)).toEqual([
      "/hr/employees",
      "/hr/annual-ledger",
    ]);
  });

  it("لا يضيع أي بند ولا ينتقل بند آخر إلى مجموعة الهيكل التنظيمي", () => {
    const paths: string[] = [];
    for (const item of hrGroup().items) paths.push(item.path);
    for (const child of hrGroup().children ?? []) {
      for (const item of child.items) paths.push(item.path);
    }
    expect([...paths].sort()).toEqual(HR_PATHS.map(([path]) => path).sort());
    const other = groupMenus(MENUS).find((group) => group.key === "other");
    expect(other?.items ?? []).toEqual([]);
  });

  it("الصلاحية لم تتغير: الثلاثة ما زالوا على hr:view", () => {
    for (const item of MENUS.filter((entry) => ORG_PATHS.includes(entry.path))) {
      expect(isMenuVisible(item, (permission) => permission === "hr:view")).toBe(true);
      expect(isMenuVisible(item, () => false)).toBe(false);
    }
  });
});
