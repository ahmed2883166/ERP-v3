// بند ٨٧ — المرحلة ١ (تقرير ١٦ ديسمبر): مركز التكلفة على المستندات التشغيلية.
// الخادم يفرض المركز عندما تعمل الشركة بمراكز نشطة، لكن حقلًا في الـAPI بلا
// حقل في الشاشة يعني أن المستخدم لا يستطيع استخدام الميزة. هذا الفحص يضمن
// أن شاشتي المصروف المباشر ومصروف النثريات فيهما الحقل ويُرسَلانه فعلًا.
import { describe, expect, it } from "vitest";

const SOURCES = import.meta.glob("../pages/**/*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

function source(path: string): string {
  const hit = SOURCES[`../pages/${path}`];
  if (!hit) throw new Error(`لم يُقرأ ${path}`);
  return hit;
}

describe("حقل مركز التكلفة في شاشات المصروف", () => {
  it("المصروف المباشر: حقل + تمرير في الطلب", () => {
    const src = source("contracting/Expenses.tsx");
    expect(src).toMatch(/مركز التكلفة/);
    expect(src).toMatch(/costCentersApi\.list/);
    expect(src).toMatch(/cost_center:\s*costCenter\s*\?\s*Number\(costCenter\)\s*:\s*null/);
  });

  it("مصروف صندوق النثريات: حقل + تمرير في الطلب", () => {
    const src = source("petty_cash/PettyCash.tsx");
    expect(src).toMatch(/مركز التكلفة/);
    expect(src).toMatch(/costCentersApi\.list/);
    expect(src).toMatch(/cost_center:\s*costCenter\s*\?\s*Number\(costCenter\)\s*:\s*null/);
  });
});
