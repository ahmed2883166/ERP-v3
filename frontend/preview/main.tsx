// معاينة محلية لشاشات «استيراد وتصدير» فقط — للقطات الشاشة.
// ليست جزءًا من التطبيق: لا تُستورد من App.tsx ولا تدخل حزمة العميل.
// تشغيلها: npx vite build --config preview/vite.config.ts ثم خدمة preview-dist.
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
  TradeCustomsPage,
  TradeLettersOfCreditPage,
  TradeProfitabilityPage,
  TradeShipmentDetailPage,
  TradeShipmentFormPage,
  TradeShipmentsPage,
} from "../src/pages/foreigntrade";

// ---------------------------------------------------------------- بيانات وهمية

const USER = {
  id: 1,
  username: "admin",
  full_name_ar: "أحمد",
  role: "admin",
  company: { id: 1, name: "شركة النيل للتجارة" },
  branch: 1,
};

const SHIPMENTS = [
  {
    id: 1,
    branch: 1,
    branch_name: "الفرع الرئيسي",
    number: "SHP-0001",
    display_number: "SHP-0001",
    direction: "IMPORT",
    direction_display: "استيراد",
    supplier: 1,
    supplier_name: "شركة شنغهاي للتجارة الدولية",
    reference: "PI-2026-114",
    origin_country: "الصين",
    arrival_port: "الإسكندرية",
    bill_of_lading_no: "BL-2026-88731",
    shipping_date: "2026-11-28",
    arrival_date: "2026-12-09",
    exchange_rate: "50.000000",
    allocation_method: "VALUE",
    allocation_method_display: "بنسبة قيمة البند",
    warehouse: 1,
    warehouse_name: "مخزن الإسكندرية",
    status: "CLEARED",
    status_display: "خلصت جمارك",
    notes: "",
    goods_value: "50000.00",
    costs_total: "1500.00",
    customs_duty: "500.00",
    landed_total: "51500.00",
    total_quantity: "100.000",
    lines_count: 1,
    received_at: "2026-12-10T09:12:00Z",
  },
  {
    id: 2,
    branch: 1,
    branch_name: "الفرع الرئيسي",
    number: "",
    display_number: "مسودة #2",
    direction: "IMPORT",
    direction_display: "استيراد",
    supplier: 1,
    supplier_name: "شركة إسطنبول للمعدات",
    reference: "TR-9921",
    origin_country: "تركيا",
    arrival_port: "دمياط",
    bill_of_lading_no: "BL-2026-90112",
    shipping_date: "2026-12-14",
    arrival_date: null,
    exchange_rate: "1.350000",
    allocation_method: "VALUE",
    allocation_method_display: "بنسبة قيمة البند",
    warehouse: null,
    warehouse_name: null,
    status: "IN_TRANSIT",
    status_display: "في الطريق",
    notes: "",
    goods_value: "86400.00",
    costs_total: "0.00",
    customs_duty: "0.00",
    landed_total: "86400.00",
    total_quantity: "40.000",
    lines_count: 2,
    received_at: null,
  },
  {
    id: 3,
    branch: 1,
    branch_name: "الفرع الرئيسي",
    number: "SHP-0002",
    display_number: "SHP-0002",
    direction: "EXPORT",
    direction_display: "تصدير",
    supplier: null,
    supplier_name: null,
    reference: "EXP-2026-07",
    origin_country: "مصر",
    arrival_port: "جدة",
    bill_of_lading_no: "BL-2026-90344",
    shipping_date: "2026-11-02",
    arrival_date: "2026-11-11",
    exchange_rate: "1.000000",
    allocation_method: "QUANTITY",
    allocation_method_display: "بالكمية",
    warehouse: 1,
    warehouse_name: "مخزن الإسكندرية",
    status: "ARRIVED",
    status_display: "وصلت",
    notes: "",
    goods_value: "210000.00",
    costs_total: "8400.00",
    customs_duty: "0.00",
    landed_total: "218400.00",
    total_quantity: "1200.000",
    lines_count: 3,
    received_at: null,
  },
];

const LINES = [
  {
    id: 11,
    shipment: 1,
    product: 1,
    product_name: "ماكينة تعبئة نصف أوتوماتيك",
    description: "",
    quantity: "100.000",
    unit_price: "10.00",
    line_total_fc: "1000.00",
    line_total_egp: "50000.00",
    allocated_cost: "1500.00",
    landed_unit_cost: "515.0000",
    landed_total: "51500.00",
    sold_quantity: "40.000",
    remaining_quantity: "60.000",
  },
];

const COSTS = [
  {
    id: 21,
    shipment: 1,
    kind: "FREIGHT",
    kind_display: "شحن دولي",
    amount: "1000.00",
    reference: "MAERSK-7781",
    note: "",
  },
  {
    id: 22,
    shipment: 1,
    kind: "CUSTOMS",
    kind_display: "رسوم جمركية",
    amount: "500.00",
    reference: "بيان 4412",
    note: "",
  },
];

