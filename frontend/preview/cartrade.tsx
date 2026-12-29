// معاينة محلية لشاشات تجارة العربيات فقط — للقطات الشاشة، لا تدخل حزمة العميل.
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import "bootstrap/dist/css/bootstrap.rtl.min.css";
import "../src/index.css";
import "../src/look.css";
import "../src/tables.css";
import { AuthProvider } from "../src/auth";
import { PermissionsProvider } from "../src/permissions";
import { CartradeInstallmentsPage } from "../src/pages/cartrade/installments";
import {
  CartradeProfitabilityPage,
  CartradeReservationsPage,
  CartradeVehiclesPage,
} from "../src/pages/cartrade";

const USER = {
  id: 1,
  username: "admin",
  full_name_ar: "أحمد",
  role: "admin",
  company: { id: 1, name: "شركة النيل للنقل" },
  branch: 1,
};

const VEHICLES = [
  {
    id: 1,
    chassis_number: "WDB-963-2020-114",
    make: "مرسيدس",
    model_name: "أكتروس ٢٠٢٠",
    year: 2020,
    status: "RESERVED",
    total_cost: "520000.00",
    sale_price_asked: "640000.00",
    active_reservation: {
      id: 9,
      display_number: "VRES-0009",
      customer_name: "شركة النقل السريع",
      reserved_from: "2026-12-16",
      reserved_until: "2026-12-28",
      deposit_amount: "20000.00",
    },
  },
  {
    id: 2,
    chassis_number: "VOL-FH-2021-887",
    make: "فولفو",
    model_name: "FH 460",
    year: 2021,
    status: "AVAILABLE",
    total_cost: "610000.00",
    sale_price_asked: "735000.00",
    active_reservation: null,
  },
  {
    id: 3,
    chassis_number: "MAN-TGS-2019-402",
    make: "مان",
    model_name: "TGS 33",
    year: 2019,
    status: "SOLD",
    total_cost: "455000.00",
    sale_price_asked: "540000.00",
    active_reservation: null,
  },
];

const RESERVATIONS = [
  {
    id: 9,
    display_number: "VRES-0009",
    vehicle: 1,
    vehicle_code: "WDB-963-2020-114",
    vehicle_label: "مرسيدس أكتروس ٢٠٢٠",
    customer: 2,
    customer_name: "شركة النقل السريع",
    deposit_amount: "20000.00",
    reserved_from: "2026-12-16",
    reserved_until: "2026-12-28",
    status: "ACTIVE",
    sale_invoice_number: "",
  },
  {
    id: 8,
    display_number: "VRES-0008",
    vehicle: 3,
    vehicle_code: "MAN-TGS-2019-402",
    vehicle_label: "مان TGS 33",
    customer: 3,
    customer_name: "مؤسسة الدلتا",
    deposit_amount: "15000.00",
    reserved_from: "2026-12-10",
    reserved_until: "2026-12-20",
    status: "CONVERTED",
    sale_invoice_number: "SINV-000412",
  },
];

const PROFIT = {
  rows: [
    {
      vehicle_id: 3,
      chassis_number: "MAN-TGS-2019-402",
      total_cost: "455000.00",
      sale_price: "540000.00",
      profit: "85000.00",
    },
    {
      vehicle_id: 4,
      chassis_number: "VOL-FH-2020-118",
      total_cost: "612000.00",
      sale_price: "700000.00",
      profit: "88000.00",
    },
  ],
};

const PLANS = [
  {
    id: 21,
    number: "VINST-0021",
    customer_name: "شركة النقل السريع",
    invoice_number: "SINV-000412",
    principal_amount: "1140000.00",
    finance_charge: "100000.00",
    paid_count: 3,
    installments_count: 12,
    remaining_amount: "1045000.00",
    next_due_date: "2027-01-01",
    status: "ACTIVE",
    early_settlement_number: "",
  },
  {
    id: 20,
    number: "VINST-0020",
    customer_name: "مؤسسة الدلتا",
    invoice_number: "SINV-000405",
    principal_amount: "700000.00",
    finance_charge: "0.00",
    paid_count: 12,
    installments_count: 12,
    remaining_amount: "0.00",
    next_due_date: null,
    status: "CLOSED",
    early_settlement_number: "VES-0004",
  },
];

const PLAN_INSTALLMENTS = [
  {
    id: 211,
    plan: 21,
    plan_number: "VINST-0021",
    invoice_number: "SINV-000412",
    customer_name: "شركة النقل السريع",
    sequence: 4,
    due_date: "2027-01-01",
    amount: "103333.33",
    paid_amount: "0.00",
    remaining_amount: "103333.33",
    status: "PENDING",
    days_late: 0,
  },
  {
    id: 210,
    plan: 21,
    plan_number: "VINST-0021",
    invoice_number: "SINV-000412",
    customer_name: "شركة النقل السريع",
    sequence: 3,
    due_date: "2026-12-01",
    amount: "103333.33",
    paid_amount: "103333.33",
    remaining_amount: "0.00",
    status: "PAID",
    days_late: 0,
  },
];

