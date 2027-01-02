// ══ النسخة النهائية الكاملة (٢٨/١٢/٢٠٢٦) ══
// • Routes: /hr/holiday-allowances · /reports/insurance-wage-report
//   + باقي مسارات اليوم (كشوف التوقيعات · تقارير المرتبات الثلاثة) كما هي.
import { lazy, Suspense, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  Link,
  Navigate,
  NavLink,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from "react-router-dom";
import { LegacyRedirect, StatementRedirect } from "./components/StatementRedirect";
import {
  apiGet,
  apiPost,
  companyIdOf,
  getActiveBranch,
  setActiveBranch,
  setUnauthorizedHandler,
  type Branch,
  type Company,
  type MenuItem,
} from "./api";
import { useAuth } from "./auth";
import { usePermissions } from "./permissions";
import { Logo } from "./components/Logo";
import { GlobalSearch } from "./components/GlobalSearch";
import { humanizeError } from "./errors";
import {
  filterNavGroups,
  flattenNavItems,
  groupMenus,
  isMenuVisible,
  KNOWN_ROUTES,
  inactiveModuleForPath,
  moduleForPath,
  modulesForPath,
  navSearchMatches,
  openKeysForPath,
  pathNeedsViewPayroll,
  shouldShowMenusSkeleton,
  type NavGroup,
} from "./nav";
import DashboardPage from "./pages/Dashboard";
const InvoicesPage = lazy(() => import("./pages/Invoices"));
const InvoiceDetailPage = lazy(() => import("./pages/InvoiceDetail"));
const SalesReturnDetailPage = lazy(() => import("./pages/SalesReturnDetail"));
const CustomerReceiptDetailPage = lazy(() => import("./pages/CustomerReceiptDetail"));
const SupplierPaymentDetailPage = lazy(() => import("./pages/SupplierPaymentDetail"));
const JournalsPage = lazy(() => import("./pages/Journals"));
const SourceDocumentPage = lazy(() => import("./pages/SourceDocument"));
const ChartOfAccountsPage = lazy(() => import("./pages/ChartOfAccounts"));
const AccountMappingPage = lazy(() => import("./pages/accounting/AccountMapping"));
const CompaniesPage = lazy(() => import("./pages/Companies"));
import LoginPage from "./pages/Login";
import ConfirmEmailChangePage from "./pages/ConfirmEmailChange";
import ResetPasswordPage from "./pages/ResetPassword";
const ModulesPage = lazy(() => import("./pages/Modules"));
const ItemCardPage = lazy(() => import("./pages/ItemCard"));
const PartnersPage = lazy(() => import("./pages/Partners"));
// شاشة الأطراف الموحّدة: نوع الطرف بيحدد الحقول المعروضة (٢٧/١٢).
const PartiesPage = lazy(() => import("./pages/Parties"));
const PosPage = lazy(() => import("./pages/Pos"));
const ProductsPage = lazy(() => import("./pages/Products"));
const UnitsPage = lazy(() => import("./pages/Units"));
const PurchaseInvoicesPage = lazy(() => import("./pages/PurchaseInvoices"));
const PurchaseInvoiceDetailPage = lazy(() => import("./pages/PurchaseInvoiceDetail"));
const PurchaseOrdersPage = lazy(() => import("./pages/PurchaseOrders"));
const PurchaseReturnsPage = lazy(() => import("./pages/PurchaseReturns"));
const QuotationsPage = lazy(() => import("./pages/Quotations"));
const SalesOrdersPage = lazy(() => import("./pages/SalesOrders"));
const SalesReturnsPage = lazy(() => import("./pages/SalesReturns"));
const ProductExchangesPage = lazy(() => import("./pages/ProductExchanges"));
const SupplierExchangesPage = lazy(() => import("./pages/SupplierExchanges"));
const CustomerReceiptsPage = lazy(() => import("./pages/CustomerReceipts"));
const SalesmanCommissionsPage = lazy(() => import("./pages/SalesmanCommissions"));
const RecurringJournalsPage = lazy(() => import("./pages/RecurringJournals"));
const CustomerAdvancesPage = lazy(() => import("./pages/CustomerAdvances"));
const SupplierAdvancesPage = lazy(() => import("./pages/SupplierAdvances"));
const SupplierPaymentsPage = lazy(() => import("./pages/SupplierPayments"));
const TransfersPage = lazy(() => import("./pages/Transfers"));
const FiscalYearsPage = lazy(() => import("./pages/FiscalYears"));
const PreClosePage = lazy(() => import("./pages/accounting/PreClose"));
const AdjustmentsPage = lazy(() => import("./pages/Adjustments"));
const BalanceSheetPage = lazy(() => import("./pages/Reports").then((m) => ({ default: m.BalanceSheetPage })));
const IncomeStatementPage = lazy(() => import("./pages/Reports").then((m) => ({ default: m.IncomeStatementPage })));
const SalesByCustomerPage = lazy(() => import("./pages/Reports").then((m) => ({ default: m.SalesByCustomerPage })));
const SalesByPeriodPage = lazy(() => import("./pages/Reports").then((m) => ({ default: m.SalesByPeriodPage })));
const SalesAnalysisPage = lazy(() => import("./pages/Reports").then((m) => ({ default: m.SalesAnalysisPage })));
const SalesByProductPage = lazy(() => import("./pages/Reports").then((m) => ({ default: m.SalesByProductPage })));
const StockReportPage = lazy(() => import("./pages/Reports").then((m) => ({ default: m.StockReportPage })));
const BatchReconciliationPage = lazy(() =>
  import("./pages/Reports").then((m) => ({ default: m.BatchReconciliationPage })),
);
const AnalyticalExpensesPage = lazy(() => import("./pages/reports").then((m) => ({ default: m.AnalyticalExpensesPage })));
// ميزان المراجعة بسنة مقارنة — كان الرابط يحوّل للميزان العادي بلا مقارنة.
const FxReclassReviewPage = lazy(() => import("./pages/reports").then((m) => ({ default: m.FxReclassReviewPage })));
const PurchasePriceVariancePage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.PurchasePriceVariancePage })),
);
const TopSuppliersPage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.TopSuppliersPage })),
);
const StockLedgerPage = lazy(() => import("./pages/reports").then((m) => ({ default: m.StockLedgerPage })));
const WorkingCapitalPage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.WorkingCapitalPage })),
);
const PeriodComparisonPage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.PeriodComparisonPage })),
);

