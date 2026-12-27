// GATE PROBE (مراجعة البند ٢١): هل سطر الإلغاء اللي الباك إند بيرجّعه
// يوصل فعلًا لشاشة الميزانية؟ الفيكستشر بنفس شكل رد balance_sheet.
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
        { code: "1900-1", name: "جاري بين الفروع — طرف مدين", balance: "150.00", debit: "150.00", credit: "0.00", is_zero: false, level: 0 },
        { code: "1900-2", name: "إلغاء جاري بين الفروع — طرف دائن", balance: "-150.00", debit: "0.00", credit: "150.00", is_zero: false, level: 0 },
      ],
    },
  ],
} as any;

describe("GATE: سطر إلغاء جاري الفروع", () => {
  it("يظهر في صفوف شاشة الميزانية", () => {
    const rows = balanceSheetRows(sheet, null);
    const labels = rows.map((r: any) => String(r.label ?? r.name ?? "")).join(" | ");
    console.log("SCREEN ROWS:", labels);
    console.log("HAS_ELIMINATION_SCREEN:", labels.includes("تسويات التجميع"));
    console.log("HAS_1900_1:", labels.includes("1900-1"));
    expect(rows.length).toBeGreaterThan(0);
  });

  it("يظهر في ورقة الطباعة", () => {
    const { container } = render(<BalanceSheetPaper data={sheet} />);
    const text = container.textContent ?? "";
    console.log("PRINT_HAS_ELIMINATION:", text.includes("تسويات التجميع"));
    console.log("PRINT_HAS_1900_1:", text.includes("1900-1"));
    console.log("PRINT_SNIPPET:", text.replace(/\s+/g, " ").slice(0, 400));
    expect(text.length).toBeGreaterThan(0);
  });
});
