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
