import { describe, expect, it } from "vitest";
import { suggestMapping } from "../pages/import_export/ImportExport";
import type { ImportColumn, ImportExportEntity } from "../api";

const entity = {
  key: "products",
  label_ar: "المنتجات",
  fields: [
    { key: "name", label_ar: "الاسم", required: true },
    { key: "sku", label_ar: "الكود" },
    { key: "sale_price", label_ar: "سعر البيع" },
  ],
} as unknown as ImportExportEntity;

const col = (index: number, header: string): ImportColumn => ({ index, header } as ImportColumn);

describe("مطابقة أعمدة الاستيراد (بند 55)", () => {
  it("لا يربط أي حقل بعمود بلا عنوان", () => {
    const mapping = suggestMapping(entity, [col(0, ""), col(1, "الاسم"), col(2, "سعر البيع")]);
    expect(Object.values(mapping)).not.toContain(0);
    expect(mapping.name).toBe(1);
    // السعر كان يُسقط لأن العمود الفارغ أخذ مطابقة الاسم وحده
    expect(mapping.sale_price).toBe(2);
  });

  it("عمود واحد لحقل واحد: لا يُكتب نفس الرقم في حقلين", () => {
    const mapping = suggestMapping(entity, [col(0, "الاسم"), col(1, "الاسم")]);
    expect(Object.values(mapping).filter((v) => v === 0)).toHaveLength(1);
  });

  it("يطابق العنوان الجزئي في الاتجاهين", () => {
    const mapping = suggestMapping(entity, [col(3, "سعر البيع شامل الضريبة")]);
    expect(mapping.sale_price).toBe(3);
  });

  it("عنوان فارغ تمامًا لا يُنتج أي مطابقة", () => {
    expect(suggestMapping(entity, [col(0, ""), col(1, "  ")])).toEqual({});
  });
});
