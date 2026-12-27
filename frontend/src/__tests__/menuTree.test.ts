// شجرة القائمة كما بناها المستخدم (٢٧/١٢): قاعدتان اتأكدوا من صاحب البرنامج —
// ١) تاب «التقارير» آخر تاب في كل قسم، مش أوله.
// ٢) ستة بنود كانت بره قسمها الصحيح، ومكانها الجديد ثابت.
//
// الاختبار يقرأ سجل الموديولات الحقيقي (backend/*/module_meta.py كما صدّره
// e2e/menus.json) ويمرّره على نفس دالة التجميع اللى الشريط الجانبي بيستخدمها،
// فلو أى بند رجع لمكانه القديم أو تاب التقارير رجع أول القسم، يفشل هنا.
import { describe, expect, it } from "vitest";

import menusJson from "../../e2e/menus.json";
import { groupMenus, type NavGroup } from "../nav";
import type { MenuItem } from "../api";

const MENUS = menusJson as unknown as MenuItem[];

const allGroups = (groups: NavGroup[]): NavGroup[] =>
  groups.flatMap((group) => [group, ...allGroups(group.children ?? [])]);

/** كل مسار مع القسم اللي ظهر فيه (اسم القسم كما يظهر للمستخدم). */
function pathSections(): Map<string, string[]> {
  const found = new Map<string, string[]>();
  const walk = (group: NavGroup, label: string) => {
    for (const item of group.items) {
      found.set(item.path, [...(found.get(item.path) ?? []), label]);
    }
    for (const child of group.children ?? []) walk(child, child.label);
  };
  for (const group of groupMenus(MENUS)) walk(group, group.label);
  return found;
}

describe("شجرة القائمة المعتمدة", () => {
  it("تاب «التقارير» آخر تاب في كل قسم عنده تقارير", () => {
    const offenders: string[] = [];
    for (const group of allGroups(groupMenus(MENUS))) {
      const children = group.children ?? [];
      const index = children.findIndex((child) => child.key.endsWith("-reports"));
      if (index === -1) continue;
      if (index !== children.length - 1) offenders.push(group.key);
    }
    expect(offenders).toEqual([]);
  });

  it("مستندات العملاء والموردين في التشغيل اليومي، ومش في قسم الشركاء", () => {
    const sections = pathSections();
    expect(sections.get("/retail/receipts")).toEqual(["المبيعات"]);
    expect(sections.get("/retail/customer-advances")).toEqual(["المبيعات"]);
    expect(sections.get("/purchasing/payments")).toEqual(["المشتريات"]);
    expect(sections.get("/purchasing/supplier-advances")).toEqual(["المشتريات"]);
    // استرداد نقدي للعملاء: فلوس راجعة للعميل ⇒ المبيعات، جنب مرتجعات المبيعات.
    expect(sections.get("/procurement/customer-refunds")).toEqual(["المبيعات"]);
    // واسترداد من مورد يفضل في المشتريات.
    expect(sections.get("/procurement/supplier-refunds")).toEqual(["المشتريات"]);
  });

  it("إقرار القيمة المضافة في جسم «الضرائب» مش في تاب التقارير", () => {
    const sections = pathSections();
    expect(sections.get("/tax/vat-return")).toEqual(["الضرائب"]);
  });

  it("الإهلاك الشهري في جسم «الأصول الثابتة» مش في تاب التقارير", () => {
    const sections = pathSections();
    expect(sections.get("/assets/depreciation")).toEqual(["الأصول الثابتة"]);
  });

  it("«تقارير الأصول» مسجّلة للتوافق لكن مش ظاهرة في الشريط", () => {
    // البند فاضل في قوائم الشركة (حارس modules/tests.py + الروابط القديمة)،
    // لكن شاشته بقت تابّات جوه سجل الأصول — فلا يتكرر قدام المستخدم.
    const sections = pathSections();
    expect(sections.get("/assets/reports")).toBeUndefined();
    expect(MENUS.some((item) => item.path === "/assets/reports")).toBe(true);
  });

  it("مفيش بند ظاهر في أكتر من قسم", () => {
    const repeated = [...pathSections().entries()].filter(([, where]) => where.length > 1);
    expect(repeated).toEqual([]);
  });
});
