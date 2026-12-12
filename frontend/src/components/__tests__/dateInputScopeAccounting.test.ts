// حارس: نطاق التحويل الثاني (المحاسبة والضرائب والتقارير والخزينة والبنوك)
// لا يحتوي أي <input type="date">. كل شاشة في هذا النطاق تستخدم DateInput
// الموحّد (dd/mm/yyyy) — انظر docs/ui-table-standard-ar.md القسم 11.
// الحارس الأول (dateInputScope.test.ts) يغطي البيع والشراء فقط.
import { describe, expect, it } from "vitest";

const pageSources = import.meta.glob("../../pages/**/*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

const SCOPE = [
  "pages/accruals/Accruals.tsx",
  "pages/accruals/Prepaid.tsx",
  "pages/accruals/AccrualInstallmentsPanel.tsx",
  "pages/cash_commitments/CashCommitments.tsx",
  "pages/cheques/Cheques.tsx",
  "pages/custody/Custody.tsx",
  "pages/petty_cash/PettyCash.tsx",
  "pages/tax/TaxCodes.tsx",
  "pages/tax/VatReturn.tsx",
  "pages/tax/Withholding.tsx",
  "pages/reports/AnalyticalExpenses.tsx",
  "pages/reports/CashFlow.tsx",
  "pages/reports/GeneralLedger.tsx",
  "pages/reports/PartnerStatement.tsx",
  "pages/reports/PayrollTax.tsx",
  "pages/reports/PurchaseAnalytics.tsx",
  "pages/reports/Ratios.tsx",
  "pages/reports/SalesTax.tsx",
  "pages/reports/SocialInsurance.tsx",
  "pages/reports/Statements.tsx",
  "pages/reports/TrialBalanceComparison.tsx",
  "pages/Reports.tsx",
  "pages/accounting/OpeningEntry.tsx",
  "pages/audit/AuditLog.tsx",
  "pages/currency/Currency.tsx",
  "pages/currency/InvoiceFxRevaluationPanel.tsx",
  "pages/reconciliation/Reconciliation.tsx",
];

// مفاتيح import.meta.glob نسبية لملف الاختبار، فنحوّلها لمسار مطلق ونقارن
// ذيله بـ src/<النسبي>.
const absolutePath = (key: string) => new URL(key, import.meta.url).pathname;

const sourceOf = (relative: string) => {
  const key = Object.keys(pageSources).find((path) =>
    absolutePath(path).endsWith(`/src/${relative}`),
  );
  return key ? pageSources[key] : null;
};

describe("نطاق المحاسبة والضرائب والتقارير: كل خانات التاريخ بمكوّن DateInput", () => {
  it.each(SCOPE)("%s", (relative) => {
    const source = sourceOf(relative);
    expect(source, `لم يُقرأ ملف ${relative}`).not.toBeNull();
    expect(source).not.toContain('type="date"');
    expect(source).toContain("DateInput");
  });
});
