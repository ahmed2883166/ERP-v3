// بحث Ctrl+K للشاشات كان يقرأ بنود المجموعات العليا (`group.items`) وحدها،
// وكل الأقسام الكبيرة صارت مجموعات فرعية، فكانت قائمة الشاشات في البحث
// العام تطلع فاضية. flattenNavItems يضم البنود بأي عمق.
import { describe, expect, it } from "vitest";

import type { MenuItem } from "../api";
import { flattenNavItems, groupMenus, type NavGroup } from "../nav";

const menu = (module: string, path: string, label: string): MenuItem =>
  ({ key: path.replace(/\//g, "-"), label_ar: label, path, module }) as MenuItem;

const MENUS: MenuItem[] = [
  menu("hr", "/hr/employees", "الموظفون"),
  menu("hr", "/hr/departments", "الإدارات"),
  menu("retail", "/retail/invoices", "فواتير المبيعات"),
];

/** نفس ما يبنيه App.tsx لقائمة شاشات البحث العام. */
const screensOf = (groups: NavGroup[]) =>
  flattenNavItems(groups).map((item) => item.path);

describe("شاشات البحث العام Ctrl+K", () => {
  it("تشمل البنود الجوه مجموعات فرعية (كانت تسقط فتظهر القائمة فاضية)", () => {
    const screens = screensOf(groupMenus(MENUS));
    expect(screens).toContain("/hr/employees");
    expect(screens).toContain("/hr/departments");
    expect(screens).toContain("/retail/invoices");
  });

  it("تشمل البنود بأي عمق تحت المجموعات الفرعية", () => {
    const deep = menu("hr", "/hr/deep", "شاشة عميقة");
    const groups: NavGroup[] = [
      {
        key: "g",
        label: "قسم",
        items: [menu("hr", "/hr/top", "شاشة عليا")],
        children: [
          {
            key: "c1",
            label: "فرعية",
            items: [menu("hr", "/hr/child", "شاشة فرعية")],
            children: [{ key: "c2", label: "أعمق", items: [deep] }],
          },
        ],
      },
    ];
    expect(screensOf(groups)).toEqual(["/hr/top", "/hr/child", "/hr/deep"]);
  });

  it("لا تكرر بندًا ولا تضيف بندًا غير معروض", () => {
    const screens = screensOf(groupMenus(MENUS));
    expect(new Set(screens).size).toBe(screens.length);
    expect(screens.sort()).toEqual(MENUS.map((item) => item.path).sort());
  });
});
