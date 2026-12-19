// شاشة قيود اليومية: عمود «المصدر» والفلتر المتعدد ورابط المستند الأصلي.
import { describe, expect, it } from "vitest";
import { sourceDocumentUrl, sourceFilterValue } from "../pages/Journals";

describe("فلتر المصدر المتعدد", () => {
  it("القيد اليدوي يُرسل باسم manual لا كقيمة فارغة", () => {
    // القيمة الفارغة في العنوان تعني «بلا فلتر» في الخادم، فتختفي قيود
    // المصدر اليدوي من النتيجة.
    expect(sourceFilterValue("")).toBe("manual");
    expect(sourceFilterValue("sales_invoice")).toBe("sales_invoice");
  });

  it("اختيار أكثر من نوع يُجمع بفواصل في معامل واحد", () => {
    const selected = ["sales_invoice", "purchase_invoice", "", "payroll_cycle"];
    const query = new URLSearchParams({ source_type: selected.map(sourceFilterValue).join(",") });
    expect(query.get("source_type")).toBe("sales_invoice,purchase_invoice,manual,payroll_cycle");
  });
});

describe("رابط المستند الأصلي", () => {
  it("نوع له مستند ورقم معرّف => رابط صفحة المستند", () => {
    expect(sourceDocumentUrl({ source_document_type: "sales_invoice", source_id: "42" })).toBe(
      "/documents/sales_invoice/42",
    );
  });

  it("قيود بلا مستند (يدوي/مرتبات/إقفال) => لا رابط", () => {
    expect(sourceDocumentUrl({ source_document_type: "", source_id: "" })).toBeNull();
    expect(sourceDocumentUrl({ source_id: "3" })).toBeNull();
    expect(sourceDocumentUrl({ source_document_type: "sales_invoice", source_id: "" })).toBeNull();
  });
});