const UnifiedAgingPage = lazy(() => import("./pages/reports").then((m) => ({ default: m.UnifiedAgingPage })));
const PeriodDepreciationPage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.PeriodDepreciationPage })),
);
const CustodyPettyCashAgingPage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.CustodyPettyCashAgingPage })),
);
const ActivityProfitabilityPage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.ActivityProfitabilityPage })),
);
const SalesByInvoicePage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.SalesByInvoicePage })),
);
const DeadStockPage = lazy(() => import("./pages/reports").then((m) => ({ default: m.DeadStockPage })));
const InventoryTurnoverPage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.InventoryTurnoverPage })),
);
const ProjectProfitabilityPage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.ProjectProfitabilityPage })),
);
const ServiceContractProfitabilityPage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.ServiceContractProfitabilityPage })),
);
const OwnerProfitabilityPage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.OwnerProfitabilityPage })),
);
const SubcontractorPayablesPage = lazy(() => import("./pages/reports").then((m) => ({ default: m.SubcontractorPayablesPage })));
const MedicalReceivablesAgingPage = lazy(() =>
  import("./pages/Reports").then((m) => ({ default: m.MedicalReceivablesAgingPage })),
);
const CashFlowPage = lazy(() => import("./pages/reports").then((m) => ({ default: m.CashFlowPage })));
const CashFlowIndirectPage = lazy(() => import("./pages/reports").then((m) => ({ default: m.CashFlowIndirectPage })));
const EquityStatementPage = lazy(() => import("./pages/Reports").then((m) => ({ default: m.EquityStatementPage })));
const GeneralLedgerPage = lazy(() => import("./pages/reports").then((m) => ({ default: m.GeneralLedgerPage })));
const StatementPage = lazy(() =>
  import("./pages/reports/Statement").then((m) => ({ default: m.StatementPage })),
);
const ControlAccountGapsPage = lazy(() =>
  import("./pages/reports/ExtraReports").then((m) => ({ default: m.ControlAccountGapsPage })),
);
const ReorderSuggestionsPage = lazy(() =>
  import("./pages/reports/ExtraReports").then((m) => ({ default: m.ReorderSuggestionsPage })),
);
const InventoryBookValueReconciliationPage = lazy(() =>
  import("./pages/reports/ExtraReports").then((m) => ({ default: m.InventoryBookValueReconciliationPage })),
);
const PartnersMovementsPage = lazy(() => import("./pages/reports").then((m) => ({ default: m.PartnersMovementsPage })));
const PayrollTaxPage = lazy(() => import("./pages/reports").then((m) => ({ default: m.PayrollTaxPage })));
const EmployeeEarningsPage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.EmployeeEarningsPage })),
);
const BonusReportPage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.BonusReportPage })),
);
const OvertimeSheetPage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.OvertimeSheetPage })),
);
const AllowanceSheetPage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.AllowanceSheetPage })),
);
const SalaryIncreaseReportPage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.SalaryIncreaseReportPage })),
);
const PayrollCycleReportPage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.PayrollCycleReportPage })),
);
const InsuranceWageReportPage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.InsuranceWageReportPage })),
);
const SignatureSheetsPage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.SignatureSheetsPage })),
);
const SalaryIncreasesReportPage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.SalaryIncreasesReportPage })),
);
const DoctorRevenuePage = lazy(() =>
  import("./pages/reports").then((m) => ({ default: m.DoctorRevenuePage })),
);
const RatiosPage = lazy(() => import("./pages/reports").then((m) => ({ default: m.RatiosPage })));
const SalesTaxPage = lazy(() => import("./pages/reports").then((m) => ({ default: m.SalesTaxPage })));
const SocialInsurancePage = lazy(() => import("./pages/reports").then((m) => ({ default: m.SocialInsurancePage })));
const PurchaseAnalyticsPage = lazy(() => import("./pages/reports").then((m) => ({ default: m.PurchaseAnalyticsPage })));
import SetupPage from "./pages/Setup";
const OpeningStockPage = lazy(() => import("./pages/OpeningStock"));
const PriceListsPage = lazy(() => import("./pages/PriceLists"));
const DeliveryNotesPage = lazy(() => import("./pages/DeliveryNotes"));
const StockCountsPage = lazy(() => import("./pages/StockCounts"));
const CostLayersPage = lazy(() => import("./pages/CostLayers").then((m) => ({ default: m.CostLayersPage })));
const BatchesPage = lazy(() => import("./pages/Batches"));
const InventoryNrvPage = lazy(() => import("./pages/InventoryNrv"));
const GoodsReceiptsPage = lazy(() => import("./pages/procurement/GoodsReceipts"));
const BranchPurchasePoliciesPage = lazy(() => import("./pages/procurement/BranchPurchasePolicies"));
const RFQsPage = lazy(() => import("./pages/RFQs"));
const ServiceContractsPage = lazy(() => import("./pages/services").then((m) => ({ default: m.ServiceContractsPage })));
const ServiceDuesPage = lazy(() => import("./pages/services/dues").then((m) => ({ default: m.ServiceDuesPage })));
const MenuItemsPage = lazy(() => import("./pages/Stubs").then((m) => ({ default: m.MenuItemsPage })));
const RestaurantOrdersPage = lazy(() =>
  import("./pages/restaurant/RestaurantOrders").then((m) => ({ default: m.RestaurantOrdersPage })),
);
const RestaurantActivityPage = lazy(() =>
  import("./pages/restaurant/RestaurantActivity").then((m) => ({ default: m.RestaurantActivityPage })),
);
const RestaurantOrderNewPage = lazy(() =>
  import("./pages/restaurant/RestaurantOrders").then((m) => ({ default: m.RestaurantOrderNewPage })),
);
const RestaurantOrderDetailPage = lazy(() =>
  import("./pages/restaurant/RestaurantOrders").then((m) => ({ default: m.RestaurantOrderDetailPage })),
);
const ServiceOrdersPage = lazy(() => import("./pages/services").then((m) => ({ default: m.ServiceOrdersPage })));
const ServiceReportsPage = lazy(() => import("./pages/services").then((m) => ({ default: m.ServiceReportsPage })));
const ShipmentsPage = lazy(() => import("./pages/logistics/shipments").then((m) => ({ default: m.ShipmentsPage })));
const CitiesPage = lazy(() => import("./pages/logistics/cities").then((m) => ({ default: m.CitiesPage })));
const CartradeVehiclesPage = lazy(() =>
  import("./pages/cartrade").then((m) => ({ default: m.CartradeVehiclesPage })),
);
const CartradeExpensesPage = lazy(() =>
  import("./pages/cartrade").then((m) => ({ default: m.CartradeExpensesPage })),
);
const CartradeReservationsPage = lazy(() =>
  import("./pages/cartrade").then((m) => ({ default: m.CartradeReservationsPage })),
);
const CartradeProfitabilityPage = lazy(() =>
  import("./pages/cartrade").then((m) => ({ default: m.CartradeProfitabilityPage })),
);
const CartradeInstallmentsPage = lazy(() =>
  import("./pages/cartrade/installments").then((m) => ({ default: m.CartradeInstallmentsPage })),
);
const CartradeTradeInsPage = lazy(() =>
  import("./pages/cartrade/tradeins").then((m) => ({ default: m.CartradeTradeInsPage })),
);
const OwnerProfilesPage = lazy(() =>
  import("./pages/logistics/owners").then((m) => ({ default: m.OwnerProfilesPage })),
);
const WaybillFromShipmentPage = lazy(() =>
  import("./pages/logistics/waybill-from-shipment").then((m) => ({ default: m.WaybillFromShipmentPage })),
);
const TripsPage = lazy(() => import("./pages/logistics/trips").then((m) => ({ default: m.TripsPage })));
const TripProfitabilityPage = lazy(() =>
  import("./pages/logistics/trips").then((m) => ({ default: m.TripProfitabilityPage })),
);
const OwnersAgingPage = lazy(() =>
  import("./pages/logistics/ownersAging").then((m) => ({ default: m.OwnersAgingPage })),
);
const WaybillProfitPage = lazy(() =>
  import("./pages/logistics/waybillProfit").then((m) => ({ default: m.WaybillProfitPage })),
);
const ShipperCollectionsPage = lazy(() =>
  import("./pages/logistics/shipperCollections").then((m) => ({ default: m.ShipperCollectionsPage })),
);
const VehiclesPage = lazy(() => import("./pages/logistics").then((m) => ({ default: m.VehiclesDriversPage })));
const WaybillsPage = lazy(() => import("./pages/logistics").then((m) => ({ default: m.WaybillsPage })));
const RoutePricesPage = lazy(() => import("./pages/logistics").then((m) => ({ default: m.RoutePricesPage })));
const CommissionTypesPage = lazy(() =>
  import("./pages/logistics/commissionTypes").then((m) => ({ default: m.CommissionTypesPage })),
);
const TradeShipmentsPage = lazy(() =>
  import("./pages/foreigntrade").then((m) => ({ default: m.TradeShipmentsPage })),
);
const TradeShipmentFormPage = lazy(() =>
  import("./pages/foreigntrade").then((m) => ({ default: m.TradeShipmentFormPage })),
);
const TradeShipmentDetailPage = lazy(() =>
  import("./pages/foreigntrade").then((m) => ({ default: m.TradeShipmentDetailPage })),
);
const TradeLettersOfCreditPage = lazy(() =>
  import("./pages/foreigntrade").then((m) => ({ default: m.TradeLettersOfCreditPage })),
);
const TradeCustomsPage = lazy(() =>
  import("./pages/foreigntrade").then((m) => ({ default: m.TradeCustomsPage })),
);
const LcMarginsPage = lazy(() =>
  import("./pages/foreigntrade/margins").then((m) => ({ default: m.LcMarginsPage })),
);
const ShipmentCostPaymentsPage = lazy(() =>
  import("./pages/foreigntrade/margins").then((m) => ({ default: m.ShipmentCostPaymentsPage })),
);
const TradeProfitabilityPage = lazy(() =>
  import("./pages/foreigntrade").then((m) => ({ default: m.TradeProfitabilityPage })),
);
const OwnerSettlementsPage = lazy(() => import("./pages/logistics").then((m) => ({ default: m.OwnerSettlementsPage })));
const LogisticsClaimsPage = lazy(() => import("./pages/logistics").then((m) => ({ default: m.ClaimsPage })));
const LogisticsReportsPage = lazy(() => import("./pages/logistics").then((m) => ({ default: m.LogisticsReportsPage })));
const DoctorsPage = lazy(() => import("./pages/medical").then((m) => ({ default: m.DoctorsPage })));
const AppointmentsPage = lazy(() => import("./pages/medical").then((m) => ({ default: m.AppointmentsPage })));
const ClaimsPage = lazy(() => import("./pages/medical").then((m) => ({ default: m.ClaimsPage })));
const MedicalPackagesPage = lazy(() =>
  import("./pages/medical").then((m) => ({ default: m.PackagesPage })),
);
const PatientPackagesPage = lazy(() =>
  import("./pages/medical").then((m) => ({ default: m.PatientPackagesPage })),
);
const PatientAdvancesPage = lazy(() =>
  import("./pages/medical").then((m) => ({ default: m.PatientAdvancesPage })),
);
const InsuranceOpeningReceivablesPage = lazy(() =>
  import("./pages/medical").then((m) => ({ default: m.InsuranceOpeningReceivablesPage })),
);
const ClaimsProvisionsPage = lazy(() =>
  import("./pages/medical").then((m) => ({ default: m.ClaimsProvisionsPage })),
);
const MedicalInvoicesPage = lazy(() => import("./pages/medical").then((m) => ({ default: m.InvoicesPage })));
const PatientsPage = lazy(() => import("./pages/medical").then((m) => ({ default: m.PatientsPage })));
const VisitsPage = lazy(() => import("./pages/medical").then((m) => ({ default: m.VisitsPage })));
const RolesPage = lazy(() => import("./pages/Roles"));
const UsersPage = lazy(() => import("./pages/Users"));
const EmailLogPage = lazy(() => import("./pages/notifications/EmailLog"));
const BillingsPage = lazy(() => import("./pages/contracting").then((m) => ({ default: m.BillingsPage })));
const PenaltySettlementsPage = lazy(() =>
  import("./pages/contracting").then((m) => ({ default: m.PenaltySettlementsPage })),
);
const BillingAdjustmentsPage = lazy(() => import("./pages/contracting/BillingAdjustments"));
const BoqPage = lazy(() => import("./pages/contracting").then((m) => ({ default: m.BoqPage })));
const ContractingContractsPage = lazy(() => import("./pages/contracting").then((m) => ({ default: m.ContractsPage })));
const ExpensesPage = lazy(() => import("./pages/contracting").then((m) => ({ default: m.ExpensesPage })));
const MaterialIssuesPage = lazy(() => import("./pages/contracting").then((m) => ({ default: m.MaterialIssuesPage })));
const MaterialLossesPage = lazy(() => import("./pages/contracting").then((m) => ({ default: m.MaterialLossesPage })));
const ResourceCostsPage = lazy(() => import("./pages/contracting").then((m) => ({ default: m.ResourceCostsPage })));
const MaterialIssueReturnsPage = lazy(() => import("./pages/contracting").then((m) => ({ default: m.MaterialIssueReturnsPage })));
const ContractingProjectsPage = lazy(() => import("./pages/contracting").then((m) => ({ default: m.ProjectsPage })));
const SubContractsPage = lazy(() => import("./pages/contracting").then((m) => ({ default: m.SubContractsPage })));
const SubcontractorsPage = lazy(() => import("./pages/contracting").then((m) => ({ default: m.SubcontractorsPage })));
const SubPaymentsPage = lazy(() => import("./pages/contracting").then((m) => ({ default: m.SubPaymentsPage })));
const RetentionReleasesPage = lazy(() =>
  import("./pages/contracting").then((m) => ({ default: m.RetentionReleasesPage })),
);
const CertificatesPage = lazy(() => import("./pages/contracting").then((m) => ({ default: m.CertificatesPage })));
const AttendancePage = lazy(() => import("./pages/hr").then((m) => ({ default: m.AttendancePage })));
const EmployeesPage = lazy(() => import("./pages/hr").then((m) => ({ default: m.EmployeesPage })));
const DepartmentsPage = lazy(() => import("./pages/hr/OrgStructure").then((m) => ({ default: m.DepartmentsPage })));
const JobGradesPage = lazy(() => import("./pages/hr/OrgStructure").then((m) => ({ default: m.JobGradesPage })));
const JobPositionsPage = lazy(() => import("./pages/hr/OrgStructure").then((m) => ({ default: m.JobPositionsPage })));
const LeavePolicyPage = lazy(() => import("./pages/hr/LeavePolicy").then((m) => ({ default: m.LeavePolicyPage })));
const LeaveProvisionPage = lazy(() =>
  import("./pages/hr/LeaveProvision").then((m) => ({ default: m.LeaveProvisionPage })),
);
const EosProvisionPage = lazy(() =>
  import("./pages/hr/EosProvision").then((m) => ({ default: m.EosProvisionPage })),
);
const LeavePage = lazy(() => import("./pages/hr").then((m) => ({ default: m.LeavePage })));
const LoansPage = lazy(() => import("./pages/hr").then((m) => ({ default: m.LoansPage })));
const PayrollPage = lazy(() => import("./pages/hr").then((m) => ({ default: m.PayrollPage })));
const PayrollComponentsPage = lazy(() =>
  import("./pages/hr").then((m) => ({ default: m.PayrollComponentsPage })),
);
const PayrollComponentFormPage = lazy(() =>
  import("./pages/hr").then((m) => ({ default: m.PayrollComponentFormPage })),
);
// بند ٧/١: شاشات كانت مبنية بلا مسار — تُفتح بالرابط فلا يجدها المستخدم.
const ComponentAssignPage = lazy(() =>
  import("./pages/hr").then((m) => ({ default: m.ComponentAssignPage })),
);
const InsurancePage = lazy(() => import("./pages/hr").then((m) => ({ default: m.InsurancePage })));
const TaxSettingsPage = lazy(() =>
  import("./pages/hr").then((m) => ({ default: m.TaxSettingsPage })),
);
const PayslipsPage = lazy(() => import("./pages/hr").then((m) => ({ default: m.PayslipsPage })));
const RulesPage = lazy(() => import("./pages/hr").then((m) => ({ default: m.RulesPage })));
const PayrollSettingsPage = lazy(() =>
  import("./pages/hr").then((m) => ({ default: m.PayrollSettingsPage })),
);
const SettlementsPage = lazy(() => import("./pages/hr").then((m) => ({ default: m.SettlementsPage })));
const InsuranceSettlementsPage = lazy(() =>
  import("./pages/hr").then((m) => ({ default: m.InsuranceSettlementsPage })),
);
const RecruitmentPage = lazy(() => import("./pages/hr").then((m) => ({ default: m.RecruitmentPage })));
const SalaryIncreasesPage = lazy(() => import("./pages/hr").then((m) => ({ default: m.SalaryIncreasesPage })));
const EndOfServicePage = lazy(() => import("./pages/hr").then((m) => ({ default: m.EndOfServicePage })));
const BonusRunsPage = lazy(() => import("./pages/hr").then((m) => ({ default: m.BonusRunsPage })));
const HolidayAllowancesPage = lazy(() =>
  import("./pages/hr").then((m) => ({ default: m.HolidayAllowancesPage })),
);
const DisciplinaryPage = lazy(() => import("./pages/hr").then((m) => ({ default: m.DisciplinaryPage })));
const BusinessTripsPage = lazy(() => import("./pages/hr").then((m) => ({ default: m.BusinessTripsPage })));
const AssetsDepreciationPage = lazy(() => import("./pages/assets").then((m) => ({ default: m.DepreciationPage })));
const AssetsRegisterPage = lazy(() => import("./pages/assets").then((m) => ({ default: m.RegisterPage })));
const AssetsTransfersPage = lazy(() => import("./pages/assets").then((m) => ({ default: m.TransfersPage })));
const AssetsPhysicalCountsPage = lazy(() => import("./pages/assets").then((m) => ({ default: m.PhysicalCountsPage })));
const AssetsInsuranceClaimsPage = lazy(() => import("./pages/assets").then((m) => ({ default: m.InsuranceClaimsPage })));
const PettyCashPage = lazy(() => import("./pages/petty_cash").then((m) => ({ default: m.PettyCashPage })));
const CashCommitmentsPage = lazy(() => import("./pages/cash_commitments").then((m) => ({ default: m.CashCommitmentsPage })));
const RequisitionsPage = lazy(() => import("./pages/procurement/Requisitions"));
const LandedCostsPage = lazy(() => import("./pages/procurement/LandedCosts"));
const CustomerRefundsPage = lazy(() => import("./pages/procurement/CustomerRefunds"));
const SupplierRefundsPage = lazy(() => import("./pages/procurement/SupplierRefunds"));
const ServiceAcceptancesPage = lazy(() => import("./pages/procurement/ServiceAcceptances"));
const WarehousesPage = lazy(() => import("./pages/warehouses/Warehouses"));
const WarehouseTransfersPage = lazy(() => import("./pages/warehouses/Transfers"));
const ApprovalsRequestsPage = lazy(() => import("./pages/approvals").then((m) => ({ default: m.RequestsPage })));
const DiscountPolicyPage = lazy(() => import("./pages/approvals").then((m) => ({ default: m.DiscountPolicyPage })));
const AccrualsPage = lazy(() => import("./pages/accruals").then((m) => ({ default: m.AccrualsPage })));
const PrepaidPage = lazy(() => import("./pages/accruals").then((m) => ({ default: m.PrepaidPage })));
const PrepaidScenariosPage = lazy(() => import("./pages/accruals").then((m) => ({ default: m.ScenariosPage })));
const AlertsPage = lazy(() => import("./pages/alerts").then((m) => ({ default: m.AlertsPage })));
const AuditLogPage = lazy(() => import("./pages/audit/AuditLog"));
const BackupPage = lazy(() => import("./pages/backup/Backup"));
const CompanyBackupsPage = lazy(() => import("./pages/backup/CompanyBackups"));
const CustodyPage = lazy(() => import("./pages/custody").then((m) => ({ default: m.CustodyPage })));
const CostCentersPage = lazy(() => import("./pages/cost_centers").then((m) => ({ default: m.CostCentersPage })));
const ImportExportPage = lazy(() => import("./pages/import_export").then((m) => ({ default: m.ImportExportPage })));
const TreasuryPage = lazy(() => import("./pages/Treasury"));
const TreasuryDailyClosingPage = lazy(() => import("./pages/treasury/DailyClosing"));
const ReconciliationPage = lazy(() => import("./pages/reconciliation/Reconciliation"));
const ChequesPage = lazy(() => import("./pages/cheques/Cheques"));
const TrialBalancePage = lazy(() => import("./pages/TrialBalance"));
const CurrencyPage = lazy(() => import("./pages/currency").then((m) => ({ default: m.CurrencyPage })));
const BudgetsPage = lazy(() => import("./pages/budgets").then((m) => ({ default: m.BudgetsPage })));
const VatReturnPage = lazy(() => import("./pages/tax").then((m) => ({ default: m.VatReturnPage })));
const EInvoicePage = lazy(() => import("./pages/integrations").then((m) => ({ default: m.EInvoicePage })));
const ZakatPage = lazy(() => import("./pages/integrations").then((m) => ({ default: m.ZakatPage })));
const FingerprintPage = lazy(() => import("./pages/integrations").then((m) => ({ default: m.FingerprintPage })));
const WithholdingPage = lazy(() => import("./pages/tax").then((m) => ({ default: m.WithholdingPage })));
const TaxCodesPage = lazy(() => import("./pages/tax").then((m) => ({ default: m.TaxCodesPage })));
const OpeningEntryPage = lazy(() => import("./pages/accounting/OpeningEntry").then((m) => ({ default: m.OpeningEntryPage })));
const UserPanelPage = lazy(() => import("./pages/UserPanel"));
import { CreatePermissionNotice, Loading, Notice, onLoadError } from "./components/ui";
import { createAnyPermsFor, createPermsFor, isCreatePath } from "./createPerm";
import ForcePasswordChange from "./pages/ForcePasswordChange";
import ForceMfaEnrollment from "./pages/ForceMfaEnrollment";