const SETTLEMENT_POLICY = {
  id: 1,
  company: 1,
  mode: "DISCOUNT",
  mode_label: "خصم تعجيل السداد",
  rate: "20.0000",
  discount_account: 41,
  discount_account_code: "4235",
  discount_account_name: "خصم تعجيل سداد التقسيط",
  penalty_account: 42,
  penalty_account_code: "4240",
  penalty_account_name: "إيرادات غرامات تعجيل السداد",
};

const SETTLEMENT_QUOTE = {
  plan_id: 21,
  plan_number: "VINST-0021",
  invoice_number: "SINV-000412",
  customer_id: 2,
  customer_name: "شركة النقل السريع",
  settlement_mode: "DISCOUNT",
  settlement_mode_label: "خصم تعجيل السداد",
  rate: "20.0000",
  remaining_installments: 9,
  remaining_principal: "934999.99",
  remaining_interest: "90000.01",
  discount_amount: "18000.00",
  penalty_amount: "0.00",
  charged_interest: "72000.01",
  total_due: "1007000.00",
  discount_account_code: "4235",
  penalty_account_code: "",
  basis_ar:
    "المتبقي من الأصل وفائدة الأقساط غير المسددة. الغرامة = نسبة السياسة × أصل المتبقي، والخصم = نسبة السياسة × فائدة المتبقي (ولا يتجاوزها). المقبوض = الأصل + الفائدة المحتسبة بعد الخصم + الغرامة.",
};

function json(data: unknown) {
  return new Response(JSON.stringify(data), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function pick(url: string): unknown {
  if (url.includes("/auth/me/")) return USER;
  if (url.includes("/permissions/me/"))
    return {
      roles: ["admin"],
      permissions: [
        "cartrade:view",
        "cartrade:create",
        "cartrade:edit",
        "cartrade:delete",
        "cartrade:post",
        "cartrade:reverse",
        "core:branch_all",
        "retail:view",
        "partners:view",
        "treasury:view",
      ],
    };
  if (url.includes("/core/branches/")) return [{ id: 1, name_ar: "الفرع الرئيسي" }];
  if (url.includes("/retail/products/"))
    return [{ id: 11, name: "شاحنة مرسيدس أكتروس", sku: "TRK-ACTROS", tracking_mode: "SERIAL" }];
  if (url.includes("/partners/customers/"))
    return [
      { id: 2, name: "شركة النقل السريع" },
      { id: 3, name: "مؤسسة الدلتا" },
    ];
  if (url.includes("/partners/suppliers/")) return [{ id: 4, name: "معرض الشاحنات" }];
  if (url.includes("/treasury/accounts/")) return [{ id: 9, name_ar: "الصندوق الرئيسي" }];
  if (url.includes("/cartrade/early-settlement-policy/")) return SETTLEMENT_POLICY;
  if (url.includes("/early-settlement-preview/")) return SETTLEMENT_QUOTE;
  if (url.includes("/cartrade/plans/")) return PLANS;
  if (url.includes("/cartrade/installments/")) return PLAN_INSTALLMENTS;
  if (url.includes("/accounting/accounts/"))
    return [
      { id: 41, code: "4235", name_ar: "خصم تعجيل سداد التقسيط" },
      { id: 42, code: "4240", name_ar: "إيرادات غرامات تعجيل السداد" },
    ];
  if (url.includes("/retail/invoices/"))
    return [{ id: 12, number: "SINV-000412", total: "1240000.00", payment_method: "CREDIT", status: "POSTED" }];
  if (url.includes("/cartrade/vehicles/profitability/")) return PROFIT;
  if (url.includes("/cartrade/vehicles/")) return VEHICLES;
  if (url.includes("/cartrade/reservations/")) return RESERVATIONS;
  if (url.includes("/cartrade/expenses/")) return [];
  return {};
}

const realFetch = window.fetch.bind(window);
window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
  if (url.includes("/api/")) return json(pick(url));
  return realFetch(input, init);
};

localStorage.setItem("erp_token", "preview-token");
localStorage.setItem("erp_user", JSON.stringify(USER));

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <MemoryRouter initialEntries={[new URLSearchParams(window.location.search).get("route") ?? "/cartrade/vehicles"]}>
      <AuthProvider>
        <PermissionsProvider>
          <div className="shell">
            <div className="main" style={{ flex: 1, minWidth: 0 }}>
              <main className="content">
                <Routes>
                  <Route path="/cartrade/vehicles" element={<CartradeVehiclesPage />} />
                  <Route path="/cartrade/installments" element={<CartradeInstallmentsPage />} />
                  <Route path="/cartrade/reservations" element={<CartradeReservationsPage />} />
                  <Route path="/cartrade/profitability" element={<CartradeProfitabilityPage />} />
                </Routes>
              </main>
            </div>
          </div>
        </PermissionsProvider>
      </AuthProvider>
    </MemoryRouter>
  </StrictMode>,
);
