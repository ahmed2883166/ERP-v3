// ٢٨/١٢ — قائمة الدخل: المصروفات التشغيلية أربع مجموعات (بيعية · إدارية ·
// الإهلاك · أخرى) بدل بند واحد. الاختبار يثبّت: الترتيب، الطي الافتراضي
// للبنود الفرعية، ظهور سطور الحسابات عند التفصيل، وإعلان الإهلاك غير المربوط.
import { describe, expect, it } from "vitest";

import { incomeStatementRows, type StmtIncomeStatement } from "../statementRows";

const data: StmtIncomeStatement = {
  activity_revenue: "10000.00",
  revenue: "10500.00",
  cogs: "4000.00",
  project_costs: "0.00",
  gross_profit: "6000.00",
  other_revenue: "500.00",
  standard_cost_variance: "0.00",
  stock_difference: "0.00",
  other_expenses: "2500.00",
  selling_expenses: "700.00",
  admin_expenses: "1200.00",
  depreciation_expense: "400.00",
  misc_expenses: "200.00",
  depreciation_mapped: false,
  net_income: "3500.00",
  sections: [
    { key: "activity_revenue", label: "إيراد النشاط", total: "10000.00", lines: [{ code: "4000", name: "مبيعات", balance: "10000.00" }] },
    { key: "cogs", label: "تكلفة البضاعة المباعة", total: "4000.00", lines: [{ code: "5000", name: "تكلفة المبيعات", balance: "4000.00" }] },
    { key: "project_costs", label: "تكاليف مباشرة", total: "0.00", lines: [] },
    { key: "other_revenue", label: "إيرادات أخرى", total: "500.00", lines: [] },
    { key: "standard_cost_variance", label: "فروق التكلفة المعيارية", total: "0.00", lines: [] },
    { key: "stock_difference", label: "فروق المخزون", total: "0.00", lines: [] },
    {
      key: "selling_expenses",
      label: "مصروفات بيعية وتوزيعية",
      total: "700.00",
      lines: [
        { code: "6100", name: "مصروفات النقل والشحن", balance: "600.00" },
        { code: "6110", name: "مصروفات التصدير", balance: "100.00" },
      ],
    },
    {
      key: "admin_expenses",
      label: "مصروفات إدارية وعمومية",
      total: "1200.00",
      lines: [{ code: "6200", name: "مصروفات المرتبات", balance: "1200.00" }],
    },
    {
      key: "depreciation_expense",
      label: "الإهلاك",
      total: "400.00",
      lines: [{ code: "6400", name: "مصروف إهلاك الأصول", balance: "400.00" }],
    },
    {
      key: "misc_expenses",
      label: "مصروفات أخرى",
      total: "200.00",
      lines: [{ code: "6401", name: "خسائر استبعاد", balance: "200.00" }],
    },
  ],
};

// الخلية قد تكون عنصر React لا نصًا، و`includes` على ReactNode بيفشل في tsc
// (TS2339) — نحوّل لنص مرة واحدة هنا بدل كل موضع.
const labels = (detail: boolean) =>
  incomeStatementRows(data, null, { detail }).map((row) => String(row.cells[0] ?? ""));

const indexOf = (list: string[], needle: string) => list.findIndex((label) => label.includes(needle));

