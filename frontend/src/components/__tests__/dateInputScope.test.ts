// حارس: نطاقات التحويل (البيع والشراء، ثم الموارد البشرية والمرتبات) لا
// تحتوي أي <input type="date">. أي شاشة في هذه النطاقات تستخدم DateInput
// الموحّد (dd/mm/yyyy) — انظر docs/ui-table-standard-ar.md القسم 11. باقي
// الموديولات تُحوَّل بعد تثبيت المكوّن، فلا يشملها هذا الحارس بعد.
import { describe, expect, it } from "vitest";

const pageSources = import.meta.glob("../../pages/**/*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;
const componentSources = import.meta.glob("../../components/*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;
const sources: Record<string, string> = { ...pageSources, ...componentSources };

const SCOPE = [
  "pages/SalesOrders.tsx",
  "pages/SalesReturns.tsx",
  "pages/Quotations.tsx",
  "pages/DeliveryNotes.tsx",
  "pages/CustomerReceipts.tsx",
  "pages/CustomerAdvances.tsx",
  "pages/PriceLists.tsx",
  "pages/Pos.tsx",
  "pages/Adjustments.tsx",
  "pages/PurchaseInvoices.tsx",
  "pages/PurchaseOrders.tsx",
  "pages/PurchaseReturns.tsx",
  "pages/RFQs.tsx",
  "pages/SupplierPayments.tsx",
  "pages/SupplierAdvances.tsx",
  "pages/commercial.tsx",
  "pages/procurement/GoodsReceipts.tsx",
  "pages/procurement/Requisitions.tsx",
  "pages/procurement/LandedCosts.tsx",
  "pages/procurement/ServiceAcceptances.tsx",
  "pages/procurement/SupplierRefunds.tsx",
  "pages/procurement/CustomerRefunds.tsx",
  "components/ListFilters.tsx",
];

// مفاتيح import.meta.glob نسبية لملف الاختبار ("../ListFilters.tsx")، فنحوّلها
// لمسار مطلق ونقارن ذيله بـ src/<النسبي>.
const absolutePath = (key: string) => new URL(key, import.meta.url).pathname;

const sourceOf = (relative: string) => {
  const key = Object.keys(sources).find((path) =>
    absolutePath(path).endsWith(`/src/${relative}`),
  );
  return key ? sources[key] : null;
};

// النطاق الثاني: الموارد البشرية والمرتبات (بعد تحويله في نفس نمط النطاق الأول).
// hr/Recruitment.tsx فيه أيضًا خانة datetime-local للمقابلة — لم تُحوَّل،
// والحارس يقيس خانات التاريخ فقط.
const HR_SCOPE = [
  "pages/hr/Employees.tsx",
  "pages/hr/Attendance.tsx",
  "pages/hr/Leave.tsx",
  "pages/hr/Payroll.tsx",
  "pages/hr/Rules.tsx",
  "pages/hr/Settlements.tsx",
  "pages/hr/Loans.tsx",
  "pages/hr/Recruitment.tsx",
  "pages/hr/EndOfService.tsx",
  "pages/hr/BusinessTrips.tsx",
  "pages/hr/EmployeeFamilyBenefits.tsx",
];

const scopes = [
  { name: "نطاق البيع والشراء: كل خانات التاريخ بمكوّن DateInput", files: SCOPE },
  { name: "نطاق الموارد البشرية والمرتبات: كل خانات التاريخ بمكوّن DateInput", files: HR_SCOPE },
];

describe.each(scopes)("$name", ({ files }) => {
  it.each(files)("%s", (relative) => {
    const source = sourceOf(relative);
    expect(source, `لم يُقرأ ملف ${relative}`).not.toBeNull();
    expect(source).not.toContain('type="date"');
    expect(source).toContain("DateInput");
  });
});
