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
  // إعدادات لا شاشات تشغيلية (٢٨/١٢): مكانها قسم «الإعدادات».
  menu("hr", "/hr/insurance", "إعدادات التأمينات"),
  menu("hr", "/hr/tax-settings", "إعدادات ضريبة المرتبات"),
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

  it("ميزان المراجعة تحت «التقارير» وبصلاحية التقارير فقط", () => {
    const item = MENUS.find((entry) => entry.path === "/accounting/trial-balance");
    expect(item).toBeTruthy();
    const groups = groupMenus(MENUS);
    // ميزان المراجعة مش من القوائم الأربعة، فمكانه «التقارير» (٢٨/١٢).
    const reports = groups.find((entry) => entry.key === "reports");
    expect(reports?.items).toContain(item);
    expect(isMenuVisible(item!, (permission) => permission === "reports:view")).toBe(true);
    expect(isMenuVisible(item!, (permission) => permission === "accounting:view")).toBe(false);
  });

  it("«القوائم المالية» أربعة بنود بس، وكل تقرير تاني في «التقارير»", () => {
    const groups = groupMenus(MENUS);
    const financials = groups.find((entry) => entry.key === "financials");
    expect(financials?.label).toBe("القوائم المالية");
    expect(financials?.items.map((i) => i.path)).toEqual(["/reports/income-statement"]);
    const reports = groups.find((entry) => entry.key === "reports");
    expect(reports?.label).toBe("التقارير");
    expect(reports?.items.map((i) => i.path)).toEqual(["/accounting/trial-balance"]);
    // التسمية المكرّرة اتشالت من السايدبار.
    const labels = groups.map((g) => g.label);
    expect(labels).not.toContain("القوائم المالية والتقارير");
    expect(labels).not.toContain("الشركاء والتقارير");
  });

  it("إعدادات التأمينات وضريبة المرتبات تحت «الإعدادات» لا «الموارد البشرية»", () => {
    const groups = groupMenus(MENUS);
    const admin = groups.find((group) => group.key === "admin");
    const settings = admin?.children?.find((group) => group.key === "settings");
    const settingsPaths = (settings?.items ?? []).map((item) => item.path);
    expect(settingsPaths).toContain("/hr/insurance");
    expect(settingsPaths).toContain("/hr/tax-settings");
    // ومش متكررين تحت الموارد البشرية.
    const hr = groups.find((group) => group.key === "hr");
    const hrPaths = hr ? allPaths([hr]) : [];
    expect(hrPaths).not.toContain("/hr/insurance");
    expect(hrPaths).not.toContain("/hr/tax-settings");
  });

  it("مافيش بند في مكانين", () => {
    const shown = allPaths(groupMenus(MENUS));
    expect(new Set(shown).size).toBe(shown.length);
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

  it("تقارير المخزون بقت في «التقارير» لا في تاب المخازن", () => {
    // قرار أحمد (٢٨/١٢): كل التقارير في بند «التقارير» الواحد، فمافيش تاب
    // تقارير جوه المخازن يحمل نفس البندين (ممنوع بند في مكانين).
    const menus: MenuItem[] = [
      menu("retail", "/retail/invoices", "فواتير المبيعات"),
      menu("retail", "/reports/reorder-suggestions", "مقترحات إعادة الطلب"),
      menu("retail", "/reports/inventory-book-value-reconciliation", "مطابقة قيمة المخزون بالدفتر"),
    ];
    const groups = groupMenus(menus);
    const reports = groups.find((g) => g.key === "reports");
    expect(reports?.items.map((i) => i.path).sort()).toEqual([
      "/reports/inventory-book-value-reconciliation",
      "/reports/reorder-suggestions",
    ]);
    const inventory = groups.find((g) => g.key === "ops")?.children?.find((c) => c.key === "inventory");
    expect(inventory?.items ?? []).toEqual([]);
    expect(inventory?.children ?? []).toEqual([]);
  });

  it("لا يضيع أي بند من القوائم المعروضة", () => {
    const shown = allPaths(groupMenus(MENUS));
    for (const item of MENUS) expect(shown).toContain(item.path);
  });
});
