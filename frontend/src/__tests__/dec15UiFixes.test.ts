import { describe, expect, it } from "vitest";
import { createPermsFor, isCreatePath, CREATE_MODULE_BY_SEGMENT } from "../createPerm";
import { humanizeError } from "../errors";
import { normalizeQuantity } from "../pages/posCart";

// كل مسارات «+ جديد» الموجودة في الشاشات (83 رابطًا في 77 ملفًا).
const CREATE_PATHS = [
  "/retail/products/new", "/retail/invoices/new", "/retail/pos/new", "/retail/stock-counts/new",
  "/retail/returns/new", "/retail/receipts/new", "/retail/quotations/new", "/retail/orders/new",
  "/retail/transfers/new", "/retail/adjustments/new", "/retail/delivery-notes/new",
  "/retail/customer-advances/new", "/retail/nrv-assessments/new", "/retail/opening-stock/new",
  "/purchasing/orders/new", "/purchasing/invoices/new", "/purchasing/returns/new",
  "/purchasing/payments/new", "/purchasing/supplier-advances/new", "/purchasing/rfqs/new",
  "/purchasing/goods-receipts/new", "/purchasing/branch-policies/new",
  "/procurement/requisitions/new", "/procurement/landed-costs/new",
  "/procurement/customer-refunds/new", "/procurement/supplier-refunds/new",
  "/procurement/service-acceptances/new",
  "/price-lists/new", "/accounting/journals/new", "/cost-centers/new", "/currency/new",
  "/tax/vat-return/new", "/tax/tax-codes/new", "/integrations/zakat/new",
  "/petty_cash/new", "/cash_commitments/new", "/warehouses/warehouses/new",
  "/warehouses/transfers/new", "/approvals/requests/new", "/assets/register/new",
  "/assets/movements/new", "/assets/physical-counts/new", "/assets/insurance-claims/new",
  "/hr/employees/new", "/hr/departments/new", "/hr/job-grades/new", "/hr/job-positions/new",
  "/hr/attendance/new", "/hr/leave/new", "/hr/payroll/new", "/hr/payroll-components/new",
  "/hr/rules/new", "/hr/settlements/new", "/hr/loans/new", "/hr/recruitment/new",
  "/hr/salary-increases/new", "/hr/end-of-service/new", "/hr/bonus-runs/new",
  "/hr/business-trips/new",
  "/treasury/accounts/new", "/treasury/movements/new", "/treasury/transfers/new", "/treasury/fx/new",
  "/reconciliation/new", "/cheques/new", "/custody/new", "/accruals/new", "/prepaid/new",
  "/services/contracts/new", "/services/orders/new", "/logistics/waybills/new",
  "/logistics/owner-settlements/new", "/medical/patients/new", "/medical/appointments/new",
  "/medical/visits/new", "/contracting/projects/new", "/contracting/contracts/new",
  "/contracting/boq/new", "/contracting/subcontractors/new", "/contracting/sub-contracts/new",
  "/contracting/sub-payments/new", "/contracting/retention-releases/new",
  "/contracting/sub-certificates/new", "/contracting/billings/new",
  "/contracting/material-issues/new", "/contracting/expenses/new",
  "/permissions/roles/new",
];

describe("بوابة «+ جديد» (بند 52)", () => {
  it("كل مسار إنشاء في الشاشات له صلاحية إنشاء معروفة", () => {
    const unknown = CREATE_PATHS.filter((p) => createPermsFor(p) === null);
    expect(unknown).toEqual([]);
  });

  it("الصلاحية مبنية على موديول الخادم لا على اسم المجلد", () => {
    expect(createPermsFor("/price-lists/new")).toEqual(["price_lists:create"]);
    expect(createPermsFor("/cost-centers/new")).toEqual(["cost_centers:create"]);
    expect(createPermsFor("/prepaid/new")).toEqual(["accruals:create"]);
    expect(createPermsFor("/petty_cash/new")).toEqual(["petty_cash:create"]);
    expect(createPermsFor("/import-export")).toEqual(["import_export:create"]);
  });

  it("يتجاهل الاستعلام والشرطة النهائية", () => {
    expect(createPermsFor("/retail/products/new?company=1")).toEqual(["retail:create"]);
    expect(createPermsFor("/retail/products/new/")).toEqual(["retail:create"]);
    expect(createPermsFor("//retail/products/new")).toEqual(["retail:create"]);
  });

  it("لا صلاحية لمسار خارج الجدول (بدل تخمين موديول)", () => {
    expect(createPermsFor("/nowhere/new")).toBeNull();
    expect(createPermsFor("")).toBeNull();
    expect(Object.keys(CREATE_MODULE_BY_SEGMENT).length).toBeGreaterThan(25);
  });

  it("isCreatePath تتعرف على مسارات الإنشاء وحدها", () => {
    expect(isCreatePath("/hr/employees/new")).toBe(true);
    expect(isCreatePath("/hr/employees/new/")).toBe(true);
    expect(isCreatePath("/hr/employees")).toBe(false);
    expect(isCreatePath("/hr/employees/7/edit")).toBe(false);
  });
});

describe("معالج الأخطاء الموحد (بند 53)", () => {
  it("يترجم فشل الشبكة والجلسة المنتهية", () => {
    expect(humanizeError("Failed to fetch")).toContain("تعذّر الاتصال بالخادم");
    expect(humanizeError("خطأ 401")).toContain("انتهت الجلسة");
    expect(humanizeError("خطأ 403")).toContain("لا تملك صلاحية");
    expect(humanizeError("خطأ 500")).toContain("خطأ في الخادم");
  });

  it("يمرّر رسالة الخادم العربية كما هي", () => {
    const arabic = "لا يمكن حذف مركز تكلفة مستخدم في سطور قيود — عطّله بدل حذفه.";
    expect(humanizeError(arabic)).toBe(arabic);
  });

  it("لا يعرض [object Object] ولا رسالة فارغة", () => {
    expect(humanizeError("x: [object Object]")).not.toContain("[object Object]");
    expect(humanizeError(null)).toContain("حدث خطأ");
    expect(humanizeError("   ")).toContain("حدث خطأ");
  });
});

describe("الكميات الكسرية (بند 62)", () => {
  it("تقبل 0.5 كجم كما يقبلها الخادم", () => {
    expect(normalizeQuantity(0.5)).toBe(0.5);
    expect(normalizeQuantity(2.25)).toBe(2.25);
  });

  it("تقرّب لثلاث خانات عشرية (دقة عمود الخادم)", () => {
    expect(normalizeQuantity(1.23456)).toBe(1.235);
  });

  it("لا تسمح بصفر أو سالب أو قيمة غير رقمية", () => {
    expect(normalizeQuantity(0)).toBe(0.001);
    expect(normalizeQuantity(-3)).toBe(0.001);
    expect(normalizeQuantity(Number.NaN)).toBe(1);
  });
});
