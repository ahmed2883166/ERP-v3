// بند ٢١: سطر إلغاء جاري الفروع (1900) يجب أن يصل للشاشة والطباعة،
// ويختفي تمامًا حين لا يوجد جاري بين الفروع.
import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { balanceSheetRows } from "../components/statementRows";
import { BalanceSheetPaper } from "../pages/Reports";

const sheet = {
  assets: "150.00",
  liabilities: "150.00",
  equity: "0.00",
  net_income: "0.00",
  total_equity: "0.00",
  difference: "0.00",
  balanced: true,
  inter_branch_clearing: "0.00",
  inter_branch_elimination: "150.00",
  inter_branch_note_ar:
    "جاري بين الفروع (1900) الملغى في التجميع 150.00 — يظهر في ميزانيات الفروع وطرفاه يلغيان بعضهما هنا",
  sections: [
    {
      key: "assets",
      label: "الأصول",
      total: "150.00",
      lines: [{ code: "1100", name: "عملاء", balance: "150.00", debit: "150.00", credit: "0.00", is_zero: false }],
    },
    {
      key: "liabilities",
      label: "الخصوم",
      total: "150.00",
      lines: [{ code: "1900", name: "جاري بين الفروع", balance: "150.00", debit: "0.00", credit: "150.00", is_zero: false }],
    },
    {
      key: "eliminations",
      label: "تسويات التجميع — جاري بين الفروع",
      total: "0.00",
      cost_total: "150.00",
      contra_total: "-150.00",
      net_total: "0.00",
      lines: [
        {
          code: "1900-1",
          name: "جاري بين الفروع — طرف مدين (الفرع المرسل)",
          balance: "150.00",
          debit: "150.00",
          credit: "0.00",
          is_zero: false,
          level: 0,
        },
        {
          code: "1900-2",
          name: "إلغاء جاري بين الفروع — طرف دائن (الفرع المستلم)",
          balance: "-150.00",
          debit: "0.00",
          credit: "150.00",
          is_zero: false,
          level: 0,
        },
      ],
    },
  ],
} as any;

const noClearingSheet = {
  ...sheet,
  inter_branch_elimination: "0.00",
  inter_branch_note_ar: null,
  sections: sheet.sections.filter((section: any) => section.key !== "eliminations"),
} as any;

describe("سطر إلغاء جاري الفروع", () => {
  it("يظهر في صفوف شاشة الميزانية بسطرين وصافي صفر", () => {
    const rows = balanceSheetRows(sheet, null);
    const labels = rows.map((row) => String(row.cells?.[0] ?? ""));
    expect(labels.some((label) => label.includes("تسويات التجميع"))).toBe(true);
    expect(labels.some((label) => label.includes("1900-1"))).toBe(true);
    expect(labels.some((label) => label.includes("1900-2"))).toBe(true);
    expect(labels.some((label) => label.includes("صافي تسويات التجميع"))).toBe(true);
  });

  it("يظهر في ورقة الطباعة مع نص الإفصاح", () => {
    const { container } = render(<BalanceSheetPaper data={sheet} />);
    const text = container.textContent ?? "";
    expect(text).toContain("تسويات التجميع — جاري بين الفروع");
    expect(text).toContain("1900-1");
    expect(text).toContain("1900-2");
    expect(text).toContain("الملغى في التجميع");
  });

  it("لا سطر إلغاء حين لا يوجد جاري بين الفروع", () => {
    const rows = balanceSheetRows(noClearingSheet, null);
    const labels = rows.map((row) => String(row.cells?.[0] ?? ""));
    expect(labels.some((label) => label.includes("تسويات التجميع"))).toBe(false);
    const { container } = render(<BalanceSheetPaper data={noClearingSheet} />);
    expect(container.textContent ?? "").not.toContain("تسويات التجميع");
  });
});
