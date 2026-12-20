// حارس: أي شاشة تقرير لازم يكون فيها طباعة.
// الشرط: كل ملف يستخدم ReportToolbar (تولبار التصدير الموحّد)، أو عنوان
// صفحته يبدأ بـ«تقرير/تقارير»، لازم يمرّر onPrint أو يفتح معاينة طباعة
// (PrintPreview / TablePrintPreview). الشاشة اللي تتضاف بعد كده من غير
// طباعة تُفشل الاختبار — فلا ترجع الحكاية تاني.
import { describe, expect, it } from "vitest";

const pageSources = import.meta.glob("../pages/**/*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

const relative = (key: string) => new URL(key, import.meta.url).pathname.split("/src/").pop() ?? key;

// عنوان الصفحة نفسه (PageHeader) هو ما يحدد شاشة التقرير — لا عنوان كارت
// داخلي مثل «تقرير الإغلاق اليومي» في شاشة نقطة البيع التشغيلية.
const isReportScreen = (source: string) =>
  source.includes("ReportToolbar") || /<PageHeader[\s\S]{0,200}?title=\{?"تقارير?/.test(source);

const hasPrint = (source: string) =>
  source.includes("onPrint") || source.includes("PrintPreview") || source.includes("TablePrintPreview");

describe("حارس تغطية الطباعة في شاشات التقارير", () => {
  const reportFiles = Object.entries(pageSources)
    .filter(([, source]) => isReportScreen(source))
    .map(([key, source]) => [relative(key), source] as const);

  it("يلتقط شاشات التقارير (الحارس مش فاضي)", () => {
    expect(reportFiles.length).toBeGreaterThanOrEqual(20);
  });

  it.each(reportFiles)("%s فيها طباعة", (name, source) => {
    expect(hasPrint(source), `${name}: شاشة تقرير بلا طباعة — مرّر onPrint أو استخدم PrintPreview`).toBe(true);
  });
});