describe("incomeStatementRows — المصروفات التشغيلية أربع مجموعات", () => {
  it("يعرض المجموعات الأربع بالترتيب المطلوب قبل الربح التشغيلي", () => {
    const rows = labels(true);
    const selling = indexOf(rows, "مصروفات بيعية وتوزيعية");
    const admin = indexOf(rows, "مصروفات إدارية وعمومية");
    const depreciation = indexOf(rows, "الإهلاك");
    const misc = indexOf(rows, "مصروفات أخرى");
    const operating = indexOf(rows, "الربح التشغيلي");
    expect(selling).toBeGreaterThan(-1);
    expect(selling).toBeLessThan(admin);
    expect(admin).toBeLessThan(depreciation);
    expect(depreciation).toBeLessThan(misc);
    expect(misc).toBeLessThan(operating);
  });

  it("يطوي البنود الفرعية افتراضيًا (مجاميع فقط)", () => {
    const rows = labels(false);
    expect(rows.some((label) => label.includes("6100"))).toBe(false);
    expect(rows.some((label) => label.includes("6200"))).toBe(false);
    expect(rows.some((label) => label.includes("6400 —"))).toBe(false);
    // المجموعات نفسها وإجمالياتها ظاهرة رغم الطي.
    expect(rows.some((label) => label.includes("مصروفات بيعية وتوزيعية"))).toBe(true);
    expect(rows.some((label) => label.includes("إجمالي مصروفات بيعية وتوزيعية"))).toBe(true);
  });

  it("يفتح سطور الحسابات تحت كل مجموعة عند التفصيل", () => {
    const rows = labels(true);
    const selling = indexOf(rows, "مصروفات بيعية وتوزيعية");
    expect(rows[selling + 1]).toContain("6100");
    expect(rows.some((label) => label.includes("6110"))).toBe(true);
    expect(rows.some((label) => label.includes("6200"))).toBe(true);
  });

  it("يعلن الإهلاك غير المربوط بدل إخفائه", () => {
    const rows = labels(false);
    expect(rows.some((label) => label.includes("غير مربوط") && label.includes("6400"))).toBe(true);
    const mapped = incomeStatementRows({ ...data, depreciation_mapped: true }, null, { detail: false });
    expect(mapped.some((row) => String(row.cells[0] ?? "").includes("غير مربوط"))).toBe(false);
  });

  it("الربح التشغيلي = مجمل الربح − إجمالي المصروفات", () => {
    const rows = incomeStatementRows(data, null, { detail: false });
    const operating = rows.find((row) => String(row.cells[0] ?? "").includes("الربح التشغيلي"));
    expect(operating?.cells[1]).toContain("3,500");
  });
});

