// صفحات القوائم المالية بسنة المقارنة + النسب المالية (المرحلة 7).
export { default as RatiosPage } from "./Ratios";
export { CashFlowPage } from "./CashFlow";
export { CashFlowIndirectPage } from "./CashFlowIndirect";
// صفحات التقارير الضريبية حسب البلد.
export { PayrollTaxPage } from "./PayrollTax";
export { SalaryIncreasesReportPage } from "./SalaryIncreasesReport";
export { EmployeeEarningsPage } from "./EmployeeEarnings";
export { DoctorRevenuePage } from "./DoctorRevenue";
export { SocialInsurancePage } from "./SocialInsurance";
export { SalesTaxPage } from "./SalesTax";
// دفتر الأستاذ العام + المساعد + المصروف التحليلي.
export { GeneralLedgerPage } from "./GeneralLedger";
export { PartnerStatementPage } from "./PartnerStatement";
export { PartnersMovementsPage } from "./PartnersMovements";
export { AnalyticalExpensesPage } from "./AnalyticalExpenses";
// أعمار الذمم الدائنة — مرآة أعمار الذمم المدينة (في Reports.tsx).
export { default as PurchaseAnalyticsPage } from "./PurchaseAnalytics";

// شاشتان جديدتان: مراجعة إعادة تصنيف فروق العملة، والتزامات مقاولي الباطن.
export { FxReclassReviewPage } from "./FxReclassReview";
export { PurchasePriceVariancePage } from "./PurchasePriceVariance";
export { TopSuppliersPage } from "./TopSuppliers";
export { SubcontractorPayablesPage } from "./SubcontractorPayables";

// دفتر حركة المخزون: رصيد بعد كل حركة + مطابقة الطبقات + تقييم NRV.
export { StockLedgerPage } from "./StockLedger";

// تقريرا تحليل المخزون: المخزون الراكد ودوران المخزون لكل صنف.
export { DeadStockPage } from "./DeadStock";
export { InventoryTurnoverPage } from "./InventoryTurnover";
export { PatientStatementPage } from "./PatientStatement";
export { ProjectProfitabilityPage } from "./ProjectProfitability";
export { SubcontractorStatementPage } from "./SubcontractorStatement";
export { ServiceContractProfitabilityPage } from "./ServiceContractProfitability";
export { OwnerProfitabilityPage } from "./OwnerProfitability";

// الأعمار الموحدة وإهلاك الفترة وأعمار العهد والنثريات وربحية النشاط.
export { UnifiedAgingPage } from "./UnifiedAging";
export { PeriodDepreciationPage } from "./PeriodDepreciation";
export { CustodyPettyCashAgingPage } from "./CustodyPettyCashAging";
export { ActivityProfitabilityPage } from "./ActivityProfitability";

// ربحية كل فاتورة بيع: صافي الفاتورة ناقص تكلفة بنودها.
export { SalesByInvoicePage } from "./SalesByInvoice";

// رأس المال العامل ومقارنة فترة بفترة.
export { WorkingCapitalPage } from "./WorkingCapital";
export { PeriodComparisonPage } from "./PeriodComparison";
export { default as BonusReportPage } from "./BonusReport";
export { OvertimeSheetPage, AllowanceSheetPage } from "./SeparateSheet";
export { default as SalaryIncreaseReportPage } from "./SalaryIncreaseReport";
export { default as PayrollCycleReportPage } from "./PayrollCycleReport";
export { default as SignatureSheetsPage } from "./SignatureSheets";
export { default as InsuranceWageReportPage } from "./InsuranceWageReport";