const NAV_OPEN_KEY = "erp_nav_open";

/** الفروع التي يقبلها الخادم لهذا المستخدم: الكل بصلاحية core:branch_all،
 *  وإلا فرعه وحده. مستخدم بلا فرع وبلا الصلاحية كان يرى كل الفروع وكل
 *  اختيار منها يُرفض 403. */
export function allowedBranches(
  branches: Branch[],
  userBranch: string | number | null | undefined,
  canSeeAll: boolean,
): Branch[] {
  if (canSeeAll) return branches;
  if (userBranch == null || userBranch === "") return [];
  return branches.filter((b) => String(b.id) === String(userBranch));
}

/** الفرع الذي يُثبَّت بعد ضياع الفرع المحفوظ: فرع المستخدم إن كان في
 *  القائمة، وإلا «كل الفروع» لمن يملك الصلاحية، وإلا أول فرع مسموح —
 *  ولا شيء (بلا ترويسة) إن لم يوجد فرع مسموح أصلًا. اختيار «أول فرع في
 *  الشركة» كان يخزّن فرعًا ممنوعًا فترفض كل الطلبات 403. */
export function fallbackBranch(
  branches: Branch[],
  userBranch: string | number | null | undefined,
  canSeeAll: boolean,
): string | null {
  const allowed = allowedBranches(branches, userBranch, canSeeAll);
  if (userBranch != null && userBranch !== "") {
    const own = allowed.find((b) => String(b.id) === String(userBranch));
    if (own) return String(own.id);
  }
  if (canSeeAll) return "all";
  if (allowed.length > 0) return String(allowed[0].id);
  return null;
}

/** نص تأكيد تبديل الفرع (دفعة ٤): التبديل كان صامتًا فيغيّر نطاق كل
 *  التقارير والقوائم، ويعيد تحميل الصفحة فيفقد أي نموذج غير محفوظ. */
export function branchSwitchMessage(label: string, dirty: boolean): string {
  const base = `التبديل إلى «${label}» يغيّر نطاق القوائم والتقارير المعروضة كلها لهذا الفرع.`;
  return dirty
    ? `${base}\nفيه بيانات في نموذج لم تُحفظ بعد — التبديل يعيد تحميل الصفحة ويفقدها. أكمل؟`
    : `${base} أكمل؟`;
}

function RequireAuth({ children }: { children: ReactNode }) {
  const { user, authed, loading } = useAuth();
  const location = useLocation();
  if (loading) return <Loading label="جارٍ التحقق من الجلسة…" />;
  if (!authed || !user) return <Navigate to="/login" replace state={{ from: location }} />;
  if (companyIdOf(user) == null) return <Navigate to="/setup" replace />;
  if (user.must_change_password) return <ForcePasswordChange />;
  // إلزام المصادقة الثنائية للمشرف العام: لا يُفتح النظام قبل تسجيل جهازه.
  if (user.mfa_enrollment_required) return <ForceMfaEnrollment />;
  return <>{children}</>;
}

/** مسار مقيّد بصلاحية: من لا يملكها يُعاد إلى لوحة التحكم
 *  بدل أن يفتح الصفحة ويأخذ أخطاء 403 من كل طلب داخلها. */
function RequirePerm({ perm, children }: { perm: string; children: ReactNode }) {
  const { hasPerm, loading } = usePermissions();
  if (loading) return <Loading label="جارٍ التحقق من الصلاحيات…" />;
  // الرجوع للوحة التحكم بلا كلمة كان يبدو عطلًا للمستخدم. الرسالة تُسلَّم
  // عبر state وتُعرض في الشريط أعلى المحتوى.
  if (!hasPerm(perm)) return <Navigate to="/" replace state={{ deniedPerm: perm }} />;
  return <>{children}</>;
}

/** مسار مقبول بأي صلاحية من قائمة (مثل «إدارة الموديولات» المقبولة
 *  بـcore:manage أو modules:view). */
function RequireAnyPerm({ perms, children }: { perms: string[]; children: ReactNode }) {
  const { hasPerm, loading } = usePermissions();
  if (loading) return <Loading label="جارٍ التحقق من الصلاحيات…" />;
  if (!perms.some((perm) => hasPerm(perm))) {
    return <Navigate to="/" replace state={{ deniedPerm: perms[0] }} />;
  }
  return <>{children}</>;
}

