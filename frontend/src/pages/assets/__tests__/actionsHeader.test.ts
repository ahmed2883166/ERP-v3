// حرس شاشة سجل الأصول: عمود الإجراءات له عنوان ظاهر.
//
// شكوى ٢٦/١٢/٢٠٢٦: «في شاشة الأصول الثابتة كلمة إجراء مخفية». السبب أن
// عمود key: "actions" في سجل الأصول كان بلا header، فخانة العنوان تُرسم
// فارغة (وفي وضع الكروت على الموبايل تظهر خلية الإجراءات بلا عنوان كذلك)،
// بينما باقي البرنامج يكتب «إجراءات». الاختبار يقرأ المصدر ويمنع رجوعها.
import { describe, expect, it } from "vitest";

const sources = import.meta.glob("../*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

describe("شاشات الأصول: عنوان عمود الإجراءات", () => {
  it("كل عمود إجراءات في شاشات الأصول له عنوان غير فارغ", () => {
    expect(Object.keys(sources).length).toBeGreaterThan(3);
    const offenders: string[] = [];
    for (const [file, text] of Object.entries(sources)) {
      if (file.includes("__tests__")) continue;
      for (const match of text.matchAll(/key:\s*"actions"/g)) {
        const after = text.slice(match.index ?? 0, (match.index ?? 0) + 200);
        const header = after.match(/header:\s*"([^"]*)"/);
        if (!header || header[1].trim() === "") offenders.push(`${file}: ${after.split("\n")[0]}`);
      }
    }
    expect(offenders).toEqual([]);
  });
});
