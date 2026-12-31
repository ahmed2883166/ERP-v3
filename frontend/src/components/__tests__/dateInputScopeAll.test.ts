// حارس شامل: لا خانات تاريخ/وقت خام من المتصفح في أي شاشة أو مكوّن.
//
// المتصفح يرسم الخانة الخام بصيغة لغته (mm/dd/yyyy وhh:mm AM/PM في الإنجليزية)،
// فيرى العميل تاريخًا أمريكيًا داخل واجهة عربية. البدائل الموحّدة:
// DateInput (dd/mm/yyyy) · DateTimeInput (dd/mm/yyyy hh:mm) · TimeInput (24 ساعة).
// هذه المكوّنات الثلاثة وحدها يُسمح لها بالخانة الخام (لزر التقويم المخفي).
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

const ALLOWED = [
  "/src/components/DateInput.tsx",
  "/src/components/DateTimeInput.tsx",
  "/src/components/TimeInput.tsx",
];

const RAW_INPUTS = ['type="date"', 'type="datetime-local"', 'type="time"'];

const offenders: string[] = [];
for (const [key, source] of Object.entries({ ...pageSources, ...componentSources })) {
  const path = absolutePath(key);
  if (path.includes("/__tests__/")) continue;
  if (ALLOWED.some((allowed) => path.endsWith(allowed))) continue;
  const code = stripComments(source);
  const hit = RAW_INPUTS.find((raw) => code.includes(raw));
  if (hit) offenders.push(`${path.replace(/^.*\/src\//, "")} → ${hit}`);
}

describe("كل خانات التاريخ والوقت في البرنامج بمكوّنات موحّدة", () => {
  it("لا يوجد input خام (date · datetime-local · time) في أي شاشة أو مكوّن", () => {
    expect(offenders).toEqual([]);
  });

  it("المكوّنات الثلاثة الموحّدة موجودة وهي وحدها التي تستخدم الخانة الخام", () => {
    for (const allowed of ALLOWED) {
      const entry = Object.entries(componentSources).find(([key]) =>
        absolutePath(key).endsWith(allowed),
      );
      expect(entry, `لم يُقرأ ${allowed}`).toBeTruthy();
    }
    const dateInput = Object.entries(componentSources).find(([key]) =>
      absolutePath(key).endsWith("/src/components/DateInput.tsx"),
    )!;
    expect(stripComments(dateInput[1])).toContain('type="date"');
  });
});
