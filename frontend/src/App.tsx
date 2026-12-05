import { useEffect, useMemo, useState, type ReactNode } from "react";
import {
  Link,
  Navigate,
  NavLink,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  type Branch,
  type Company,
  type MenuItem,
} from "./api";
import { useAuth } from "./auth";
import { usePermissions } from "./permissions";
import { groupMenus, isMenuVisible, KNOWN_ROUTES } from "./nav";
import DashboardPage from "./pages/Dashboard";
import InvoicesPage from "./pages/Invoices";
import JournalsPage from "./pages/Journals";
import LoginPage from "./pages/Login";
import ModulesPage from "./pages/Modules";
import PartnersPage from "./pages/Partners";
import PosPage from "./pages/Pos";
import ProductsPage from "./pages/Products";
import PurchaseInvoicesPage from "./pages/PurchaseInvoices";
import PurchaseOrdersPage from "./pages/PurchaseOrders";
import PurchaseReturnsPage from "./pages/PurchaseReturns";
import QuotationsPage from "./pages/Quotations";
import SalesOrdersPage from "./pages/SalesOrders";
import SalesReturnsPage from "./pages/SalesReturns";
import CustomerReceiptsPage from "./pages/CustomerReceipts";
import SupplierPaymentsPage from "./pages/SupplierPayments";
import TransfersPage from "./pages/Transfers";
import FiscalYearsPage from "./pages/FiscalYears";
import AdjustmentsPage from "./pages/Adjustments";
import {
  ArAgingPage,
  BalanceSheetPage,
  IncomeStatementPage,
  SalesByCustomerPage,
  SalesByPeriodPage,
  SalesByProductPage,
  StockReportPage,
} from "./pages/Reports";
import {
  AnalyticalExpensesPage,
  ApAgingPage,
  BalanceSheetComparisonPage,
  CashFlowPage,
  GeneralLedgerPage,
  IncomeStatementComparisonPage,
  PartnerStatementPage,
  PayrollTaxPage,
  RatiosPage,
  SalesTaxPage,
  SocialInsurancePage,
  TrialBalanceComparisonPage,
  PurchaseAnalyticsPage,
} from "./pages/reports";
import SetupPage from "./pages/Setup";
import StockPage from "./pages/Stock";
import PriceListsPage from "./pages/PriceLists";
import DeliveryNotesPage from "./pages/DeliveryNotes";
import StockCountsPage from "./pages/StockCounts";
import StockMovementsPage from "./pages/StockMovements";
import BatchesPage from "./pages/Batches";
import RFQsPage from "./pages/RFQs";
import {
  ContractsPage,
  MenuItemsPage,
  RestaurantOrdersPage,
  ServiceOrdersPage,
  ShipmentsPage,
  TripsPage,
  VehiclesPage,
} from "./pages/Stubs";
import {
  AppointmentsPage,
  ClaimsPage,
  InvoicesPage as MedicalInvoicesPage,
  PatientsPage,
  VisitsPage,
} from "./pages/medical";
import RolesPage from "./pages/Roles";
import {
  BillingsPage,
  BoqPage,
  ContractsPage as ContractingContractsPage,
  CostReportPage,
  ExpensesPage,
  MaterialIssuesPage,
  ProjectsPage as ContractingProjectsPage,
  SubContractsPage,
  SubcontractorsPage,
  SubPaymentsPage,
} from "./pages/contracting";
import {
  AttendancePage,
  EmployeesPage,
  LeavePage,
  LoansPage,
  PayrollPage,
  RulesPage,
  SettlementsPage,
} from "./pages/hr";
import {
  DepreciationPage as AssetsDepreciationPage,
  RegisterPage as AssetsRegisterPage,
  ReportsPage as AssetsReportsPage,
  TransfersPage as AssetsTransfersPage,
  PhysicalCountsPage as AssetsPhysicalCountsPage,
} from "./pages/assets";
import { PettyCashPage } from "./pages/petty_cash";
import { CashCommitmentsPage } from "./pages/cash_commitments";
import RequisitionsPage from "./pages/procurement/Requisitions";
import LandedCostsPage from "./pages/procurement/LandedCosts";
import CustomerRefundsPage from "./pages/procurement/CustomerRefunds";
import SupplierRefundsPage from "./pages/procurement/SupplierRefunds";
import ServiceAcceptancesPage from "./pages/procurement/ServiceAcceptances";
import WarehousesPage from "./pages/warehouses/Warehouses";
import WarehouseTransfersPage from "./pages/warehouses/Transfers";
import { RequestsPage as ApprovalsRequestsPage, DiscountPolicyPage } from "./pages/approvals";
import { AccrualsPage, PrepaidPage } from "./pages/accruals";
import { AlertsPage } from "./pages/alerts";
import AuditLogPage from "./pages/audit/AuditLog";
import BackupPage from "./pages/backup/Backup";
import { CustodyPage } from "./pages/custody";
import { CostCentersPage } from "./pages/cost_centers";
import { ImportExportPage } from "./pages/import_export";
import TreasuryPage from "./pages/Treasury";
import ReconciliationPage from "./pages/reconciliation/Reconciliation";
import ChequesPage from "./pages/cheques/Cheques";
import TrialBalancePage from "./pages/TrialBalance";
import { CurrencyPage } from "./pages/currency";
import { BudgetsPage } from "./pages/budgets";
import { VatReturnPage, WithholdingPage, TaxCodesPage } from "./pages/tax";
import { OpeningEntryPage } from "./pages/accounting/OpeningEntry";
import UserPanelPage from "./pages/UserPanel";
import { Loading } from "./components/ui";

