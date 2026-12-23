// حرس معيار الجداول — دفعة B (ديسمبر ٢٠٢٦).
//
// الشاشات المحوّلة على المكوّن الموحّد DataTable لا يجوز أن تعود لتكتب
// <table> بيدها. القائمة أدناه تشمل الصفحات والمكوّنات المكتملة في دفعة B،
// والاستثناءات الجزئية موثقة حتى لا تمنع التحويل في دفعات أخرى.
import { describe, expect, it } from "vitest";

const sources = {
  ...(import.meta.glob("../pages/reports/*.tsx", {
    query: "?raw",
    import: "default",
    eager: true,
  }) as Record<string, string>),
  ...(import.meta.glob("../pages/*.tsx", {
    query: "?raw",
    import: "default",
    eager: true,
  }) as Record<string, string>),
};

const componentSources = import.meta.glob("../components/*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

/** شاشات تحوّلت بالكامل: كل جداولها الآن DataTable. */
const FULLY_CONVERTED = [
  "AnalyticalExpenses.tsx",
  "ComparisonTable.tsx",
  "FxReclassReview.tsx",
  "PatientStatement.tsx",
  "PartnersMovements.tsx",
  "PayrollTax.tsx",
  "PeriodComparison.tsx",
  "PurchasePriceVariance.tsx",
  "Ratios.tsx",
  "StockLedger.tsx",
  "InventoryTurnover.tsx",
  "ProjectProfitability.tsx",
  "SocialInsurance.tsx",
  "TopSuppliers.tsx",
  "WorkingCapital.tsx",
  // core / permissions
  "Adjustments.tsx",
  "ChartOfAccounts.tsx",
  "Companies.tsx",
  "Journals.tsx",
  "Partners.tsx",
  "Roles.tsx",
  "UserPanel.tsx",
  "Users.tsx",
  "FiscalYears.tsx",
];

/** شاشات تحوّل جدولها أو بعضه، وبقي فيها جدول بصفوف أقسام/colSpan مقصود. */
const PARTIALLY_CONVERTED = [
  "DeadStock.tsx",
  "PartnerStatement.tsx",
  "SalesTax.tsx",
];

function sourceOf(name: string): string {
  const key = Object.keys(sources).find((path) => path.endsWith(`/${name}`));
  if (!key) throw new Error(`لم يُقرأ مصدر ${name}`);
  return sources[key];
}

function componentSourceOf(name: string): string {
  const key = Object.keys(componentSources).find((path) => path.endsWith(`/${name}`));
  if (!key) throw new Error(`لم يُقرأ مصدر المكوّن ${name}`);
  return componentSources[key];
}

const CONVERTED_COMPONENTS = [
  "Attachments.tsx",
];

describe("معيار الجداول — دفعة B (محاسبة وشركاء وcore وصلاحيات)", () => {
  it.each(FULLY_CONVERTED)("%s لا تكتب <table> بيدها وتستخدم DataTable", (name) => {
    const text = sourceOf(name);
    expect(text).toMatch(/<DataTable\b/);
    expect(text).not.toMatch(/<table\b/);
    expect(text).not.toMatch(/className="table-wrap"/);
  });

  it.each(PARTIALLY_CONVERTED)("%s تستخدم DataTable في جزء من جداولها", (name) => {
    const text = sourceOf(name);
    expect(text).toMatch(/<DataTable\b/);
  });

  it.each(CONVERTED_COMPONENTS)("المكوّن %s يستخدم DataTable ولا يكتب جدولًا يدويًا", (name) => {
    const text = componentSourceOf(name);
    expect(text).toMatch(/<DataTable\b/);
    expect(text).not.toMatch(/<table\b/);
    expect(text).not.toMatch(/className="table-wrap"/);
    expect(text).toMatch(/tableClassName="[^"]*table--mobile-cards/);
  });
});