/** حارس مسارات مركزي: أي شاشة تُفتح بلا صلاحية عرض موديولها تُحجب.

كان الفحص على 7 مسارات فقط من 252، فمن يعرف الرابط يفتح أي شاشة (وتظهر
أخطاء 403 متفرقة بدل منع الوصول). الخريطة من القوائم نفسها (moduleForPath)،
والمسار غير المعروف يبقى كما هو (404 من الراوتر).
*/
function RoutePermissionGate({
  menus,
  inactiveMenus,
  menusLoaded,
  menusError,
  children,
}: {
  menus: MenuItem[];
  inactiveMenus: { path: string; module: string; label_ar?: string }[];
  menusLoaded: boolean;
  menusError: string | null;
  children: ReactNode;
}) {
  const { hasPerm, loading } = usePermissions();
  const location = useLocation();
  // شاشة موديول غير مفعّل: صفحة واضحة بدل شاشة فاضية يرد عليها الـAPI بـ403.
  const inactiveModule = useMemo(
    () => inactiveModuleForPath(location.pathname, inactiveMenus),
    [location.pathname, inactiveMenus],
  );
  const module = useMemo(() => moduleForPath(location.pathname, menus), [location.pathname, menus]);
  // شاشة مشتركة بين موديولين (إيصال عميل، دفعة مقدمة، مدفوعات وسلف
  // الموردين): يكفي view على أي منهما — بديل لا استبدال.
  const moduleAlternatives = useMemo(
    () => modulesForPath(location.pathname, menus),
    [location.pathname, menus],
  );
  // فشل تحميل القوائم كان يجعل module=null فتُفتح الشاشة بلا أي بوابة.
  // الحارس يفشل مغلقًا: بلا قوائم لا تُعرف بوابة الشاشة، فلا تُعرض.
  if (!menusLoaded) return <Loading label="جارٍ تحميل صلاحيات الشاشات…" />;
  if (menusError) {
    return (
      <div className="page">
        <div className="alert alert-warning">
          تعذّر تحميل قوائم النظام ({menusError}) — لا يمكن التأكد من صلاحية
          هذه الشاشة. أعد تحميل الصفحة.
        </div>
      </div>
    );
  }
  if (inactiveModule && !moduleForPath(location.pathname, menus)) {
    return (
      <div className="page">
        <Notice tone="warning">
          النشاط ده مش مفعّل في الشركة{inactiveModule.label_ar ? ` — «${inactiveModule.label_ar}»` : ""}. فعّله من
          شاشة الأنشطة والإعدادات، أو ارجع للوحة التحكم.
        </Notice>
      </div>
    );
  }
  // شاشات المرتبات صلاحية عرض مستقلة (hr:view_payroll) في الخادم، وحارس
  // المسارات كان يفحص hr:view وحدها فيفتحها لمن ترد بياناتها 403 (بند ١٠١).
  const needed = pathNeedsViewPayroll(location.pathname)
    ? "hr:view_payroll"
    : module
      ? `${module}:view`
      : null;
  if (!needed) return <>{children}</>;
  // أثناء تحميل الصلاحيات كانت الشاشة تُعرض كاملة فتومض بيانات وأزرار.
  if (loading) return <Loading label="جارٍ التحقق من الصلاحيات…" />;
  const allowedByAlternative =
    module !== null &&
    moduleAlternatives.length > 1 &&
    moduleAlternatives.some((code) => hasPerm(`${code}:view`));
  if (!hasPerm(needed) && !allowedByAlternative) {
    return (
      <div className="page">
        <Notice tone="warning">
          لا تملك صلاحية عرض هذه الشاشة ({needed}) — اطلبها من مدير الصلاحيات.
        </Notice>
      </div>
    );
  }
  // بوابة إنشاء موحدة (دفعة ٤): شاشات /new لغير المخول كانت فارغة في
  // أغلب الملفات (isNew && canCreate بلا رسالة) أو نموذجًا يُملأ ثم يُرفض.
  // الصلاحية من خريطة createPerm نفسها التي تحرس زر «+ جديد»، والمنع
  // قبل عرض النموذج أصلًا — رسالة عربية وعودة للقائمة.
  if (isCreatePath(location.pathname)) {
    // مسارات لها أكثر من صلاحية إنشاء (بديل لا استبدال): يكفي واحدة.
    const createAny = createAnyPermsFor(location.pathname);
    if (createAny) {
      if (createAny.some(hasPerm)) return <>{children}</>;
      return (
        <div className="page">
          <CreatePermissionNotice
            subject="مستند جديد"
            permission={createAny.join(" أو ")}
            returnTo={location.pathname.replace(/\/new\/?$/, "") || "/"}
          />
        </div>
      );
    }
    const createPerms = createPermsFor(location.pathname);
    if (createPerms && !createPerms.every(hasPerm)) {
      return (
        <div className="page">
          <CreatePermissionNotice
            subject="مستند جديد"
            permission={createPerms.join(" + ")}
            returnTo={location.pathname.replace(/\/new\/?$/, "") || "/"}
          />
        </div>
      );
    }
  }
  return <>{children}</>;
}

/**
 * تنبيه «ليس لديك صلاحية» بعد إعادة التوجيه من حارس مسار.
 * كان viewer على /users يُرد إلى لوحة التحكم بلا أي رسالة، فيظن أن الرابط
 * لا يعمل. يُقرأ من state الطلب ثم يُمسح عند الإغلاق.
 */
function DeniedNotice() {
  const location = useLocation();
  const navigate = useNavigate();
  const deniedPerm = (location.state as { deniedPerm?: string } | null)?.deniedPerm;
  if (!deniedPerm) return null;
  return (
    <Notice
      tone="danger"
      action={
        <button
          type="button"
          className="btn btn-sm btn-outline-secondary"
          style={{ marginTop: "0.4rem" }}
          onClick={() => navigate(location.pathname, { replace: true, state: null })}
        >
          إخفاء
        </button>
      }
    >
      ليس لديك صلاحية فتح هذه الشاشة ({deniedPerm}) — رجعت إلى لوحة التحكم. اطلب الصلاحية من
      مدير النظام إن كنت تحتاجها.
    </Notice>
  );
}

/** تابعات القائمة الجانبية بأي عمق: كل تاب يُفتح/يُغلق بنفسه، وبداخله
 *  بنوده ثم تاباته الفرعية (مثل «احتساب المكافآت والمرتبات» ← «التقارير»).
 *  الإزاحة تزيد مع العمق حتى يبان التسلسل من غير ما يتغير الثيم. */
function NavSubGroups({
  groups,
  openGroups,
  searching,
  onToggle,
  onNavigate,
  depth = 1,
}: {
  groups: NavGroup[];
  openGroups: Record<string, boolean>;
  searching: boolean;
  onToggle: (key: string) => void;
  onNavigate: () => void;
  depth?: number;
}) {
  return (
    <>
      {groups.map((child) => {
        const open = searching || !!openGroups[child.key];
        return (
          <div
            key={child.key}
            className="nav-subgroup"
            data-depth={depth}
            style={depth > 1 ? { paddingInlineStart: `${(depth - 1) * 0.7}rem` } : undefined}
          >
            <button
              type="button"
              className="nav-subgroup-toggle"
              data-subgroup={child.key}
              aria-expanded={open}
              onClick={() => onToggle(child.key)}
            >
              <span>{child.label}</span>
              <span className={`caret${open ? " open" : ""}`}>▾</span>
            </button>
            {open && (
              <div className="nav-subgroup-items">
                {child.items.map((m) => (
                  <NavLink key={m.key} to={m.path} onClick={onNavigate}>
                    <span className="nav-item-label">{m.label_ar}</span>
                    {m.description_ar && (
                      <small className="nav-item-desc">{m.description_ar}</small>
                    )}
                  </NavLink>
                ))}
                {child.children && child.children.length > 0 && (
                  <NavSubGroups
                    groups={child.children}
                    openGroups={openGroups}
                    searching={searching}
                    onToggle={onToggle}
                    onNavigate={onNavigate}
                    depth={depth + 1}
                  />
                )}
              </div>
            )}
          </div>
        );
      })}
    </>
  );
}

