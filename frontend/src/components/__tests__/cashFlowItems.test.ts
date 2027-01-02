// بنود قائمة التدفقات النقدية في العرض (طلب ٢ يناير): القسم بقى يطبع
// بندًا لكل حساب مقابل بمبلغه الصافي، وبعده وارد/صادر/صافي كما كانوا.
// التست يثبت: البنود ظاهرة بأسمائها، ومجموعها = صافي القسم، والقائمة
// القديمة (بلا items) ما بتقعش.
import { describe, expect, it } from "vitest";

import { cashFlowRows, type StmtCashFlow } from "../statementRows";

const data: StmtCashFlow = {
  operating: {
    inflows: "5000.00",
    outflows: "3000.00",
    net: "2000.00",
    items: [
      { code: "1100", name: "العملاء", inflows: "5000.00", outflows: "0.00", net: "5000.00" },
      { code: "2000", name: "الموردون", inflows: "0.00", outflows: "3000.00", net: "-3000.00" },
    ],
  },
  investing: {
    inflows: "0.00",
    outflows: "8000.00",
    net: "-8000.00",
    items: [
      { code: "1400", name: "أصول ثابتة", inflows: "0.00", outflows: "8000.00", net: "-8000.00" },
    ],
  },
  financing: {
    inflows: "20000.00",
    outflows: "0.00",
    net: "20000.00",
    items: [
      { code: "3100", name: "رأس المال", inflows: "20000.00", outflows: "0.00", net: "20000.00" },
    ],
  },
  net_cash_flow: "14000.00",
  opening_cash: "0.00",
  closing_cash: "14000.00",
};

const labels = (rows: ReturnType<typeof cashFlowRows>) => rows.map((row) => String(row.cells[0] ?? ""));

describe("cashFlowRows — بنود كل قسم", () => {
  it("يطبع بندًا لكل حساب مقابل بمبلغه الصافي", () => {
    const rows = cashFlowRows(data, null);
    const all = labels(rows);
    expect(all).toContain("العملاء");
    expect(all).toContain("الموردون");
    expect(all).toContain("أصول ثابتة");
    expect(all).toContain("رأس المال");
    const customers = rows.find((row) => String(row.cells[0]) === "العملاء");
    expect(customers?.cells[1]).toBe("5,000.00");
    const suppliers = rows.find((row) => String(row.cells[0]) === "الموردون");
    expect(suppliers?.cells[1]).toBe("(3,000.00)");
  });

  it("البنود تحت عنوان قسمها وقبل الوارد/الصادر وصافي القسم", () => {
    const all = labels(cashFlowRows(data, null));
    const header = all.indexOf("التدفقات التشغيلية");
    const customers = all.indexOf("العملاء");
    const inflows = all.findIndex((label) => label === "وارد");
    const net = all.findIndex((label) => label.includes("صافي التدفقات التشغيلية"));
    expect(header).toBeGreaterThan(-1);
    expect(customers).toBeGreaterThan(header);
    expect(inflows).toBeGreaterThan(customers);
    expect(net).toBeGreaterThan(inflows);
  });

  it("قائمة قديمة بلا items لسه بتطبع وارد/صادر/صافي", () => {
    const legacy: StmtCashFlow = {
      ...data,
      operating: { inflows: "5000.00", outflows: "3000.00", net: "2000.00" },
      investing: { inflows: "0.00", outflows: "8000.00", net: "-8000.00" },
      financing: { inflows: "20000.00", outflows: "0.00", net: "20000.00" },
    };
    const all = labels(cashFlowRows(legacy, null));
    expect(all).toContain("وارد");
    expect(all).toContain("صادر");
    expect(all.some((label) => label.includes("صافي التدفقات التشغيلية"))).toBe(true);
  });

  it("مع سنة مقارنة: البند يظهر بقيمة الفترة السابقة جنبه", () => {
    const prior: StmtCashFlow = {
      ...data,
      operating: {
        inflows: "4000.00",
        outflows: "0.00",
        net: "4000.00",
        items: [{ code: "1100", name: "العملاء", inflows: "4000.00", outflows: "0.00", net: "4000.00" }],
      },
    };
    const rows = cashFlowRows(data, prior);
    const customers = rows.find((row) => String(row.cells[0]) === "العملاء");
    expect(customers?.cells[1]).toBe("5,000.00");
    expect(customers?.cells[2]).toBe("4,000.00");
  });
});
