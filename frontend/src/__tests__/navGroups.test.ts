// بند ٧/٧: نشاط «استيراد وتصدير» كان بلا تعريف مجموعة في NAV_GROUP_DEFS،
// فبنوده الأربعة تسقط في قسم «أخرى» اليتيم آخر القائمة بدل قسم نشاطها.
// الاختبار يبني القوائم من كل موديولات السجل كما يعيدها /api/modules/my-menus/
// ويرفض أي بند بلا مجموعة مسمّاة.
import { describe, expect, it } from "vitest";

import type { MenuItem } from "../api";
import { groupMenus, isMenuVisible } from "../nav";

const menu = (module: string, path: string, label: string): MenuItem =>
  ({ key: path.replace(/\//g, "-"), label_ar: label, path, module }) as MenuItem;

// القوائم كما يعيدها الخادم للموديولات النشطة (سجل الموديولات).
const MENUS: MenuItem[] = [
  menu("foreigntrade", "/foreigntrade/shipments", "الشحنات"),
  menu("foreigntrade", "/foreigntrade/lcs", "الاعتمادات المستندية"),
  menu("foreigntrade", "/foreigntrade/customs", "البيانات الجمركية"),
  menu("foreigntrade", "/foreigntrade/profitability", "ربحية الشحنات"),
  menu("retail", "/retail/invoices", "فواتير المبيعات"),
  menu("purchasing", "/purchasing/orders", "أوامر الشراء"),
  menu("warehouses", "/warehouses/warehouses", "المخازن"),
  menu("accounting", "/accounting/journals", "القيود اليومية"),
  menu("treasury", "/treasury/accounts", "الخزينة"),
  menu("hr", "/hr/employees", "الموظفون"),
  menu("assets", "/assets/register", "سجل الأصول"),
  menu("contracting", "/contracting/projects", "المشاريع"),
  menu("logistics", "/logistics/trips", "الرحلات"),
  menu("medical", "/medical/patients", "المرضى"),
  menu("services", "/services/contracts", "عقود الخدمة"),
  menu("restaurant", "/restaurant/orders", "طلبات المطعم"),
  menu("partners", "/partners", "الشركاء"),
  menu("reports", "/reports/income-statement", "قائمة الدخل"),
  menu("reports", "/accounting/trial-balance", "ميزان المراجعة"),
  menu("alerts", "/alerts", "مركز التنبيهات"),
  menu("audit", "/audit-log", "سجل التدقيق"),
  menu("backup", "/backup", "النسخ الاحتياطي"),
  menu("import_export", "/import-export", "استيراد وتصدير Excel"),
  menu("modules", "/modules", "إدارة الموديولات"),
  menu("permissions", "/permissions/roles", "الأدوار والصلاحيات"),
];

/** كل بند معروض داخل المجموعات بأي عمق (تابات التقارير بقت في العمق الثاني
 *  والثالث، فالمرور لازم يكون تعاوديًا). */
function allPaths(groups: ReturnType<typeof groupMenus>): string[] {
  const paths: string[] = [];
  const walk = (group: ReturnType<typeof groupMenus>[number]) => {
    for (const item of group.items) paths.push(item.path);
    for (const child of group.children ?? []) walk(child);
  };
  for (const group of groups) walk(group);
  return paths;
}

describe("تجميع القائمة الجانبية", () => {
  it("يخفي خريطة الأدوار عن صاحب صلاحية العرض فقط", () => {
    const rolesMenu = MENUS.find((item) => item.path === "/permissions/roles");
    expect(rolesMenu).toBeTruthy();
    expect(isMenuVisible(rolesMenu!, (permission) => permission === "permissions:view")).toBe(false);
    expect(isMenuVisible(rolesMenu!, (permission) => permission === "permissions:manage")).toBe(true);
  });

  it("ميزان المراجعة تحت القوائم المالية وبصلاحية التقارير فقط", () => {
    const item = MENUS.find((entry) => entry.path === "/accounting/trial-balance");
    expect(item).toBeTruthy();
    const groups = groupMenus(MENUS);
    const group = groups.find((entry) => entry.key === "partners");
    const reports = group?.children?.find((entry) => entry.key === "reports");
    expect(reports?.items).toContain(item);
    expect(isMenuVisible(item!, (permission) => permission === "reports:view")).toBe(true);
    expect(isMenuVisible(item!, (permission) => permission === "accounting:view")).toBe(false);
  });

  it("لا يترك أي بند نشط في قسم «أخرى»", () => {
    const groups = groupMenus(MENUS);
    const other = groups.find((g) => g.key === "other");
    expect(other?.items ?? []).toEqual([]);
  });

  it("بنود الاستيراد والتصدير تحت قسم نشاطها لا آخر القائمة", () => {
    const groups = groupMenus(MENUS);
    const ops = groups.find((g) => g.key === "ops");
    const child = ops?.children?.find((c) => c.key === "foreigntrade");
    expect(child).toBeTruthy();
    expect(child?.label).toBe("الاستيراد والتصدير");
    expect(child?.items.map((i) => i.path)).toEqual([
      "/foreigntrade/shipments",
      "/foreigntrade/lcs",
      "/foreigntrade/customs",
    ]);
    // ربحية الشحنات تقرير: بقت في تاب «التقارير» جوه القسم نفسه.
    const reportsTab = child?.children?.find((c) => c.key === "foreigntrade-reports");
    expect(reportsTab?.label).toBe("التقارير");
    expect(reportsTab?.items.map((i) => i.path)).toEqual(["/foreigntrade/profitability"]);
  });

  it("تقارير المخزون اللي كانت بلا شاشة تحت تاب «التقارير» في المخازن", () => {
    // مقترحات إعادة الطلب ومطابقة قيمة المخزون بالدفتر كانوا API بلا شاشة
    // (٢٧/١٢). الشاشتين اتعملوا، والمكان اللي بيتفتحوا منه هو تاب «التقارير»
    // جوه قسم المخازن — مش قسم «أخرى» ولا القوائم المالية المركزية.
    const menus: MenuItem[] = [
      menu("retail", "/retail/invoices", "فواتير المبيعات"),
      menu("retail", "/reports/reorder-suggestions", "مقترحات إعادة الطلب"),
      menu("retail", "/reports/inventory-book-value-reconciliation", "مطابقة قيمة المخزون بالدفتر"),
    ];
    const groups = groupMenus(menus);
    const inventory = groups.find((g) => g.key === "ops")?.children?.find((c) => c.key === "inventory");
    expect(inventory).toBeTruthy();
    const reportsTab = inventory?.children?.find((c) => c.key === "inventory-reports");
    expect(reportsTab?.label).toBe("التقارير");
    expect(reportsTab?.items.map((i) => i.path).sort()).toEqual([
      "/reports/inventory-book-value-reconciliation",
      "/reports/reorder-suggestions",
    ]);
    // ومش بنود سايبة جوه المخازن نفسه.
    expect(inventory?.items ?? []).toEqual([]);
  });

  it("لا يضيع أي بند من القوائم المعروضة", () => {
    const shown = allPaths(groupMenus(MENUS));
    for (const item of MENUS) expect(shown).toContain(item.path);
  });
});
