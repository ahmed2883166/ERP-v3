import { describe, expect, it } from "vitest";
import { filterNavGroups, type NavGroup } from "../nav";

// وصف البند في القائمة: سطر صغير تحت الاسم يوضّح وظيفته، والبحث يشمل الوصف.
const groups: NavGroup[] = [
  {
    key: "hr",
    label: "الموارد البشرية",
    items: [
      {
        key: "tax-settings",
        label_ar: "إعدادات ضريبة المرتبات",
        description_ar: "الإعفاء الشخصي وشرائح الضريبة",
        path: "/hr/tax-settings",
        module: "hr",
      },
      {
        key: "insurance",
        label_ar: "إعدادات التأمينات",
        description_ar: "النسب والحد الأدنى والأقصى للأجر التأميني",
        path: "/hr/insurance",
        module: "hr",
      },
      { key: "employees", label_ar: "الموظفون", path: "/hr/employees", module: "hr" },
    ],
  },
];

describe("وصف بنود القائمة", () => {
  it("البحث يوصل للبند من كلمة في وصفه لا في اسمه", () => {
    const result = filterNavGroups(groups, "شرائح");
    expect(result).toHaveLength(1);
    expect(result[0].items.map((item) => item.key)).toEqual(["tax-settings"]);
  });

  it("البحث بالاسم ما زال يعمل، والبند بلا وصف يظهر عادي", () => {
    const result = filterNavGroups(groups, "الموظفون");
    expect(result).toHaveLength(1);
    expect(result[0].items.map((item) => item.key)).toEqual(["employees"]);
    expect(result[0].items[0].description_ar).toBeUndefined();
  });

  it("بلا بحث تُعاد القائمة كما هي بلا فلترة", () => {
    const result = filterNavGroups(groups, "");
    expect(result[0].items).toHaveLength(3);
  });
});
