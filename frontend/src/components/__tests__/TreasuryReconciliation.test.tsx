// مطابقة الخزينة مع الدليل: رصيد الخزينة التشغيلي ورصيد الدليل جنبًا إلى
// جنب. الفرق الظاهر يظهر بتحذير عربي واضح، والفرق الصفري بلا تحذير ولا
// زحمة بصرية. الأرقام تأتي من الخادم كما هي.
import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { TreasuryReconciliation } from "../TreasuryReconciliation";
import type { TreasuryReconRow } from "../../api";

function row(overrides: Partial<TreasuryReconRow> = {}): TreasuryReconRow {
  return {
    treasury_account: 1,
    treasury_accounts: [1],
    name: "الصندوق الرئيسي",
    branch_id: null,
    gl_account_code: "1000",
    opening_balance: "0.00",
    current_balance: "20000.00",
    gl_balance: "20000.00",
    difference: "0.00",
    reconciled: true,
    ...overrides,
  };
}

describe("TreasuryReconciliation — مطابقة الخزينة مع الدليل", () => {
  it("يعرض الرصيدين جنبًا إلى جنب بلا تحذير عندما لا يوجد فرق", () => {
    render(<TreasuryReconciliation rows={[row()]} loading={false} error={null} />);

    expect(screen.getByText("الصندوق الرئيسي")).toBeTruthy();
    expect(screen.getByText("1000")).toBeTruthy();
    // الرصيدان متساويان: يظهر الرقم مرتين (تشغيلي + دليل) والفرق «—».
    expect(screen.getAllByText("20,000.00")).toHaveLength(2);
    expect(screen.getByText("—")).toBeTruthy();
    expect(screen.queryByText(/يوجد فرق بين رصيد الخزينة/)).toBeNull();
    expect(document.querySelector(".notice-box")).toBeNull();
  });

  it("يعرض تحذيرًا بالعربية والفرق عندما يوجد فرق", () => {
    render(
      <TreasuryReconciliation
        rows={[
          row({
            current_balance: "20000.00",
            gl_balance: "25000.00",
            difference: "-5000.00",
            reconciled: false,
          }),
        ]}
        loading={false}
        error={null}
      />,
    );

    const warning = document.querySelector(".notice-box");
    expect(warning).toBeTruthy();
    expect(warning?.textContent).toContain("يوجد فرق بين رصيد الخزينة ورصيد الدليل");
    expect(warning?.textContent).toContain("قيود يدوية");
    expect(warning?.textContent).toContain("راجع هذه القيود قبل اعتماد الأرصدة");

    expect(screen.getByText("20,000.00")).toBeTruthy();
    expect(screen.getByText("25,000.00")).toBeTruthy();
    expect(screen.getByText("(5,000.00)")).toBeTruthy();
  });

  it("يحذّر مرة واحدة عندما يكون الفرق في بعض الحسابات فقط، ويعرض كل صف", () => {
    render(
      <TreasuryReconciliation
        rows={[
          row(),
          row({
            treasury_account: 2,
            treasury_accounts: [2],
            name: "بنك مصر",
            gl_account_code: "1010",
            current_balance: "8000.00",
            gl_balance: "7500.00",
            difference: "500.00",
            reconciled: false,
          }),
        ]}
        loading={false}
        error={null}
      />,
    );

    expect(document.querySelectorAll(".notice-box")).toHaveLength(1);
    expect(screen.getByText("بنك مصر")).toBeTruthy();
    expect(screen.getByText("500.00")).toBeTruthy();
    expect(screen.getByText("—")).toBeTruthy();
  });

  it("يعرض رسالة عربية بدل الجدول عندما لا توجد خزائن مرتبطة", () => {
    render(<TreasuryReconciliation rows={[]} loading={false} error={null} />);

    expect(screen.getByText("لا توجد خزائن مرتبطة بحسابات دليل بعد.")).toBeTruthy();
    expect(document.querySelector(".notice-box")).toBeNull();
  });
  it("يختصر صف الحساب المجمّع ويضع أسماء الخزائن في tooltip", () => {
    render(
      <TreasuryReconciliation
        rows={[
          row({
            treasury_accounts: [1, 2, 3],
            name: "الصندوق الرئيسي + صندوق الفرع + صندوق المخزن",
            gl_account_code: "1010",
            current_balance: "30000.00",
            gl_balance: "30000.00",
          }),
        ]}
        loading={false}
        error={null}
      />,
    );

    const label = screen.getByText("حساب الدليل 1010 — 3 خزائن");
    expect(label).toBeTruthy();
    expect(label.getAttribute("title")).toBe(
      "الصندوق الرئيسي + صندوق الفرع + صندوق المخزن",
    );
  });

  it("يسمّي عمود الفرق باتجاهه", () => {
    render(<TreasuryReconciliation rows={[row()]} loading={false} error={null} />);
    expect(screen.getByText("الفرق (التشغيلي − الدليل)")).toBeTruthy();
  });
});
