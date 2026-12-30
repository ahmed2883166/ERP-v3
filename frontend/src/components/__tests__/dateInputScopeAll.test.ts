// حارس شامل: لا <input type="date"> في أي شاشة أو مكوّن.
//
// المتصفح يرسم الخانة الخام بصيغة لغته (mm/dd/yyyy في الإنجليزية)، فيرى
// العميل تاريخًا أمريكيًا داخل واجهة عربية. البديل الوحيد هو DateInput
// الموحّد (يعرض dd/mm/yyyy ويُرجع ISO). الحارسان السابقان يغطيان نطاقين
// محدَّدين؛ هذا الحارس يمنع رجوع الخانة الخام في أي ملف جديد.
// التعليقات مستثناة: بعض الملفات تشرح في تعليق لماذا لا تستخدم الخانة الخام.
import { describe, expect, it } from "vitest";

const pageSources = import.meta.glob("../../pages/**/*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;
const componentSources = import.meta.glob("../../components/**/*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

/** يزيل تعليقات JSX و// حتى لا يُحسب ذكر الخانة في شرح. */
function stripComments(source: string): string {
  return source
    .replace(/\{\/\*[\s\S]*?\*\/\}/g, "")
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/(^|\s)\/\/[^\n]*/g, "$1");
}

const absolutePath = (key: string) => new URL(key, import.meta.url).pathname;

const offenders = Object.entries({ ...pageSources, ...componentSources })
  .filter(([key]) => !absolutePath(key).includes("/__tests__/"))
  .filter(([key]) => !absolutePath(key).endsWith("/src/components/DateInput.tsx"))
  .filter(([, source]) => stripComments(source).includes('type="date"'))
  .map(([key]) => absolutePath(key).replace(/^.*\/src\//, ""));

describe("كل خانات التاريخ في البرنامج بمكوّن DateInput", () => {
  it("لا يوجد <input type=\"date\"> خام في أي شاشة أو مكوّن", () => {
    expect(offenders).toEqual([]);
  });

  it("DateInput نفسه هو الوحيد الذي يستخدم الخانة الخام (لزر التقويم)", () => {
    const self = Object.entries(componentSources).find(([key]) =>
      absolutePath(key).endsWith("/src/components/DateInput.tsx"),
    );
    expect(self).toBeTruthy();
    expect(stripComments(self![1])).toContain('type="date"');
  });
});
