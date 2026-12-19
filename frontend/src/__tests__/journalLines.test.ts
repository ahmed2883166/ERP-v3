// خانة «البنود» في جدول القيود: طرف القيد بمبلغه الحقيقي.
import { describe, expect, it } from "vitest";
import { journalSideLabel } from "../journalLines";

describe("ملخص طرف القيد", () => {
  it("صف طرفه الأول دائن لا يُكتب «مدين 0.00»", () => {
    const lines = [
      { debit: 0, credit: "300.00" },
      { debit: "300.00", credit: 0 },
    ];
    expect(journalSideLabel(lines)).toBe("مدين 300.00");
  });

  it("قيد طرفه الوحيد دائن يظهر «دائن» بمبلغه", () => {
    expect(journalSideLabel([{ debit: 0, credit: 250 }])).toBe("دائن 250.00");
  });

  it("قيد طرفه الوحيد مدين يظهر «مدين» بمبلغه", () => {
    expect(journalSideLabel([{ debit: "5925.00", credit: 0 }])).toBe("مدين 5,925.00");
  });

  it("قيد بلا مبالغ يعرض «—» لا صفرًا", () => {
    expect(journalSideLabel([])).toBe("—");
    expect(journalSideLabel(undefined)).toBe("—");
    expect(journalSideLabel([{ debit: 0, credit: 0 }])).toBe("—");
  });
});