describe("قائمة الدخل — البنود الأساسية تظهر ولو صفر", () => {
  // عيب ٢ يناير: شركة بلا حركة أو بتصنيف ناقص كانت تطبع «مجمل الربح» و«صافي
  // الربح» فقط، بلا سطر إيراد ولا تكلفة بضاعة. الإيراد والتكلفة يظهران دائمًا.
  it("شركة بلا أي حركة: الإيراد والتكلفة ومجمل الربح وصافي الربح كلهم ظاهرين", () => {
    const empty = {
      revenue: 0,
      cogs: 0,
      gross_profit: 0,
      net_income: 0,
      sections: [
        { key: "activity_revenue", label: "إيراد النشاط", total: "0.00", lines: [] },
        { key: "cogs", label: "تكلفة البضاعة المباعة", total: "0.00", lines: [] },
      ],
    } as never;
    const rows = incomeStatementRows(empty, null);
    const labels = rows.map((row) => String(row.cells[0]));
    expect(labels).toContain("إيراد النشاط");
    expect(labels).toContain("إجمالي إيراد النشاط");
    expect(labels).toContain("تكلفة البضاعة المباعة");
    expect(labels).toContain("إجمالي تكلفة البضاعة المباعة");
    expect(labels).toContain("مجمل الربح");
  });

  it("بند مصروف صفر بلا سطور يظل مخفيًا (لا ضجيج)", () => {
    const empty = {
      revenue: 0,
      cogs: 0,
      gross_profit: 0,
      net_income: 0,
      sections: [
        { key: "activity_revenue", label: "إيراد النشاط", total: "0.00", lines: [] },
        { key: "cogs", label: "تكلفة البضاعة المباعة", total: "0.00", lines: [] },
        { key: "selling_expenses", label: "مصروفات بيعية وتوزيعية", total: "0.00", lines: [] },
      ],
    } as never;
    const labels = incomeStatementRows(empty, null).map((row) => String(row.cells[0]));
    expect(labels).not.toContain("مصروفات بيعية وتوزيعية");
  });

  // نفس الحالة اللي في صورة ٢ يناير: إيراد ١٨٠ وتكلفة بضاعة صفر. القارئ لازم
  // يشوف سطر التكلفة بصفر عشان يفهم ليه مجمل الربح = الإيراد، مش يقرأ رقمين
  // متساويين بلا تفسير.
  it("إيراد ١٨٠ وتكلفة صفر: التكلفة تظهر بإجمالي ٠٫٠٠ ومجمل الربح = الإيراد", () => {
    const zeroCogs = {
      activity_revenue: "180.00",
      revenue: "180.00",
      cogs: "0.00",
      gross_profit: "180.00",
      admin_expenses: "76600.00",
      net_income: "-76420.00",
      sections: [
        { key: "activity_revenue", label: "إيراد النشاط", total: "180.00", lines: [{ code: "4000", name: "المبيعات", balance: "180.00" }] },
        { key: "cogs", label: "تكلفة البضاعة المباعة", total: "0.00", lines: [] },
        { key: "admin_expenses", label: "مصروفات إدارية وعمومية", total: "76600.00", lines: [{ code: "6200", name: "مصروفات المرتبات والأجور", balance: "76600.00" }] },
      ],
    } as never;
    const rows = incomeStatementRows(zeroCogs, null, { detail: true });
    const labels = rows.map((row) => String(row.cells[0]));
    const cellOf = (label: string) => String(rows.find((row) => String(row.cells[0]) === label)?.cells[1] ?? "");

    // قسم التكلفة ظاهر بعنوانه وبإجمالي صفر، ومكانه قبل مجمل الربح.
    expect(labels).toContain("تكلفة البضاعة المباعة");
    expect(labels).toContain("إجمالي تكلفة البضاعة المباعة");
    expect(cellOf("إجمالي تكلفة البضاعة المباعة")).toBe("0.00");
    expect(indexOf(labels, "تكلفة البضاعة المباعة")).toBeLessThan(indexOf(labels, "مجمل الربح"));
    expect(indexOf(labels, "إجمالي تكلفة البضاعة المباعة")).toBeLessThan(indexOf(labels, "مجمل الربح"));

    // الرقمين متساويين — والتكلفة الصفر مطبوعة جانبهم.
    expect(cellOf("إجمالي إيراد النشاط")).toBe("180.00");
    expect(cellOf("مجمل الربح")).toBe("180.00");
  });

  // الحارس الحسابي: لما تكلفة فعلية تبقى موجودة، مجمل الربح لازم يختلف عن
  // الإيراد بمقدارها — فلو التكلفة اتشخطت من العرض أو من الحساب، التست يقع.
  it("بتكلفة فعلية: مجمل الربح = الإيراد − التكلفة، وما يساويش الإيراد", () => {
    const withCogs = {
      activity_revenue: "10000.00",
      revenue: "10000.00",
      cogs: "4000.00",
      gross_profit: "6000.00",
      net_income: "6000.00",
      sections: [
        { key: "activity_revenue", label: "إيراد النشاط", total: "10000.00", lines: [{ code: "4000", name: "المبيعات", balance: "10000.00" }] },
        { key: "cogs", label: "تكلفة البضاعة المباعة", total: "4000.00", lines: [{ code: "5000", name: "تكلفة المبيعات", balance: "4000.00" }] },
      ],
    } as never;
    const rows = incomeStatementRows(withCogs, null, { detail: true });
    const cellOf = (label: string) => String(rows.find((row) => String(row.cells[0]) === label)?.cells[1] ?? "");

    expect(rows.map((row) => String(row.cells[0]))).toContain("5000 — تكلفة المبيعات");
    expect(cellOf("إجمالي تكلفة البضاعة المباعة")).toBe("(4,000.00)");
    expect(cellOf("إجمالي إيراد النشاط")).toBe("10,000.00");
    expect(cellOf("مجمل الربح")).toBe("6,000.00");
    expect(cellOf("مجمل الربح")).not.toBe(cellOf("إجمالي إيراد النشاط"));
  });
});
