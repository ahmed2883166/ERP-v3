import { describe, expect, it } from "vitest";

import { isMissingDocumentError } from "../DocumentView";

describe("isMissingDocumentError", () => {
  it("يعتبر 404 العام «مستند مش موجود»", () => {
    expect(isMissingDocumentError("خطأ 404")).toBe(true);
    expect(isMissingDocumentError("Not found.")).toBe(true);
    expect(isMissingDocumentError("No SalesInvoice matches the given query.")).toBe(true);
  });

  it("لا يبتلع رسالة 404 فيها سبب صريح", () => {
    expect(isMissingDocumentError("الفاتورة INV-1 تخص فرع «فرع العبور» — اختر فرعها من فلتر الفرع لعرضها.")).toBe(false);
    expect(isMissingDocumentError("خطأ 500")).toBe(false);
    expect(isMissingDocumentError(null)).toBe(false);
    expect(isMissingDocumentError("")).toBe(false);
  });
});
