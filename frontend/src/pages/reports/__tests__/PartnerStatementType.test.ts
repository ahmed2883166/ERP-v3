// عمود «النوع» في كشف الحساب: الخادم يرسل نوع الحركة نصًا عربيًا صريحًا
// («فاتورة مبيعات»، «شيك وارد رقم 1001»، «إيصال تحصيل»). كان يمرّ على
// docTypeAr الذي يقرأ أكوادًا إنجليزية، فيرجع «مستند آخر» لكل سطر — فما كانش
// يبان دا فاتورة ولا شيك. الاختبار يثبّت الحالتين: النص العربي يظهر كما هو،
// والكود الإنجليزي (من مسار قديم) يُترجم.
import { describe, expect, it } from "vitest";

import { movementTypeAr } from "../PartnerStatement";

describe("movementTypeAr — نوع حركة كشف الحساب", () => {
  it("يعرض نوع الحركة العربي كما يرسله الخادم", () => {
    expect(movementTypeAr("فاتورة مبيعات")).toBe("فاتورة مبيعات");
    expect(movementTypeAr("شيك وارد رقم 1001")).toBe("شيك وارد رقم 1001");
    expect(movementTypeAr("إيصال تحصيل")).toBe("إيصال تحصيل");
    expect(movementTypeAr("مرتجع مشتريات")).toBe("مرتجع مشتريات");
  });

  it("يترجم الكود الإنجليزي حين يصل من مسار قديم", () => {
    expect(movementTypeAr("SALES_INVOICE")).toBe("فاتورة مبيعات");
    expect(movementTypeAr("CHEQUE")).toBe("شيك");
  });

  it("لا يعرض «مستند آخر» لنوع غير معروف", () => {
    expect(movementTypeAr("حركة تسوية يدوية")).toBe("حركة تسوية يدوية");
  });

  it("يعرض شرطة حين لا يوجد نوع", () => {
    expect(movementTypeAr("")).toBe("—");
    expect(movementTypeAr(null)).toBe("—");
  });
});
