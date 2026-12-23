// حارس تحويل الجداول إلى المكوّن المشترك DataTable (دفعة A — retail).
// الشرط: أي شاشة اتقفلت في الدفعة دي ممنوع ترجع تكتب <table> بإيدها؛
// الجدول الواحد يبقى من DataTable (بحث + رأس ثابت + أرقام متحاذية + بلا
// تمرير أفقي). الشاشة اللي ترجع لطريقتها القديمة تُفشل الاختبار.
import { describe, expect, it } from "vitest";

const pageSources = import.meta.glob("../pages/**/*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

const componentSources = import.meta.glob("../components/*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

const relative = (key: string) => new URL(key, import.meta.url).pathname.split("/src/").pop() ?? key;

/** الشاشات المحوَّلة في دفعة A (retail) — تُزاد مع كل شاشة تُحوَّل. */
const CONVERTED = [
  "pages/Products.tsx",
  "pages/Stock.tsx",
  "pages/Units.tsx",
  "pages/Quotations.tsx",
  "pages/SalesOrders.tsx",
  "pages/SalesReturns.tsx",
  "pages/CustomerReceipts.tsx",
  "pages/CustomerReceiptDetail.tsx",
  "pages/CustomerAdvances.tsx",
  "pages/DeliveryNotes.tsx",
  "pages/Adjustments.tsx",
  "pages/OpeningStock.tsx",
  "pages/Transfers.tsx",
  "pages/StockMovements.tsx",
  "pages/CostLayers.tsx",
  "pages/Batches.tsx",
  "pages/ItemCard.tsx",
  "pages/Invoices.tsx",
];

/** جداول مسموح لها بالبقاء مكتوبة بإيد: شبكات إدخال (خلاياها inputs)
 *  أو صفوف تفاصيل متعددة لكل سجل، وDataTable مكوّن عرض لا نموذج إدخال.
 *  انظر تقرير الدفعة لسبب كل استثناء. */
const ALLOWED_HANDWRITTEN: Record<string, number> = {
  "pages/Products.tsx": 1, // جدول الوحدات البديلة داخل فورم الصنف (inputs)
  "pages/CustomerReceipts.tsx": 1, // جدول تخصيص الإيصال على الفواتير (inputs)
  "pages/CustomerAdvances.tsx": 1, // الجدول الرئيسي: ٣ صفوف لكل دفعة (نموذج رد + اعترافات + تفاصيل)
  "pages/Transfers.tsx": 1, // الجدول الرئيسي: صف استلامات تحت كل تحويل
  "pages/SalesOrders.tsx": 1, // جدول تحويل الأمر لفاتورة (inputs)
  "pages/Invoices.tsx": 2, // شبكة بنود الفاتورة + بلوك إجماليات بلا رأس
  "pages/ItemCard.tsx": 2, // جدول حركة الصنف + جدول الرصيد الشهري (لسه)
};

describe("حارس DataTable — دفعة A", () => {
  const byName = new Map(
    Object.entries(pageSources).map(([key, source]) => [relative(key), source] as const),
  );

  it("كل شاشة في القائمة موجودة فعلًا", () => {
    for (const name of CONVERTED) {
      expect(byName.has(name), `${name}: مش موجود`).toBe(true);
    }
  });

  it.each(CONVERTED)("%s تستخدم DataTable", (name) => {
    const source = byName.get(name) ?? "";
    expect(source).toContain("DataTable");
    expect(source).toContain('from "../components/ui"');
  });

  it.each(CONVERTED)("%s بلا جداول مكتوبة بإيد زيادة", (name) => {
    const source = byName.get(name) ?? "";
    const handWritten = (source.match(/<table\b/g) ?? []).length;
    expect(
      handWritten,
      `${name}: ${handWritten} جدول مكتوب بإيد — حوّله على DataTable أو أضفه لقائمة الاستثناءات بسبب`,
    ).toBeLessThanOrEqual(ALLOWED_HANDWRITTEN[name] ?? 0);
  });
});

// الجدول الموحّد نفسه: الأعمدة الرقمية تحمل .num (محاذاة واحدة وأرقام جدولية)
// وصف الإجماليات يأخذ كلاسات الأعمدة.
describe("DataTable — محاذاة الأرقام", () => {
  const ui = componentSources["../components/ui.tsx"] ?? "";

  it("العمود numeric يضع class num", () => {
    expect(ui).toContain('isNumeric(column) ? "num" : undefined');
  });

  it("الجدول بلا تمرير أفقي: عمود مرن واحد على الأقل", () => {
    expect(ui).toContain("flexibleKey");
  });
});