const NAV_OPEN_KEY = "erp_nav_open";

function RequireAuth({ children }: { children: ReactNode }) {
  const { user, token, loading } = useAuth();
  const location = useLocation();
  if (loading) return <Loading label="جارٍ التحقق من الجلسة…" />;
  if (!token || !user) return <Navigate to="/login" replace state={{ from: location }} />;
  if (companyIdOf(user) == null) return <Navigate to="/setup" replace />;
  return <>{children}</>;
}

function Shell({ children }: { children: ReactNode }) {
  const { user, logout } = useAuth();
  const { hasPerm, roles } = usePermissions();
  const navigate = useNavigate();
  const location = useLocation();
  const companyId = companyIdOf(user);
  const [menus, setMenus] = useState<MenuItem[]>([]);
  // القوائم تُحمَّل من الخادم — قبل وصولها تُعرض أسطر هيكلية ثابتة
  // بدل قائمة فارغة تومض ثم تتبدل (وميض أول تحميل).
  const [menusLoaded, setMenusLoaded] = useState(false);
  const [companyName, setCompanyName] = useState<string>("");
  const [branches, setBranches] = useState<Branch[]>([]);
  const [userMenuOpen, setUserMenuOpen] = useState(false);
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>(() => {
    try {
      const raw = localStorage.getItem(NAV_OPEN_KEY);
      return raw ? (JSON.parse(raw) as Record<string, boolean>) : {};
    } catch {
      return {};
    }
  });

  useEffect(() => {
    if (!companyId) return;
    setMenusLoaded(false);
    apiGet<MenuItem[]>(`/modules/my-menus/?company=${companyId}`)
      .then(setMenus)
      .catch(() => setMenus([]))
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
      .then(setBranches)
      .catch(() => setBranches([]));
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
    const active = groups.find((g) =>
      g.items.some((it) => it.path === location.pathname),
    );
    if (active) {
      setOpenGroups((prev) =>
        prev[active.key] ? prev : { ...prev, [active.key]: true },
      );
    }
  }, [location.pathname, groups]);

  const toggleGroup = (key: string) =>
    setOpenGroups((prev) => ({ ...prev, [key]: !prev[key] }));

  const onLogout = () => {
    logout();
    navigate("/login", { replace: true });
  };

  const displayName = user?.first_name || user?.username || "مستخدم";
  const primaryRole = roles[0] ?? user?.role ?? "مستخدم";

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">ERP-v3</div>
        <nav className="nav">
          <NavLink to="/" end>
            لوحة التحكم
          </NavLink>
          {!menusLoaded ? (
            <div className="nav-skeleton" aria-hidden="true">
              {[0, 1, 2, 3, 4, 5].map((i) => (
                <div key={i} className="nav-skeleton-bar" />
              ))}
            </div>
          ) : (
            groups.map((g) => (
              <div key={g.key} className="nav-group">
                <button
                  type="button"
                  className="nav-group-toggle"
                  aria-expanded={!!openGroups[g.key]}
                  onClick={() => toggleGroup(g.key)}
                >
                  <span>{g.label}</span>
                  <span className={`caret${openGroups[g.key] ? " open" : ""}`}>▾</span>
                </button>
                {openGroups[g.key] && (
                  <div className="nav-group-items">
                    {g.items.map((m) => (
                      <NavLink key={m.key} to={m.path}>
                        {m.label_ar}
                      </NavLink>
                    ))}
                  </div>
                )}
              </div>
            ))
          )}
        </nav>
      </aside>
      <div className="main">
        <header className="topbar">
          <span className="company-name">{companyName || "شركتي"}</span>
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
                    <div className="muted small">{companyName || "شركتي"}</div>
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
        <main className="content">{children}</main>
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
      <Route path="/setup" element={<SetupPage />} />
      <Route
        path="/*"
        element={
          <RequireAuth>
            <Shell>
              <Routes>
                <Route path="/" element={<DashboardPage />} />
                <Route path="/me" element={<UserPanelPage />} />
                <Route path="/modules" element={<ModulesPage />} />
                <Route path="/retail/products" element={<ProductsPage />} />
                <Route path="/retail/invoices" element={<InvoicesPage />} />
                <Route path="/retail/pos" element={<PosPage />} />
                <Route path="/retail/stock" element={<StockPage />} />
                <Route path="/retail/quotations" element={<QuotationsPage />} />
                <Route path="/retail/orders" element={<SalesOrdersPage />} />
                <Route path="/retail/returns" element={<SalesReturnsPage />} />
                <Route path="/retail/receipts" element={<CustomerReceiptsPage />} />
                <Route path="/retail/transfers" element={<TransfersPage />} />
                <Route path="/retail/adjustments" element={<AdjustmentsPage />} />
                <Route path="/retail/delivery-notes" element={<DeliveryNotesPage />} />
                <Route path="/retail/stock-counts" element={<StockCountsPage />} />
                <Route path="/retail/stock-movements" element={<StockMovementsPage />} />
                <Route path="/retail/batches" element={<BatchesPage />} />
                <Route path="/price-lists" element={<PriceListsPage />} />
                <Route path="/purchasing/orders" element={<PurchaseOrdersPage />} />
                <Route path="/purchasing/invoices" element={<PurchaseInvoicesPage />} />
                <Route path="/purchasing/returns" element={<PurchaseReturnsPage />} />
                <Route path="/purchasing/payments" element={<SupplierPaymentsPage />} />
                <Route path="/purchasing/rfqs" element={<RFQsPage />} />
                <Route path="/reports/purchase-analytics" element={<PurchaseAnalyticsPage />} />
                <Route path="/reports/income-statement" element={<IncomeStatementPage />} />
                <Route path="/reports/balance-sheet" element={<BalanceSheetPage />} />
                <Route path="/reports/ar-aging" element={<ArAgingPage />} />
                <Route path="/reports/ap-aging" element={<ApAgingPage />} />
                <Route path="/alerts" element={<AlertsPage />} />
                <Route path="/reports/sales-by-product" element={<SalesByProductPage />} />
                <Route path="/reports/sales-by-customer" element={<SalesByCustomerPage />} />
                <Route path="/reports/sales-by-period" element={<SalesByPeriodPage />} />
                <Route path="/reports/stock" element={<StockReportPage />} />
                <Route path="/reports/income-statement-comparison" element={<IncomeStatementComparisonPage />} />
                <Route path="/reports/balance-sheet-comparison" element={<BalanceSheetComparisonPage />} />
                <Route path="/reports/trial-balance-comparison" element={<TrialBalanceComparisonPage />} />
                <Route path="/reports/cash-flow" element={<CashFlowPage />} />
                <Route path="/reports/ratios" element={<RatiosPage />} />
                <Route path="/reports/payroll-tax" element={<PayrollTaxPage />} />
                <Route path="/reports/social-insurance" element={<SocialInsurancePage />} />
                <Route path="/reports/sales-tax" element={<SalesTaxPage />} />
                <Route path="/reports/general-ledger" element={<GeneralLedgerPage />} />
                <Route path="/reports/partner-statement" element={<PartnerStatementPage />} />
                <Route path="/reports/analytical-expenses" element={<AnalyticalExpensesPage />} />
                <Route path="/cost-centers" element={<CostCentersPage />} />
                <Route path="/accounting/journals" element={<JournalsPage />} />
                <Route path="/accounting/trial-balance" element={<TrialBalancePage />} />
                <Route path="/accounting/fiscal-years" element={<FiscalYearsPage />} />
                <Route path="/accounting/opening-entry" element={<OpeningEntryPage />} />
                <Route path="/currency" element={<CurrencyPage />} />
                <Route path="/budgets" element={<BudgetsPage />} />
                <Route path="/tax/vat-return" element={<VatReturnPage />} />
                <Route path="/tax/withholding" element={<WithholdingPage />} />
                <Route path="/tax/tax-codes" element={<TaxCodesPage />} />
                <Route path="/petty_cash" element={<PettyCashPage />} />
                <Route path="/cash_commitments" element={<CashCommitmentsPage />} />
                <Route path="/procurement/requisitions" element={<RequisitionsPage />} />
                <Route path="/procurement/landed-costs" element={<LandedCostsPage />} />
                <Route path="/procurement/customer-refunds" element={<CustomerRefundsPage />} />
                <Route path="/procurement/supplier-refunds" element={<SupplierRefundsPage />} />
                <Route path="/procurement/service-acceptances" element={<ServiceAcceptancesPage />} />
                <Route path="/warehouses/warehouses" element={<WarehousesPage />} />
                <Route path="/warehouses/transfers" element={<WarehouseTransfersPage />} />
                <Route path="/approvals/requests" element={<ApprovalsRequestsPage />} />
                <Route path="/approvals/discount-policy" element={<DiscountPolicyPage />} />
                <Route path="/assets/movements" element={<AssetsTransfersPage />} />
                <Route path="/assets/physical-counts" element={<AssetsPhysicalCountsPage />} />
                <Route path="/audit-log" element={<AuditLogPage />} />
                <Route path="/backup" element={<BackupPage />} />
                <Route path="/reconciliation" element={<ReconciliationPage />} />
                <Route path="/cheques" element={<ChequesPage />} />
                <Route path="/assets/register" element={<AssetsRegisterPage />} />
                <Route path="/assets/depreciation" element={<AssetsDepreciationPage />} />
                <Route path="/assets/reports" element={<AssetsReportsPage />} />
                <Route path="/hr/employees" element={<EmployeesPage />} />
                <Route path="/hr/attendance" element={<AttendancePage />} />
                <Route path="/hr/leave" element={<LeavePage />} />
                <Route path="/hr/payroll" element={<PayrollPage />} />
                <Route path="/hr/rules" element={<RulesPage />} />
                <Route path="/hr/settlements" element={<SettlementsPage />} />
                <Route path="/hr/loans" element={<LoansPage />} />
                <Route path="/treasury" element={<TreasuryPage />} />
                <Route path="/custody" element={<CustodyPage />} />
                <Route path="/accruals" element={<AccrualsPage />} />
                <Route path="/prepaid" element={<PrepaidPage />} />
                <Route path="/import-export" element={<ImportExportPage />} />
                <Route path="/partners" element={<PartnersPage />} />
                <Route path="/services/contracts" element={<ContractsPage />} />
                <Route path="/services/orders" element={<ServiceOrdersPage />} />
                <Route path="/logistics/vehicles" element={<VehiclesPage />} />
                <Route path="/logistics/shipments" element={<ShipmentsPage />} />
                <Route path="/logistics/trips" element={<TripsPage />} />
                <Route path="/medical/patients" element={<PatientsPage />} />
                <Route path="/medical/appointments" element={<AppointmentsPage />} />
                <Route path="/medical/visits" element={<VisitsPage />} />
                <Route path="/medical/invoices" element={<MedicalInvoicesPage />} />
                <Route path="/medical/claims" element={<ClaimsPage />} />
                <Route path="/contracting/projects" element={<ContractingProjectsPage />} />
                <Route path="/contracting/contracts" element={<ContractingContractsPage />} />
                <Route path="/contracting/boq" element={<BoqPage />} />
                <Route path="/contracting/subcontractors" element={<SubcontractorsPage />} />
                <Route path="/contracting/sub-contracts" element={<SubContractsPage />} />
                <Route path="/contracting/sub-payments" element={<SubPaymentsPage />} />
                <Route path="/contracting/billings" element={<BillingsPage />} />
                <Route path="/contracting/material-issues" element={<MaterialIssuesPage />} />
                <Route path="/contracting/expenses" element={<ExpensesPage />} />
                <Route path="/contracting/cost-report" element={<CostReportPage />} />
                <Route path="/restaurant/menu-items" element={<MenuItemsPage />} />
                <Route path="/restaurant/orders" element={<RestaurantOrdersPage />} />
                <Route path="/permissions/roles" element={<RolesPage />} />
                <Route path="*" element={<NotFound />} />
              </Routes>
            </Shell>
          </RequireAuth>
        }
      />
    </Routes>
  );
}