const LETTERS = [
  {
    id: 31,
    number: "LC-2026-0044",
    bank_name: "البنك الأهلي المصري",
    supplier: 1,
    supplier_name: "شركة شنغهاي للتجارة الدولية",
    shipment: 1,
    shipment_number: "SHP-0001",
    amount: "10000.00",
    open_date: "2026-11-10",
    expiry_date: "2027-02-10",
    status: "SETTLED",
    status_display: "مسدّد",
    notes: "",
  },
  {
    id: 32,
    number: "LC-2026-0051",
    bank_name: "بنك مصر",
    supplier: 1,
    supplier_name: "شركة إسطنبول للمعدات",
    shipment: 2,
    shipment_number: "مسودة #2",
    amount: "64000.00",
    open_date: "2026-12-12",
    expiry_date: "2027-04-12",
    status: "OPEN",
    status_display: "مفتوح",
    notes: "",
  },
];

const CUSTOMS = [
  {
    id: 41,
    shipment: 1,
    shipment_number: "SHP-0001",
    declaration_no: "4412",
    customs_office: "ميناء الإسكندرية",
    declaration_date: "2026-12-08",
    declared_value: "50000.00",
    duty_amount: "500.00",
    vat_amount: "7000.00",
    paid_duty: "450.00",
    paid_vat: "7000.00",
    duty_difference: "50.00",
    status: "POSTED",
    status_display: "مرحّل",
  },
  {
    id: 42,
    shipment: 3,
    shipment_number: "SHP-0002",
    declaration_no: "4519",
    customs_office: "ميناء جدة",
    declaration_date: "2026-11-12",
    declared_value: "210000.00",
    duty_amount: "0.00",
    vat_amount: "0.00",
    paid_duty: "0.00",
    paid_vat: "0.00",
    duty_difference: "0.00",
    status: "DRAFT",
    status_display: "مسودة",
  },
];

const PROFIT = {
  shipment: 1,
  number: "SHP-0001",
  status: "CLEARED",
  goods_value: "50000.00",
  costs_total: "1500.00",
  customs_duty: "500.00",
  landed_total: "51500.00",
  revenue: "28000.00",
  cogs: "20600.00",
  gross_profit: "7400.00",
  posted_invoices: 1,
  draft_invoices: 0,
  sold_quantity: "40.000",
  remaining_quantity: "60.000",
  customs_difference: "50.00",
};

const SUPPLIERS = [
  { id: 1, name: "شركة شنغهاي للتجارة الدولية" },
  { id: 2, name: "شركة إسطنبول للمعدات" },
];
const PRODUCTS = [
  { id: 1, name: "ماكينة تعبئة نصف أوتوماتيك" },
  { id: 2, name: "خط إنتاج بلاستيك" },
];
const WAREHOUSES = [{ id: 1, name: "مخزن الإسكندرية" }];

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function pick(url: string): unknown {
  if (url.includes("/auth/me/")) return USER;
  if (url.includes("/permissions/me/")) {
    return {
      roles: ["admin"],
      permissions: [
        "foreigntrade:view",
        "foreigntrade:create",
        "foreigntrade:edit",
        "foreigntrade:delete",
        "foreigntrade:post",
        "foreigntrade:reverse",
        "foreigntrade:approve",
        "core:branch_all",
        "retail:view",
        "partners:view",
      ],
    };
  }
  if (url.includes("/partners/suppliers/")) return SUPPLIERS;
  if (url.includes("/retail/products/")) return PRODUCTS;
  if (url.includes("/warehouses/warehouses/")) return WAREHOUSES;
  if (url.includes("/foreigntrade/shipment-lines/")) return LINES;
  if (url.includes("/foreigntrade/shipment-costs/")) return COSTS;
  if (url.includes("/foreigntrade/letters-of-credit/")) return LETTERS;
  if (url.includes("/foreigntrade/customs/")) return CUSTOMS;
  if (/\/foreigntrade\/shipments\/\d+\/profitability\//.test(url)) return PROFIT;
  if (/\/foreigntrade\/shipments\/\d+\//.test(url)) return SHIPMENTS[0];
  if (url.includes("/foreigntrade/shipments/")) return SHIPMENTS;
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
    <MemoryRouter
      initialEntries={[new URLSearchParams(window.location.search).get("route") ?? "/foreigntrade/shipments"]}
    >
      <AuthProvider>
        <PermissionsProvider>
          <div className="shell">
            <div className="main" style={{ flex: 1, minWidth: 0 }}>
              <main className="content">
                <Routes>
            <Route path="/foreigntrade/shipments" element={<TradeShipmentsPage />} />
            <Route path="/foreigntrade/shipments/new" element={<TradeShipmentFormPage />} />
            <Route path="/foreigntrade/shipments/:id" element={<TradeShipmentDetailPage />} />
            <Route path="/foreigntrade/shipments/:id/edit" element={<TradeShipmentFormPage />} />
            <Route path="/foreigntrade/lcs" element={<TradeLettersOfCreditPage />} />
            <Route path="/foreigntrade/customs" element={<TradeCustomsPage />} />
            <Route path="/foreigntrade/profitability" element={<TradeProfitabilityPage />} />
                </Routes>
              </main>
            </div>
          </div>
        </PermissionsProvider>
      </AuthProvider>
    </MemoryRouter>
  </StrictMode>,
);
