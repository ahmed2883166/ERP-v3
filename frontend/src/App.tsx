import { useEffect, useState, type ReactNode } from "react";
import {
  Link,
  Navigate,
  NavLink,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from "react-router-dom";
import { apiGet, companyIdOf, type Company, type MenuItem } from "./api";
import { useAuth } from "./auth";
import { usePermissions } from "./permissions";
import DashboardPage from "./pages/Dashboard";
import InvoicesPage from "./pages/Invoices";
import JournalsPage from "./pages/Journals";
import LoginPage from "./pages/Login";
import ModulesPage from "./pages/Modules";
import PartnersPage from "./pages/Partners";
import PosPage from "./pages/Pos";
import ProductsPage from "./pages/Products";
import SetupPage from "./pages/Setup";
import StockPage from "./pages/Stock";
import {
  AppointmentsPage,
  BillingsPage,
  BoqItemsPage,
  ContractingContractsPage,
  ContractingProjectsPage,
  ContractsPage,
  MenuItemsPage,
  PatientsPage,
  RestaurantOrdersPage,
  ServiceOrdersPage,
  ShipmentsPage,
  SubcontractorsPage,
  TripsPage,
  VehiclesPage,
  VisitsPage,
} from "./pages/Stubs";
import RolesPage from "./pages/Roles";
import TreasuryPage from "./pages/Treasury";
import TrialBalancePage from "./pages/TrialBalance";
import { Loading } from "./components/ui";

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
  const { hasPerm } = usePermissions();
  const navigate = useNavigate();
  const companyId = companyIdOf(user);
  const [menus, setMenus] = useState<MenuItem[]>([]);
  const [companyName, setCompanyName] = useState<string>("");

  useEffect(() => {
    if (!companyId) return;
    apiGet<MenuItem[]>(`/modules/my-menus/?company=${companyId}`)
      .then(setMenus)
      .catch(() => setMenus([]));
    apiGet<Company[]>(`/core/companies/`)
      .then((list) => {
        const hit = list.find((c) => c.id === companyId);
        if (hit) setCompanyName(hit.name);
      })
      .catch(() => {
        if (typeof user?.company === "object" && user.company?.name)
          setCompanyName(user.company.name);
      });
  }, [companyId, user]);

  const onLogout = () => {
    logout();
    navigate("/login", { replace: true });
  };

  // Hide menu items the user cannot view. The "modules" menu comes from
  // /api/modules/my-menus/ (so no fixed Modules link — it appears once),
  // and is visible only with core:manage or modules:view.
  const visibleMenus = menus.filter((m) => {
    if (m.path === "/modules" || m.module === "modules")
      return hasPerm("core:manage") || hasPerm("modules:view");
    if (m.module) return hasPerm(`${m.module}:view`);
    return true;
  });

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">ERP-v3</div>
        <nav className="nav">
          <NavLink to="/" end>
            لوحة التحكم
          </NavLink>
          {visibleMenus.map((m) => (
            <NavLink key={m.key} to={m.path}>
              {m.label_ar}
            </NavLink>
          ))}
        </nav>
      </aside>
      <div className="main">
        <header className="topbar">
          <span className="company-name">{companyName || "شركتي"}</span>
          <span className="user-chip">
            {user?.first_name || user?.username}
            {user?.role ? ` — ${user.role}` : ""}
          </span>
          <button className="btn btn-small" onClick={onLogout}>
            تسجيل الخروج
          </button>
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
                <Route path="/modules" element={<ModulesPage />} />
                <Route path="/retail/products" element={<ProductsPage />} />
                <Route path="/retail/invoices" element={<InvoicesPage />} />
                <Route path="/retail/pos" element={<PosPage />} />
                <Route path="/retail/stock" element={<StockPage />} />
                <Route path="/accounting/journals" element={<JournalsPage />} />
                <Route path="/accounting/trial-balance" element={<TrialBalancePage />} />
                <Route path="/treasury" element={<TreasuryPage />} />
                <Route path="/partners" element={<PartnersPage />} />
                <Route path="/services/contracts" element={<ContractsPage />} />
                <Route path="/services/orders" element={<ServiceOrdersPage />} />
                <Route path="/logistics/vehicles" element={<VehiclesPage />} />
                <Route path="/logistics/shipments" element={<ShipmentsPage />} />
                <Route path="/logistics/trips" element={<TripsPage />} />
                <Route path="/medical/patients" element={<PatientsPage />} />
                <Route path="/medical/appointments" element={<AppointmentsPage />} />
                <Route path="/medical/visits" element={<VisitsPage />} />
                <Route path="/contracting/projects" element={<ContractingProjectsPage />} />
                <Route path="/contracting/contracts" element={<ContractingContractsPage />} />
                <Route path="/contracting/boq" element={<BoqItemsPage />} />
                <Route path="/contracting/subcontractors" element={<SubcontractorsPage />} />
                <Route path="/contracting/billings" element={<BillingsPage />} />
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