function Shell({ children }: { children: ReactNode }) {
  const { user, logout } = useAuth();
  const { hasPerm, roles } = usePermissions();
  const navigate = useNavigate();
  const location = useLocation();
  const companyId = companyIdOf(user);
  const [menus, setMenus] = useState<MenuItem[]>([]);
  // مسارات شاشات الموديولات غير المفعّلة: التوجيه يمنع عرض شاشة فاضية.
  const [inactiveMenus, setInactiveMenus] = useState<
    { path: string; module: string; label_ar?: string }[]
  >([]);
  // القوائم تُحمَّل من الخادم — قبل وصولها تُعرض أسطر هيكلية ثابتة
  // بدل قائمة فارغة تومض ثم تتبدل (وميض أول تحميل).
  const [menusLoaded, setMenusLoaded] = useState(false);
  const [menusError, setMenusError] = useState<string | null>(null);
  const [loadNotice, setLoadNotice] = useState<string | null>(null);
  const [companyName, setCompanyName] = useState<string>("");
  const [branches, setBranches] = useState<Branch[]>([]);
  const [userMenuOpen, setUserMenuOpen] = useState(false);
  const [branchError, setBranchError] = useState<string | null>(null);
  // فشل تحميل القوائم/الفروع كان صامتًا: تُفرَّغ القائمة فيظهر «لا توجد
  // نتائج مطابقة» بدل السبب (بند ١٠٢).
  const [headerError, setHeaderError] = useState<string | null>(null);
  const [navSearch, setNavSearch] = useState("");
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>(() => {
    try {
      const raw = localStorage.getItem(NAV_OPEN_KEY);
      return raw ? (JSON.parse(raw) as Record<string, boolean>) : {};
    } catch {
      return {};
    }
  });

  // بند ٩٧: الهيكل العظمي للشريط الجانبي يظهر عند تغيّر الشركة فقط، لا عند
  // كل تحديث لكائن المستخدم (كان الشريط يرجع للهيكل بلا سبب ظاهر).
  const menusCompanyRef = useRef<number | null>(null);

  useEffect(() => {
    if (!companyId) return;
    if (shouldShowMenusSkeleton(menusCompanyRef.current, companyId)) {
      menusCompanyRef.current = companyId;
      setMenusLoaded(false);
    }
    setMenusError(null);
    apiGet<{ path: string; module: string; label_ar?: string }[]>(
      `/modules/inactive-menus/?company=${companyId}`,
    )
      .then((list) => setInactiveMenus(Array.isArray(list) ? list : []))
      .catch(() => setInactiveMenus([]));
    apiGet<MenuItem[]>(`/modules/my-menus/?company=${companyId}`)
      .then((list) => {
        setMenus(list);
        setMenusError(null);
        setHeaderError((prev) =>
          prev === "تعذّر تحميل قائمة الشاشات — تحقق من الاتصال ثم حدّث الصفحة."
            ? null
            : prev,
        );
      })
      .catch((err: unknown) => {
        setMenus([]);
        setMenusError(
          err instanceof Error ? err.message : "تعذّر تحميل القوائم",
        );
        // سبب واضح في الترويسة فوق تحذير الحارس — ولا يلغي menusError (بند ١٠٢).
        setHeaderError("تعذّر تحميل قائمة الشاشات — تحقق من الاتصال ثم حدّث الصفحة.");
      })
      .finally(() => setMenusLoaded(true));
    apiGet<Company[]>(`/core/companies/`)
      .then((list) => {
        const hit = list.find((c) => c.id === companyId);
        if (hit) setCompanyName(hit.name);
      })
      .catch(() => {
        if (typeof user?.company === "object" && user.company?.name)
          setCompanyName(user.company.name);
      });
    apiGet<Branch[]>(`/core/branches/?company=${companyId}`)
      .then((list) => {
        setBranches(list);
        // فرع محفوظ محليًا لم يعد ضمن فروع المستخدم (نُقل/أُلغي وصوله)
        // كان يظل مرسَلًا في X-Branch فترفض كل الطلبات بـ403 بلا سبب ظاهر.
        const saved = getActiveBranch();
        if (saved && saved !== "all" && !list.some((b) => String(b.id) === saved)) {
          const fallback = fallbackBranch(
            list,
            user?.branch,
            hasPerm("core:branch_all"),
          );
          setActiveBranchState(fallback ?? "all");
          // بلا فرع مسموح: تُمسح الترويسة بدل إرسال فرع ممنوع يرفض كل طلب.
          setActiveBranch(fallback);
        }
      })
      .catch(() => {
        setBranches([]);
        setHeaderError((prev) => prev ?? "تعذّر تحميل الفروع — الفرع النشط غير معروف الآن.");
      });
  }, [companyId, user]);

  // Hide menu items the user cannot view, and any item whose route does
  // not exist in this frontend (it would land on the 404 page).
  // The "modules" menu comes from /api/modules/my-menus/ (so no fixed
  // Modules link — it appears once), visible only with core:manage or modules:view.
  const visibleMenus = useMemo(
    () =>
      menus.filter(
        (m) => KNOWN_ROUTES.has(m.path) && isMenuVisible(m, hasPerm),
      ),
    [menus, hasPerm],
  );

  const groups = useMemo(() => groupMenus(visibleMenus), [visibleMenus]);
  // شاشات البحث العام: نفس القوائم المرئية للمستخدم، فلا نتيجة لشاشة ممنوعة.
  const globalSearchScreens = useMemo(
    () =>
      flattenNavItems(groups).map((item) => ({ label: item.label_ar, path: item.path })),
    [groups],
  );
  const searchingNav = navSearch.trim().length > 0;
  const filteredGroups = useMemo(
    () => filterNavGroups(groups, navSearch),
    [groups, navSearch],
  );
  const showDashboardLink = navSearchMatches("لوحة التحكم", navSearch);

  // Persist open/closed groups, and always auto-open the group that
  // contains the current route.
  useEffect(() => {
    try {
      localStorage.setItem(NAV_OPEN_KEY, JSON.stringify(openGroups));
    } catch {
      // Private mode: collapsing still works, it just won't persist.
    }
  }, [openGroups]);

  useEffect(() => {
    // سلسلة الأقسام المفتوحة حتى الصفحة الحالية — بأي عمق (القسم ثم تاباته
    // الفرعية). قسم الصفحة الحالية وحده يبقى مفتوحًا؛ أي قسم آخر يُغلق
    // تلقائيًا فلا تتكدس القائمة الطويلة مفتوحة أمام المستخدم.
    const chain = openKeysForPath(groups, location.pathname);
    if (chain.length > 0) {
      setOpenGroups(() => {
        const next: Record<string, boolean> = {};
        for (const key of chain) next[key] = true;
        return next;
      });
    }
  }, [location.pathname, groups]);

  useEffect(() => {
    setSidebarOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    if (!sidebarOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setSidebarOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [sidebarOpen]);

  const toggleGroup = (key: string) =>
    setOpenGroups((prev) => ({ ...prev, [key]: !prev[key] }));

  const onLogout = () => {
    logout();
    navigate("/login", { replace: true });
  };

  const displayName = user?.first_name || user?.username || "مستخدم";
  const primaryRole = roles[0] ?? user?.role ?? "مستخدم";
  // مبدّل الفروع: القيمة من الجلسة، وإلا فرع المستخدم، وإلا "كل الفروع".
  // «كل الفروع» بصلاحية core:branch_all لا بدور نصي: مدير بلا الصلاحية
  // كان يرى كل الفروع، ومحاسب يملكها لم يكن يراها.
  const canSeeAllBranches = hasPerm("core:branch_all");
  // القائمة كانت تعرض كل فروع الشركة لصاحب الفرع، واختيار فرع آخر يرفضه
  // الخادم — فنعرض ما يقبله الخادم فعلًا: فرعه، أو الكل لمن يملك branch:all.
  const visibleBranches = useMemo(
    () => allowedBranches(branches, user?.branch, canSeeAllBranches),
    [branches, canSeeAllBranches, user?.branch],
  );
  const [activeBranch, setActiveBranchState] = useState<string>(() => {
    const saved = getActiveBranch();
    if (saved) return saved;
    return user?.branch ? String(user.branch) : "all";
  });
  // أول تحميل: الفرع النشط يُثبَّت في التخزين المحلي فيطابق ما تعرضه الترويسة
  // ما يُرسل في X-Branch. بلا ذلك كانت الترويسة تعرض فرعًا والطلبات تُرسل
  // بلا فرع (أو العكس)، فيقرأ الخادم نطاقًا آخر ويظهر رقم غير المتوقع
  // (نقدية الفرعين معًا مع ترويسة على فرع واحد).
  useEffect(() => {
    if (getActiveBranch()) return;
    const fallback = fallbackBranch(
      branches,
      user?.branch,
      canSeeAllBranches,
    );
    if (!fallback) return;
    setActiveBranch(fallback);
    setActiveBranchState(fallback);
  }, [user?.branch, canSeeAllBranches, branches]);

  // جلسة منتهية (401): رجوع واحد لصفحة الدخول مع حفظ المكان الحالي.
  useEffect(() => {
    setUnauthorizedHandler(() => {
      if (window.location.pathname.startsWith("/login")) return;
      logout();
      navigate("/login", { replace: true, state: { from: location } });
    });
    return () => setUnauthorizedHandler(null);
  }, [logout, navigate, location]);

  // فشل تحميل قائمة في أي شاشة: شريط واحد مرئي بدل قائمة فارغة بلا تفسير.
  useEffect(() => onLoadError((message) => setLoadNotice(message)), []);

  // الاسم الكامل للفرع النشط — عنوان (title) القائمة المختصرة، لأن العرض
  // المحدود كان يقصّ الاسم فيختفي الفرع.
  const activeBranchLabel = useMemo(() => {
    if (activeBranch === "all") return "كل الفروع";
    const hit = visibleBranches.find((b) => String(b.id) === activeBranch);
    return hit ? `${hit.name}${hit.is_main ? " (رئيسي)" : ""}` : undefined;
  }, [activeBranch, visibleBranches]);

  // نموذج غير محفوظ في الشاشة الحالية: أي إدخال داخل <form> في المحتوى
  // يعلّمه، والتنقل لشاشة أخرى يصفّره. بحث القوائم خارج النماذج فلا
  // يزعج بتأكيد كاذب.
  const dirtyFormRef = useRef(false);
  useEffect(() => {
    dirtyFormRef.current = false;
  }, [location.pathname]);
  useEffect(() => {
    const mark = (event: Event) => {
      const target = event.target as HTMLElement | null;
      if (target?.closest("main.content form")) dirtyFormRef.current = true;
    };
    document.addEventListener("input", mark);
    document.addEventListener("change", mark);
    return () => {
      document.removeEventListener("input", mark);
      document.removeEventListener("change", mark);
    };
  }, []);

  const onBranchChange = (value: string) => {
    if (value === activeBranch) return;
    const label =
      value === "all"
        ? "كل الفروع"
        : (visibleBranches.find((b) => String(b.id) === value)?.name ?? value);
    if (!window.confirm(branchSwitchMessage(label, dirtyFormRef.current))) return;
    const previous = activeBranch;
    setActiveBranchState(value);
    setBranchError(null);
    // الفرع يُحفظ محليًا بعد موافقة الخادم فقط. كان يُخزَّن أولًا ويُبتلع
    // الرفض، فيبقى فرع ممنوع مرسَلًا في X-Branch فترفض كل الطلبات بـ403
    // بلا سبب ظاهر (جلسة «مكسورة»).
    apiPost("/core/users/set-branch/", {
      branch: value === "all" ? null : Number(value),
    })
      .then(() => {
        // "all" تُخزَّن أيضًا — الترويسة X-Branch: all تعني كل الفروع.
        setActiveBranch(value);
        window.location.reload();
      })
      .catch((err: unknown) => {
        setActiveBranchState(previous);
        setBranchError(err instanceof Error ? err.message : "تعذّر تغيير الفرع");
      });
  };

  return (
    <div className="shell">
      {sidebarOpen && (
        <button
          type="button"
          className="sidebar-backdrop"
          aria-label="إغلاق القائمة"
          onClick={() => setSidebarOpen(false)}
        />
      )}
      <aside
        id="app-sidebar"
        className={`sidebar${sidebarOpen ? " open" : ""}`}
        aria-label="القائمة الرئيسية"
      >
        <div className="brand brand-logo">
          <Logo height={34} />
        </div>
        <div className="sidebar-search">
          <label className="visually-hidden" htmlFor="sidebar-search-input">
            بحث في القائمة
          </label>
          <input
            id="sidebar-search-input"
            type="search"
            value={navSearch}
            onChange={(event) => setNavSearch(event.target.value)}
            placeholder="ابحث في القائمة…"
            autoComplete="off"
          />
          {searchingNav && (
            <button
              type="button"
              className="sidebar-search-clear"
              aria-label="مسح بحث القائمة"
              onClick={() => setNavSearch("")}
            >
              ×
            </button>
          )}
        </div>
        <nav className="nav">
          {showDashboardLink && (
            <NavLink to="/" end onClick={() => setSidebarOpen(false)}>
              لوحة التحكم
            </NavLink>
          )}
          {!menusLoaded ? (
            <div className="nav-skeleton" aria-hidden="true">
              {[0, 1, 2, 3, 4, 5].map((i) => (
                <div key={i} className="nav-skeleton-bar" />
              ))}
            </div>
          ) : filteredGroups.length === 0 ? (
            <p className="nav-empty">لا توجد نتائج مطابقة في القائمة.</p>
          ) : (
            filteredGroups.map((g, index) => {
              const groupOpen = searchingNav || !!openGroups[g.key];
              // الكتلة السفلية (تنبيهات/رقابة/نسخ احتياطي/إعدادات) مفصولة بخط،
              // والخط يُرسم مرة واحدة عند أول مجموعة سفلية.
              const startsBottomBlock =
                !!g.bottom && !filteredGroups[index - 1]?.bottom;
              const isAdminBlock = startsBottomBlock;
              return (
                <div
                  key={g.key}
                  className={`nav-group${isAdminBlock ? " nav-group-admin" : ""}`}
                  style={
                    isAdminBlock && index > 0
                      ? { borderTop: "1px solid rgba(255,255,255,.14)", marginTop: ".5rem", paddingTop: ".5rem" }
                      : undefined
                  }
                >
                  <button
                    type="button"
                    className="nav-group-toggle"
                    data-group={g.key}
                    aria-expanded={groupOpen}
                    onClick={() => toggleGroup(g.key)}
                  >
                    <span>{g.label}</span>
                    <span className={`caret${groupOpen ? " open" : ""}`}>▾</span>
                  </button>
                  {groupOpen && (
                    <div className="nav-group-items">
                      {g.items.map((m) => (
                        <NavLink
                          key={m.key}
                          to={m.path}
                          onClick={() => setSidebarOpen(false)}
                        >
                          <span className="nav-item-label">{m.label_ar}</span>
                          {m.description_ar && (
                            <small className="nav-item-desc">{m.description_ar}</small>
                          )}
                        </NavLink>
                      ))}
                      {g.children && (
                        <NavSubGroups
                          groups={g.children}
                          openGroups={openGroups}
                          searching={searchingNav}
                          onToggle={toggleGroup}
                          onNavigate={() => setSidebarOpen(false)}
                        />
                      )}
                    </div>
                  )}
                </div>
              );
            })
          )}
        </nav>
      </aside>
      <div className="main">
        <header className="topbar">
          <GlobalSearch screens={globalSearchScreens} />
          <button
            type="button"
            className="sidebar-toggle"
            aria-label={sidebarOpen ? "إغلاق القائمة" : "فتح القائمة"}
            aria-expanded={sidebarOpen}
            aria-controls="app-sidebar"
            onClick={() => setSidebarOpen((open) => !open)}
          >
            <span aria-hidden="true">☰</span>
          </button>
          {companyName ? (
            <span className="company-name" title={companyName}>
              {companyName}
            </span>
          ) : (
            <span
              className="company-name-skeleton"
              role="status"
              aria-label="جارٍ تحميل اسم الشركة"
            />
          )}
          {visibleBranches.length > 0 && (
            <label className="branch-switcher">
              <span className="muted small branch-label">الفرع:</span>
              <select
                value={activeBranch}
                onChange={(e) => onBranchChange(e.target.value)}
                aria-label="الفرع النشط"
                title={activeBranchLabel}
              >
                {canSeeAllBranches && <option value="all">كل الفروع</option>}
                {visibleBranches.map((b) => (
                  <option key={b.id} value={String(b.id)} title={`${b.name}${b.is_main ? " (رئيسي)" : ""}`}>
                    {b.name}
                    {b.is_main ? " (رئيسي)" : ""}
                  </option>
                ))}
              </select>
            </label>
          )}
          {branchError && (
            <span className="error-box small" role="alert">
              {humanizeError(branchError)}
            </span>
          )}
          <div className="user-menu">
            <button
              type="button"
              className="user-btn"
              aria-expanded={userMenuOpen}
              aria-haspopup="true"
              onClick={() => setUserMenuOpen((o) => !o)}
            >
              <span className="user-avatar" aria-hidden="true">
                {displayName.trim().charAt(0)}
              </span>
              <span className="user-btn-text">
                <span className="user-btn-name">{displayName}</span>
                <span className="user-btn-role">{primaryRole}</span>
              </span>
              <span className="user-caret" aria-hidden="true">
                ▾
              </span>
            </button>
            {userMenuOpen && (
              <>
                <div
                  className="dropdown-backdrop"
                  aria-hidden="true"
                  onClick={() => setUserMenuOpen(false)}
                />
                <div className="user-dropdown" role="menu">
                  <div className="user-dropdown-head">
                    <div className="user-dropdown-name">{displayName}</div>
                    <div className="muted small">@{user?.username}</div>
                    {roles.length > 0 && (
                      <div className="tag-list">
                        {roles.map((r) => (
                          <span key={r} className="tag">
                            {r}
                          </span>
                        ))}
                      </div>
                    )}
                    {companyName ? (
                      <div className="muted small">{companyName}</div>
                    ) : (
                      <span
                        className="company-name-skeleton company-name-skeleton-sm"
                        role="status"
                        aria-label="جارٍ تحميل اسم الشركة"
                      />
                    )}
                    {branches.length > 0 && (
                      <div className="muted small">
                        الفروع: {branches.map((b) => b.name).join("، ")}
                      </div>
                    )}
                  </div>
                  <Link
                    className="user-dropdown-item"
                    to="/me"
                    onClick={() => setUserMenuOpen(false)}
                  >
                    لوحتي وصلاحياتي
                  </Link>
                  <button
                    type="button"
                    className="user-dropdown-item danger"
                    onClick={onLogout}
                  >
                    تسجيل الخروج
                  </button>
                </div>
              </>
            )}
          </div>
        </header>
        <main className="content">
          {headerError && <Notice tone="warning">{headerError}</Notice>}
          <DeniedNotice />
          {loadNotice && (
            <div className="error-box" role="alert" style={{ marginBottom: "0.9rem" }}>
              <div>
                تعذّر تحميل بعض البيانات: {loadNotice} — بعض القوائم قد تظهر
                فارغة. أعد المحاولة أو أعد تحميل الصفحة.
              </div>
              <button
                type="button"
                className="btn btn-sm btn-outline-secondary"
                style={{ marginTop: "0.4rem" }}
                onClick={() => setLoadNotice(null)}
              >
                إخفاء
              </button>
            </div>
          )}
          <RoutePermissionGate
            menus={menus}
            inactiveMenus={inactiveMenus}
            menusLoaded={menusLoaded}
            menusError={menusError}
          >
            {children}
          </RoutePermissionGate>
        </main>
      </div>
    </div>
  );
}

function NotFound() {
  return (
    <div>
      <h1>الصفحة غير موجودة</h1>
      <p className="muted">
        تحقق من الرابط أو عد إلى <Link to="/">لوحة التحكم</Link>.
      </p>
    </div>
  );
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/reset-password" element={<ResetPasswordPage />} />
      <Route path="/confirm-email" element={<ConfirmEmailChangePage />} />
      <Route path="/setup" element={<SetupPage />} />
      <Route
        path="/*"
        element={
          <RequireAuth>
            <Shell>
              <Suspense fallback={<Loading label="جارٍ تحميل الصفحة…" />}>
                  <Routes>
                  <Route path="/" element={<DashboardPage />} />
                  <Route path="/me" element={<UserPanelPage />} />
                  <Route path="/modules" element={<RequireAnyPerm perms={["core:manage", "modules:view", "modules:manage"]}><ModulesPage /></RequireAnyPerm>} />
                  <Route path="/retail/products" element={<ProductsPage />} />
                  <Route path="/retail/products/new" element={<ProductsPage />} />
                  <Route path="/retail/products/:id/card" element={<ItemCardPage />} />
                  <Route path="/retail/units" element={<UnitsPage />} />
                  <Route path="/retail/invoices" element={<InvoicesPage />} />
                  <Route path="/retail/invoices/new" element={<InvoicesPage />} />
                  <Route path="/retail/invoices/:id" element={<InvoiceDetailPage />} />
                  <Route path="/retail/invoices/:id/edit" element={<InvoicesPage />} />
                  <Route path="/retail/pos" element={<PosPage />} />
                  <Route path="/retail/opening-stock" element={<OpeningStockPage />} />
                  <Route path="/retail/quotations" element={<QuotationsPage />} />
                  <Route path="/retail/quotations/new" element={<QuotationsPage />} />
                  <Route path="/retail/orders" element={<SalesOrdersPage />} />
                  <Route path="/retail/orders/new" element={<SalesOrdersPage />} />
                  <Route path="/retail/returns" element={<SalesReturnsPage />} />
                  <Route path="/retail/returns/new" element={<SalesReturnsPage />} />
                  <Route path="/retail/returns/:id" element={<SalesReturnDetailPage />} />
                  <Route path="/retail/exchanges" element={<ProductExchangesPage />} />
                  <Route path="/retail/exchanges/new" element={<ProductExchangesPage />} />
                  <Route path="/purchasing/exchanges" element={<SupplierExchangesPage />} />
                  <Route path="/purchasing/exchanges/new" element={<SupplierExchangesPage />} />
                  <Route path="/retail/receipts" element={<CustomerReceiptsPage />} />
                  <Route path="/retail/salesman-commissions" element={<SalesmanCommissionsPage />} />
                  <Route path="/accounting/recurring-journals" element={<RecurringJournalsPage />} />
                  <Route path="/retail/receipts/new" element={<CustomerReceiptsPage />} />
                  <Route path="/retail/receipts/:id" element={<CustomerReceiptDetailPage />} />
                  <Route path="/retail/customer-advances" element={<CustomerAdvancesPage />} />
                  <Route path="/retail/customer-advances/new" element={<CustomerAdvancesPage />} />
                  <Route path="/retail/transfers" element={<TransfersPage />} />
                  <Route path="/retail/transfers/new" element={<TransfersPage />} />
                  <Route path="/retail/adjustments" element={<AdjustmentsPage />} />
                  <Route path="/retail/adjustments/new" element={<AdjustmentsPage />} />
                  <Route path="/retail/delivery-notes" element={<DeliveryNotesPage />} />
                  <Route path="/retail/delivery-notes/new" element={<DeliveryNotesPage />} />
                  <Route path="/retail/stock-counts" element={<StockCountsPage />} />
                  <Route path="/retail/stock-counts/new" element={<StockCountsPage />} />
                  <Route path="/retail/cost-layers" element={<CostLayersPage />} />
                  <Route path="/retail/batches" element={<BatchesPage />} />
                  <Route path="/retail/nrv-assessments" element={<InventoryNrvPage />} />
                  <Route path="/retail/nrv-assessments/new" element={<InventoryNrvPage />} />
                  <Route path="/price-lists" element={<PriceListsPage />} />
                  <Route path="/price-lists/new" element={<PriceListsPage />} />
                  <Route path="/price-lists/:id/edit" element={<PriceListsPage />} />
                  <Route path="/purchasing/orders" element={<PurchaseOrdersPage />} />
                  <Route path="/purchasing/orders/new" element={<PurchaseOrdersPage />} />
                  <Route path="/purchasing/invoices" element={<PurchaseInvoicesPage />} />
                  <Route path="/purchasing/invoices/new" element={<PurchaseInvoicesPage />} />
                  <Route path="/purchasing/invoices/:id" element={<PurchaseInvoiceDetailPage />} />
                  <Route path="/purchasing/invoices/:id/edit" element={<PurchaseInvoicesPage />} />
                  <Route path="/purchasing/returns" element={<PurchaseReturnsPage />} />
                  <Route path="/purchasing/returns/new" element={<PurchaseReturnsPage />} />
                  <Route path="/purchasing/payments" element={<SupplierPaymentsPage />} />
                  <Route path="/purchasing/payments/new" element={<SupplierPaymentsPage />} />
                  <Route path="/purchasing/payments/:id" element={<SupplierPaymentDetailPage />} />
                  <Route path="/purchasing/supplier-advances" element={<SupplierAdvancesPage />} />
                  <Route path="/purchasing/supplier-advances/new" element={<SupplierAdvancesPage />} />
                  <Route path="/purchasing/rfqs" element={<RFQsPage />} />
                  <Route path="/purchasing/rfqs/new" element={<RFQsPage />} />
                  <Route path="/purchasing/goods-receipts" element={<GoodsReceiptsPage />} />
                  <Route path="/purchasing/goods-receipts/new" element={<GoodsReceiptsPage />} />
                  <Route path="/purchasing/branch-policies" element={<BranchPurchasePoliciesPage />} />
                  <Route path="/purchasing/branch-policies/new" element={<BranchPurchasePoliciesPage />} />
                  <Route path="/reports/purchase-analytics" element={<PurchaseAnalyticsPage />} />
                  <Route path="/reports/income-statement" element={<IncomeStatementPage />} />
                  <Route path="/reports/balance-sheet" element={<BalanceSheetPage />} />
                  <Route
                    path="/reports/medical-receivables-aging"
                    element={<MedicalReceivablesAgingPage />}
                  />
                  <Route path="/alerts" element={<AlertsPage />} />
                  <Route path="/alerts/tax-settings" element={<AlertsPage />} />
                  <Route path="/reports/sales-analysis" element={<SalesAnalysisPage />} />
                  <Route path="/reports/sales-by-product" element={<SalesByProductPage />} />
                  <Route path="/reports/sales-by-customer" element={<SalesByCustomerPage />} />
                  <Route path="/reports/sales-by-period" element={<SalesByPeriodPage />} />
                  <Route path="/reports/stock" element={<StockReportPage />} />
                  <Route path="/reports/batch-reconciliation" element={<BatchReconciliationPage />} />
                  {/* المقارنة اندمجت داخل شاشتي قائمة الدخل والميزانية بخانة «سنة مقارنة»، فالروابط القديمة تحوّل للأصل. */}
                  <Route path="/reports/income-statement-comparison" element={<Navigate to="/reports/income-statement" replace />} />
                  <Route path="/reports/balance-sheet-comparison" element={<Navigate to="/reports/balance-sheet" replace />} />
                  <Route path="/reports/cash-flow" element={<CashFlowPage />} />
                  <Route path="/reports/cash-flow-indirect" element={<CashFlowIndirectPage />} />
                  <Route path="/reports/equity-statement" element={<EquityStatementPage />} />
                  <Route path="/reports/ratios" element={<RatiosPage />} />
                  <Route path="/reports/working-capital" element={<WorkingCapitalPage />} />
                  <Route path="/reports/period-comparison" element={<PeriodComparisonPage />} />
                  <Route path="/reports/payroll-tax" element={<PayrollTaxPage />} />
                  <Route path="/reports/salary-increases" element={<SalaryIncreasesReportPage />} />
                  <Route path="/reports/doctor-revenue" element={<DoctorRevenuePage />} />
                  <Route path="/reports/employee-earnings" element={<EmployeeEarningsPage />} />
                  <Route path="/reports/bonus-report" element={<BonusReportPage />} />
                  <Route path="/reports/overtime-sheet" element={<OvertimeSheetPage />} />
                  <Route path="/reports/allowance-sheet" element={<AllowanceSheetPage />} />
                  <Route path="/reports/salary-increase-report" element={<SalaryIncreaseReportPage />} />
                  <Route path="/reports/payroll-cycle-report" element={<PayrollCycleReportPage />} />
                  <Route path="/reports/insurance-wage-report" element={<InsuranceWageReportPage />} />
                  <Route path="/reports/signature-sheets" element={<SignatureSheetsPage />} />
                  <Route path="/reports/social-insurance" element={<SocialInsurancePage />} />
                  <Route path="/reports/sales-tax" element={<SalesTaxPage />} />
                  <Route path="/reports/general-ledger" element={<GeneralLedgerPage />} />
                  <Route path="/reports/statement" element={<StatementPage />} />
                  {/* كشوف الحساب القديمة: مسارات حيّة بتحوّل للشاشة الموحّدة
                      بنوع طرفها، فلا رابط قديم بيوصل لصفحة فاضية. */}
                  <Route path="/reports/partner-statement" element={<StatementRedirect party="partner" />} />
                  <Route path="/reports/patient-statement" element={<StatementRedirect party="patient" />} />
                  <Route
                    path="/reports/subcontractor-statement"
                    element={<StatementRedirect party="subcontractor" />}
                  />
                  {/* بقية المسارات اللى اتشالت/اتوحّدت (٢٧/١٢): كل واحد بيحوّل
                      لبديله بنفس بارامترات الرابط — مفيش رابط قديم بيموت. */}
                  <Route path="/reports/ar-aging" element={<LegacyRedirect to="/reports/unified-aging" />} />
                  <Route path="/reports/ap-aging" element={<LegacyRedirect to="/reports/unified-aging" />} />
                  <Route path="/retail/stock" element={<LegacyRedirect to="/reports/stock" />} />
                  <Route
                    path="/retail/stock-movements"
                    element={<LegacyRedirect to="/reports/stock-ledger" />}
                  />
                  <Route
                    path="/reports/trial-balance-comparison"
                    element={<LegacyRedirect to="/accounting/trial-balance" />}
                  />
                  <Route
                    path="/contracting/cost-report"
                    element={<LegacyRedirect to="/reports/project-profitability" />}
                  />
                  <Route
                    path="/hr/annual-ledger"
                    element={<LegacyRedirect to="/reports/statement" params={{ party: "employee" }} />}
                  />
                  {/* تقارير الأصول بقت تابّات جوه سجل الأصول نفسه. */}
                  <Route path="/assets/reports" element={<LegacyRedirect to="/assets/register" />} />
                  <Route path="/reports/control-account-gaps" element={<ControlAccountGapsPage />} />
                  <Route path="/reports/reorder-suggestions" element={<ReorderSuggestionsPage />} />
                  <Route
                    path="/reports/inventory-book-value-reconciliation"
                    element={<InventoryBookValueReconciliationPage />}
                  />
                  <Route path="/reports/partners-movements" element={<PartnersMovementsPage />} />
                  <Route path="/reports/analytical-expenses" element={<AnalyticalExpensesPage />} />
                  <Route path="/reports/fx-reclass-review" element={<FxReclassReviewPage />} />
                  <Route
                    path="/reports/purchase-price-variance"
                    element={<PurchasePriceVariancePage />}
                  />
                  <Route path="/reports/top-suppliers" element={<TopSuppliersPage />} />
                  <Route path="/reports/stock-ledger" element={<StockLedgerPage />} />
                  <Route path="/reports/sales-by-invoice" element={<SalesByInvoicePage />} />
                  <Route path="/reports/unified-aging" element={<UnifiedAgingPage />} />
                  <Route path="/reports/period-depreciation" element={<PeriodDepreciationPage />} />
                  <Route path="/reports/custody-petty-cash-aging" element={<CustodyPettyCashAgingPage />} />
                  <Route path="/reports/activity-profitability" element={<ActivityProfitabilityPage />} />
                  <Route path="/reports/dead-stock" element={<DeadStockPage />} />
                  <Route path="/reports/inventory-turnover" element={<InventoryTurnoverPage />} />
                  <Route path="/reports/project-profitability" element={<ProjectProfitabilityPage />} />
                  <Route
                    path="/reports/service-contract-profitability"
                    element={<ServiceContractProfitabilityPage />}
                  />
                  <Route path="/reports/owner-profitability" element={<OwnerProfitabilityPage />} />
                  <Route path="/reports/subcontractor-payables" element={<SubcontractorPayablesPage />} />
                  <Route path="/cost-centers" element={<CostCentersPage />} />
                  <Route path="/cost-centers/new" element={<CostCentersPage />} />
                  <Route path="/cost-centers/:id/edit" element={<CostCentersPage />} />
                  <Route path="/accounting/accounts" element={<ChartOfAccountsPage />} />
                  <Route path="/accounting/account-mapping" element={<AccountMappingPage />} />
                  <Route path="/accounting/journals" element={<JournalsPage />} />
                  <Route path="/accounting/journals/new" element={<JournalsPage />} />
                  <Route path="/documents/:docType/:id" element={<SourceDocumentPage />} />
                  <Route path="/accounting/trial-balance" element={<TrialBalancePage />} />
                  <Route path="/accounting/fiscal-years" element={<FiscalYearsPage />} />
                  <Route path="/accounting/pre-close" element={<PreClosePage />} />
                  <Route path="/accounting/opening-entry" element={<OpeningEntryPage />} />
                  <Route path="/currency" element={<CurrencyPage />} />
                  <Route path="/currency/new" element={<CurrencyPage />} />
                  <Route path="/budgets" element={<BudgetsPage />} />
                  <Route path="/budgets/grid" element={<BudgetsPage />} />
                  <Route path="/tax/vat-return" element={<VatReturnPage />} />
                  <Route path="/tax/vat-return/new" element={<VatReturnPage />} />
                  <Route path="/tax/withholding" element={<WithholdingPage />} />
                  <Route path="/tax/tax-codes" element={<TaxCodesPage />} />
                  <Route path="/tax/tax-codes/new" element={<TaxCodesPage />} />
                  <Route path="/integrations/e-invoice" element={<EInvoicePage />} />
                  <Route path="/integrations/zakat" element={<ZakatPage />} />
                  <Route path="/integrations/zakat/new" element={<ZakatPage />} />
                  <Route path="/integrations/fingerprint" element={<FingerprintPage />} />
                  <Route path="/petty_cash" element={<PettyCashPage />} />
                  <Route path="/petty_cash/new" element={<PettyCashPage />} />
                  <Route path="/cash_commitments" element={<CashCommitmentsPage />} />
                  <Route path="/cash_commitments/new" element={<CashCommitmentsPage />} />
                  <Route path="/procurement/requisitions" element={<RequisitionsPage />} />
                  <Route path="/procurement/requisitions/new" element={<RequisitionsPage />} />
                  <Route path="/procurement/landed-costs" element={<LandedCostsPage />} />
                  <Route path="/procurement/landed-costs/new" element={<LandedCostsPage />} />
                  <Route path="/procurement/customer-refunds" element={<CustomerRefundsPage />} />
                  <Route path="/procurement/customer-refunds/new" element={<CustomerRefundsPage />} />
                  <Route path="/procurement/supplier-refunds" element={<SupplierRefundsPage />} />
                  <Route path="/procurement/supplier-refunds/new" element={<SupplierRefundsPage />} />
                  <Route path="/procurement/service-acceptances" element={<ServiceAcceptancesPage />} />
                  <Route path="/procurement/service-acceptances/new" element={<ServiceAcceptancesPage />} />
                  <Route path="/warehouses/warehouses" element={<WarehousesPage />} />
                  <Route path="/warehouses/warehouses/new" element={<WarehousesPage />} />
                  <Route path="/warehouses/transfers" element={<WarehouseTransfersPage />} />
                  <Route path="/warehouses/transfers/new" element={<WarehouseTransfersPage />} />
                  <Route path="/approvals/requests" element={<ApprovalsRequestsPage />} />
                  <Route path="/approvals/requests/new" element={<ApprovalsRequestsPage />} />
                  <Route path="/approvals/discount-policy" element={<DiscountPolicyPage />} />
                  <Route path="/assets/movements" element={<AssetsTransfersPage />} />
                  <Route path="/assets/movements/new" element={<AssetsTransfersPage />} />
                  <Route path="/assets/physical-counts" element={<AssetsPhysicalCountsPage />} />
                  <Route path="/assets/physical-counts/new" element={<AssetsPhysicalCountsPage />} />
                  <Route path="/audit-log" element={<RequirePerm perm="audit:view"><AuditLogPage /></RequirePerm>} />
                  <Route path="/backup" element={<RequirePerm perm="backup:view"><BackupPage /></RequirePerm>} />
                  <Route
                    path="/backup/company"
                    element={<RequirePerm perm="backup:manage"><CompanyBackupsPage /></RequirePerm>}
                  />
                  <Route path="/reconciliation" element={<ReconciliationPage />} />
                  <Route path="/reconciliation/new" element={<ReconciliationPage />} />
                  <Route path="/cheques" element={<ChequesPage />} />
                  <Route path="/cheques/new" element={<ChequesPage />} />
                  <Route path="/assets/register" element={<AssetsRegisterPage />} />
                  <Route path="/assets/register/new" element={<AssetsRegisterPage />} />
                  <Route path="/assets/depreciation" element={<AssetsDepreciationPage />} />
                  <Route path="/assets/depreciation/run" element={<AssetsDepreciationPage />} />
                  <Route path="/assets/insurance-claims" element={<AssetsInsuranceClaimsPage />} />
                  <Route path="/assets/insurance-claims/new" element={<AssetsInsuranceClaimsPage />} />
                  <Route path="/hr/employees" element={<EmployeesPage />} />
                  <Route path="/hr/employees/new" element={<EmployeesPage />} />
                  <Route path="/hr/employees/:id/edit" element={<EmployeesPage />} />
                  <Route path="/hr/departments" element={<DepartmentsPage />} />
                  <Route path="/hr/departments/new" element={<DepartmentsPage />} />
                  <Route path="/hr/departments/:id/edit" element={<DepartmentsPage />} />
                  <Route path="/hr/job-grades" element={<JobGradesPage />} />
                  <Route path="/hr/job-grades/new" element={<JobGradesPage />} />
                  <Route path="/hr/job-grades/:id/edit" element={<JobGradesPage />} />
                  <Route path="/hr/job-positions" element={<JobPositionsPage />} />
                  <Route path="/hr/job-positions/new" element={<JobPositionsPage />} />
                  <Route path="/hr/job-positions/:id/edit" element={<JobPositionsPage />} />
                  <Route path="/hr/leave-policy" element={<LeavePolicyPage />} />
                  <Route path="/hr/leave-policy/edit" element={<LeavePolicyPage />} />
                  <Route path="/hr/attendance" element={<AttendancePage />} />
                  <Route path="/hr/attendance/new" element={<AttendancePage />} />
                  <Route path="/hr/leave-provision" element={<LeaveProvisionPage />} />
                  <Route path="/hr/eos-provision" element={<EosProvisionPage />} />
                  <Route path="/hr/leave" element={<LeavePage />} />
                  <Route path="/hr/leave/new" element={<LeavePage />} />
                  <Route path="/hr/payroll" element={<PayrollPage />} />
                  <Route path="/hr/payroll/new" element={<PayrollPage />} />
                  <Route path="/hr/payroll-components" element={<PayrollComponentsPage />} />
                  <Route
                    path="/hr/payroll-components/new"
                    element={<PayrollComponentFormPage mode="new" />}
                  />
                  <Route
                    path="/hr/payroll-components/:id/edit"
                    element={<PayrollComponentFormPage mode="edit" />}
                  />
                  <Route
                    path="/hr/payroll-components/assign"
                    element={<ComponentAssignPage />}
                  />
                  {/* بند واحد لكل إعدادات المرتبات — تابات جواه (٢٨/١٢). */}
                  <Route path="/hr/payroll-settings" element={<PayrollSettingsPage />} />
                  <Route path="/hr/insurance" element={<InsurancePage />} />
                  <Route path="/hr/tax-settings" element={<TaxSettingsPage />} />
                  <Route path="/hr/payslips" element={<PayslipsPage />} />
                  <Route path="/hr/rules" element={<RulesPage />} />
                  <Route path="/hr/rules/new" element={<RulesPage />} />
                  <Route path="/hr/settlements" element={<SettlementsPage />} />
                  <Route path="/hr/settlements/new" element={<SettlementsPage />} />
                  <Route path="/hr/insurance-settlements" element={<InsuranceSettlementsPage />} />
                  <Route path="/hr/insurance-settlements/new" element={<InsuranceSettlementsPage />} />
                  <Route path="/hr/loans" element={<LoansPage />} />
                  <Route path="/hr/loans/new" element={<LoansPage />} />
                  <Route path="/hr/recruitment" element={<RecruitmentPage />} />
                  <Route path="/hr/recruitment/new" element={<RecruitmentPage />} />
                  <Route path="/hr/salary-increases" element={<SalaryIncreasesPage />} />
                  <Route path="/hr/salary-increases/new" element={<SalaryIncreasesPage />} />
                  <Route path="/hr/end-of-service" element={<EndOfServicePage />} />
                  <Route path="/hr/end-of-service/new" element={<EndOfServicePage />} />
                  <Route path="/hr/bonus-runs" element={<BonusRunsPage />} />
                  <Route path="/hr/bonus-runs/new" element={<BonusRunsPage />} />
                  <Route path="/hr/holiday-allowances" element={<HolidayAllowancesPage />} />
                  <Route path="/hr/disciplinary" element={<DisciplinaryPage />} />
                  <Route path="/hr/disciplinary/new" element={<DisciplinaryPage />} />
                  <Route path="/hr/business-trips" element={<BusinessTripsPage />} />
                  <Route path="/hr/business-trips/new" element={<BusinessTripsPage />} />
                  <Route path="/treasury" element={<TreasuryPage />} />
                  <Route path="/treasury/transfers" element={<TreasuryPage />} />
                  <Route path="/treasury/transfers/new" element={<TreasuryPage />} />
                  <Route path="/treasury/movements" element={<TreasuryPage />} />
                  <Route path="/treasury/movements/new" element={<TreasuryPage />} />
                  <Route path="/treasury/accounts" element={<TreasuryPage />} />
                  <Route path="/treasury/accounts/new" element={<TreasuryPage />} />
                  <Route path="/treasury/fx" element={<TreasuryPage />} />
                  <Route path="/treasury/fx/new" element={<TreasuryPage />} />
                  <Route path="/treasury/daily-closing" element={<TreasuryDailyClosingPage />} />
                  <Route path="/custody" element={<CustodyPage />} />
                  <Route path="/custody/new" element={<CustodyPage />} />
                  <Route path="/accruals" element={<AccrualsPage />} />
                  <Route path="/accruals/new" element={<AccrualsPage />} />
                  <Route path="/prepaid" element={<PrepaidPage />} />
                  <Route path="/prepaid/new" element={<PrepaidPage />} />
                  <Route path="/prepaid/scenarios" element={<PrepaidScenariosPage />} />
                  <Route path="/import-export" element={<ImportExportPage />} />
                  <Route path="/partners" element={<PartnersPage />} />
                  <Route path="/parties" element={<PartiesPage />} />
                  <Route path="/services/contracts" element={<ServiceContractsPage />} />
                  <Route path="/services/contracts/new" element={<ServiceContractsPage />} />
                  <Route path="/services/dues" element={<ServiceDuesPage />} />
                  <Route path="/services/orders" element={<ServiceOrdersPage />} />
                  <Route path="/services/orders/new" element={<ServiceOrdersPage />} />
                  <Route path="/services/reports" element={<ServiceReportsPage />} />
                  <Route path="/logistics/waybills" element={<WaybillsPage />} />
                  <Route path="/logistics/waybills/new" element={<WaybillsPage />} />
                  <Route path="/logistics/waybills/from-shipment" element={<WaybillFromShipmentPage />} />
                  <Route path="/logistics/route-prices" element={<RoutePricesPage />} />
                  <Route path="/logistics/commission-types" element={<CommissionTypesPage />} />
                  <Route path="/foreigntrade/shipments" element={<TradeShipmentsPage />} />
                  <Route path="/foreigntrade/shipments/new" element={<TradeShipmentFormPage />} />
                  <Route path="/foreigntrade/shipments/:id" element={<TradeShipmentDetailPage />} />
                  <Route path="/foreigntrade/shipments/:id/edit" element={<TradeShipmentFormPage />} />
                  <Route path="/foreigntrade/lcs" element={<TradeLettersOfCreditPage />} />
                  <Route path="/foreigntrade/lcs/new" element={<TradeLettersOfCreditPage />} />
                  <Route path="/foreigntrade/lcs/:id/edit" element={<TradeLettersOfCreditPage />} />
                  <Route path="/foreigntrade/customs" element={<TradeCustomsPage />} />
                  <Route path="/foreigntrade/lc-margins" element={<LcMarginsPage />} />
                  <Route path="/foreigntrade/cost-payments" element={<ShipmentCostPaymentsPage />} />
                  <Route path="/foreigntrade/profitability" element={<TradeProfitabilityPage />} />
                  <Route path="/logistics/owner-settlements" element={<OwnerSettlementsPage />} />
                  <Route path="/logistics/owner-settlements/new" element={<OwnerSettlementsPage />} />
                  <Route path="/logistics/owner-settlements/movements" element={<OwnerSettlementsPage />} />
                  <Route path="/logistics/claims" element={<LogisticsClaimsPage />} />
                  <Route path="/logistics/vehicles" element={<VehiclesPage />} />
                  <Route path="/logistics/reports" element={<LogisticsReportsPage />} />
                  <Route path="/logistics/shipments" element={<ShipmentsPage />} />
                  <Route path="/logistics/cities" element={<CitiesPage />} />
                  <Route path="/logistics/owners" element={<OwnerProfilesPage />} />
                  <Route path="/logistics/trips" element={<TripsPage />} />
                  <Route path="/logistics/trip-profitability" element={<TripProfitabilityPage />} />
                  <Route path="/logistics/waybill-profit" element={<WaybillProfitPage />} />
                  <Route path="/logistics/owners-aging" element={<OwnersAgingPage />} />
                  <Route path="/logistics/shipper-collections" element={<ShipperCollectionsPage />} />
                  <Route path="/cartrade/vehicles" element={<CartradeVehiclesPage />} />
                  <Route path="/cartrade/purchases" element={<CartradeVehiclesPage />} />
                  <Route path="/cartrade/sales" element={<CartradeVehiclesPage />} />
                  <Route path="/cartrade/expenses" element={<CartradeExpensesPage />} />
                  <Route path="/cartrade/reservations" element={<CartradeReservationsPage />} />
                  <Route path="/cartrade/profitability" element={<CartradeProfitabilityPage />} />
                  <Route path="/cartrade/installments" element={<CartradeInstallmentsPage />} />
                  <Route path="/cartrade/trade-ins" element={<CartradeTradeInsPage />} />
                  <Route path="/medical/doctors" element={<DoctorsPage />} />
                  <Route path="/medical/patients" element={<PatientsPage />} />
                  <Route path="/medical/patients/new" element={<PatientsPage />} />
                  <Route path="/medical/appointments" element={<AppointmentsPage />} />
                  <Route path="/medical/appointments/new" element={<AppointmentsPage />} />
                  <Route path="/medical/visits" element={<VisitsPage />} />
                  <Route path="/medical/visits/new" element={<VisitsPage />} />
                  <Route path="/medical/invoices" element={<MedicalInvoicesPage />} />
                  <Route path="/medical/claims" element={<ClaimsPage />} />
                  <Route path="/medical/packages" element={<MedicalPackagesPage />} />
                  <Route path="/medical/patient-packages" element={<PatientPackagesPage />} />
                  <Route path="/medical/patient-advances" element={<PatientAdvancesPage />} />
                  <Route
                    path="/medical/insurance-opening-receivables"
                    element={<InsuranceOpeningReceivablesPage />}
                  />
                  <Route path="/medical/claims-provisions" element={<ClaimsProvisionsPage />} />
                  <Route path="/contracting/penalty-settlements" element={<PenaltySettlementsPage />} />
                  <Route path="/contracting/penalty-settlements/new" element={<PenaltySettlementsPage />} />
                  <Route path="/contracting/projects" element={<ContractingProjectsPage />} />
                  <Route path="/contracting/projects/new" element={<ContractingProjectsPage />} />
                  <Route path="/contracting/contracts" element={<ContractingContractsPage />} />
                  <Route path="/contracting/contracts/new" element={<ContractingContractsPage />} />
                  <Route path="/contracting/boq" element={<BoqPage />} />
                  <Route path="/contracting/boq/new" element={<BoqPage />} />
                  <Route path="/contracting/subcontractors" element={<SubcontractorsPage />} />
                  <Route path="/contracting/subcontractors/new" element={<SubcontractorsPage />} />
                  <Route path="/contracting/sub-contracts" element={<SubContractsPage />} />
                  <Route path="/contracting/sub-contracts/new" element={<SubContractsPage />} />
                  <Route path="/contracting/sub-payments" element={<SubPaymentsPage />} />
                  <Route path="/contracting/sub-payments/new" element={<SubPaymentsPage />} />
                  <Route path="/contracting/retention-releases" element={<RetentionReleasesPage />} />
                  <Route path="/contracting/retention-releases/new" element={<RetentionReleasesPage />} />
                  <Route path="/contracting/sub-certificates" element={<CertificatesPage />} />
                  <Route path="/contracting/sub-certificates/new" element={<CertificatesPage />} />
                  <Route path="/contracting/billings/adjustments" element={<BillingAdjustmentsPage />} />
                  <Route path="/contracting/billings" element={<BillingsPage />} />
                  <Route path="/contracting/billings/new" element={<BillingsPage />} />
                  <Route path="/contracting/material-issues" element={<MaterialIssuesPage />} />
                  <Route path="/contracting/material-issues/new" element={<MaterialIssuesPage />} />
                  <Route path="/contracting/material-losses" element={<MaterialLossesPage />} />
                  <Route path="/contracting/material-losses/new" element={<MaterialLossesPage />} />
                  <Route path="/contracting/resource-costs" element={<ResourceCostsPage />} />
                  <Route path="/contracting/resource-costs/new" element={<ResourceCostsPage />} />
                  <Route
                    path="/contracting/material-issue-returns"
                    element={<MaterialIssueReturnsPage />}
                  />
                  <Route path="/contracting/expenses" element={<ExpensesPage />} />
                  <Route path="/contracting/expenses/new" element={<ExpensesPage />} />
                  <Route path="/restaurant/menu-items" element={<MenuItemsPage />} />
                  <Route path="/restaurant/orders" element={<RestaurantOrdersPage />} />
                  <Route path="/restaurant/orders/new" element={<RestaurantOrderNewPage />} />
                  <Route path="/restaurant/orders/:id" element={<RestaurantOrderDetailPage />} />
                  <Route path="/restaurant/reports/activity" element={<RestaurantActivityPage />} />
                  <Route path="/permissions/roles" element={<RequirePerm perm="permissions:manage"><RolesPage /></RequirePerm>} />
                  <Route path="/permissions/roles/new" element={<RequirePerm perm="permissions:manage"><RolesPage /></RequirePerm>} />
                  <Route path="/permissions/roles/:id/edit" element={<RequirePerm perm="permissions:manage"><RolesPage /></RequirePerm>} />
                  <Route path="/core/companies" element={<RequirePerm perm="core:view"><CompaniesPage /></RequirePerm>} />
                  <Route path="/users" element={<RequirePerm perm="core:manage"><UsersPage /></RequirePerm>} />
                  <Route path="/email-log" element={<RequirePerm perm="core:manage"><EmailLogPage /></RequirePerm>} />
                    <Route path="*" element={<NotFound />} />
                </Routes>
              </Suspense>
            </Shell>
          </RequireAuth>
        }
      />
    </Routes>
  );
}
