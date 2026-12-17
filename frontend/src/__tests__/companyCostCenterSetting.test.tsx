// بند ٨٧ — مراجعة #229: إعداد «إلزام مركز التكلفة على مستندات المصروف»
// موجود في الموديل والـAPI، لكن إعدادًا بلا مفتاح في الشاشة يبقى مطفّيًا للأبد.
// هذا الفحص يضمن أن شاشة إعدادات الشركة تعرضه وتكتبه، وأن وصفه يوضح أن
// الإيقاف لا يمنع الحفظ.
import { describe, expect, it } from "vitest";

const PAGES = import.meta.glob("../pages/**/*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

function source(path: string): string {
  const hit = PAGES[`../pages/${path}`];
  if (!hit) throw new Error(`لم يُقرأ ${path}`);
  return hit;
}

describe("إعداد إلزام مركز التكلفة في شاشة الشركة", () => {
  const src = source("Companies.tsx");

  it("يعرض الحقل بوصفه", () => {
    expect(src).toMatch(/require_cost_center_on_expense/);
    expect(src).toMatch(/إلزام مركز التكلفة على مستندات المصروف/);
  });

  it("يكتب الإعداد عبر الـAPI", () => {
    expect(src).toMatch(
      /apiPatch\(`\/core\/companies\/\$\{current\.id\}\/`, \{ require_cost_center_on_expense: require \}\)/,
    );
  });

  it("يوضح أن الإيقاف لا يمنع الحفظ", () => {
    expect(src).toMatch(/مركز التكلفة اختياري ولا يمنع الحفظ/);
  });
});
