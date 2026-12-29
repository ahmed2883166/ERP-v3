// معاينة فاتورة الشراء: نموذج الإنشاء — للقطات الشاشة فقط.
// ليست جزءًا من التطبيق: لا تُستورد من App.tsx ولا تدخل حزمة العميل.
// التشغيل: npx vite build --config preview/purchase-invoice/vite.config.ts ثم خدمة preview-purchase-dist.
// الراوت: ?route=/purchasing/invoices/new
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import "bootstrap/dist/css/bootstrap.rtl.min.css";
// نفس ترتيب تحميل التطبيق (src/main.tsx) — أي اختلاف في الترتيب يغيّر الشكل.
import "../../src/index.css";
import "../../src/look.css";
import "../../src/invoice-layout.css";
import "../../src/tables.css";
import "../../src/shape.css";
import "../../src/statements.css";
import { installTableCards } from "../../src/table-cards.ts";
import { applyTheme } from "../../src/theme";
import { AuthProvider } from "../../src/auth";
import { PermissionsProvider } from "../../src/permissions";
import PurchaseInvoicesPage from "../../src/pages/PurchaseInvoices";
import PurchaseInvoiceDetailPage from "../../src/pages/PurchaseInvoiceDetail";

// ---------------------------------------------------------------- بيانات وهمية

const USER = {
  id: 1,
  username: "admin",
  first_name: "أحمد",
  full_name_ar: "أحمد",
  role: "admin",
  is_superuser: true,
  is_owner: true,
  company: 1,
  branch: 1,
  must_change_password: false,
  mfa_enrolled: true,
};

const PERMS = [
  "purchasing:view",
  "purchasing:create",
  "purchasing:edit",
  "purchasing:post",
  "purchasing:approve",
  "retail:view",
  "retail:create",
  "retail:edit",
  "retail:delete",
  "retail:post",
  "retail:approve",
  "retail:reverse",
  "retail:view_cost",
  "core:view",
  "core:branch_all",
  "inventory:view",
];

const COMPANY = {
  id: 1,
  name: "شركة النيل للتجارة والتوريدات",
  currency_code: "EGP",
  country: "EG",
  fiscal_year_start_month: 1,
};

const BRANCHES = [
  { id: 1, name: "الفرع الرئيسي (طنطا)", is_main: true },
  { id: 2, name: "فرع القاهرة", is_main: false },
];

const CUSTOMERS = [
  {
    id: 1,
    name: "محمد عبد الرحمن للعمالة",
    code: "C-001",
    phone: "01000000001",
    opening_balance: "0.00",
    credit_limit: "50000.00",
    discount_percent: "0.00",
    discount_fixed: "0.00",
    payment_term: 1,
    outstanding: "456.00",
    credit_status: "ok",
  },
  {
    id: 2,
    name: "شركة النيل للتجارة والتوريدات العمومية",
    code: "C-002",
    phone: "01000000002",
    opening_balance: "0.00",
    credit_limit: "100000.00",
    discount_percent: "0.00",
    discount_fixed: "0.00",
    payment_term: 1,
    outstanding: "0.00",
    credit_status: "ok",
  },
];

const SUPPLIERS = [
  {
    id: 1,
    name: "شركة الدلتا لتوريد الورق",
    code: "S-001",
    phone: "01000000011",
    opening_balance: "0.00",
    payment_term: 1,
    outstanding: "0.00",
  },
  {
    id: 2,
    name: "مؤسسة النور للتجارة",
    code: "S-002",
    phone: "01000000012",
    opening_balance: "0.00",
    payment_term: 1,
    outstanding: "0.00",
  },
];

const PRODUCTS = [
  {
    id: 1,
    name: "صنف تجريبي طويل الاسم لقياس التفاف النص",
    sku: "SKU-001",
    barcode: "6221000000011",
    price: "100.00",
    // sale_price/purchase_price هما ما تقرأه الشاشة فعليًا (catalogPrice)؛
    // price وحده كان يجعل سعر البند NaN في المعاينة.
    sale_price: "100.00",
    purchase_price: "80.00",
    tax_rate: "14.00",
    unit: 1,
    unit_name: "كرتونة",
    base_unit: 1,
    base_unit_name: "كرتونة",
    on_hand: "120.000",
    track_batches: false,
    has_serial: false,
  },
  {
    id: 2,
    name: "ورق طباعة A4 — رزمة",
    sku: "SKU-002",
    barcode: "6221000000028",
    price: "250.00",
    sale_price: "250.00",
    purchase_price: "210.00",
    tax_rate: "5.00",
    unit: 1,
    unit_name: "رزمة",
    base_unit: 1,
    base_unit_name: "رزمة",
    on_hand: "40.000",
    track_batches: false,
    has_serial: false,
  },
];

const UNITS = [
  { id: 1, product: 1, unit: 1, unit_name: "كرتونة", factor: "1.000", sale_price: "100.00" },
  { id: 2, product: 1, unit: 2, unit_name: "قطعة", factor: "0.083", sale_price: "8.50" },
];

const TREASURY = [
  { id: 1, name: "الخزينة الرئيسية", kind: "CASH", balance: "25000.00" },
  { id: 2, name: "البنك الأهلي — حساب جاري", kind: "BANK", balance: "180000.00" },
];

const WAREHOUSES = [
  { id: 1, name: "المخزن الرئيسي", branch: 1 },
];

const PAYMENT_TERMS = [
  { id: 1, name: "٣٠ يوم", days: 30 },
];

/** نفس الفاتورة في الوضعين: النموذج يعرض رقمها المتوقع، والعرض يعرض المحفوظة. */
const INVOICE = {
  id: 2,
  number: "INV-00003",
  invoice_date: "2026-12-24",
  due_date: "2026-12-24",
  customer: 1,
  customer_name: "محمد عبد الرحمن للعمالة",
  branch: 1,
  branch_name: "الفرع الرئيسي (طنطا)",
  salesman: null,
  salesman_name: null,
  payment_method: "CREDIT",
  treasury_account: null,
  currency: null,
  exchange_rate: "1.000000",
  price_list: null,
  cost_center: null,
  warehouse: 1,
  warehouse_name: "المخزن الرئيسي",
  notes: "",
  terms: "",
  po_reference: "",
  status: "DRAFT",
  payment_status: "UNPAID",
  // شيك صادر مربوط بالفاتورة ولم يُحصَّل — وسم «شيك صادر بانتظار التحصيل».
  pending_cheque_amount: "519.84",
  pending_cheques: [
    { id: 31, number: "CH-9001", amount: "519.84", due_date: "2027-01-10", status: "PENDING" },
  ],
  subtotal: "456.00",
  discount_total: "0.00",
  tax_total: "0.00",
  wht_amount: "0.00",
  total: "456.00",
  paid_amount: "0.00",
  returned_amount: "0.00",
  remaining_amount: "456.00",
  journal_number: null,
  allocations: [],
  lines: [
    {
      id: 1,
      product: 1,
      product_name: "صنف تجريبي طويل الاسم لقياس التفاف النص",
      unit: 1,
      unit_name: "كرتونة",
      quantity: "4.000",
      unit_price: "114.00",
      discount_amount: "0.00",
      tax_rate: "0.00",
      line_total: "456.00",
    },
  ],
};

/** فاتورة شراء مرحّلة: وضع العرض وتاب «القيود المحاسبية» يحتاجان مستندًا مرحّلًا. */
const PURCHASE_INVOICE = {
  id: 7,
  number: "PI-00021",
  invoice_date: "2026-12-24",
  due_date: "2027-01-23",
  supplier: 1,
  supplier_name: "شركة الأسمنت المصرية",
  branch: 1,
  branch_name: "الفرع الرئيسي (طنطا)",
  warehouse: 1,
  warehouse_name: "المخزن الرئيسي",
  payment_method: "CREDIT",
  treasury_account: null,
  currency: null,
  exchange_rate: "1.000000",
  price_list: null,
  notes: "توريد شهر ديسمبر",
  status: "POSTED",
  payment_status: "UNPAID",
  subtotal: "456.00",
  tax_total: "63.84",
  wht_amount: "0.00",
  total: "519.84",
  paid_amount: "0.00",
  remaining_amount: "519.84",
  journal_number: "JV-00077",
  // شيك صادر مربوط بالفاتورة ولم يُحصَّل — وسم «شيك صادر بانتظار التحصيل».
  payment_status: "unpaid",
  pending_cheque_amount: "519.84",
  pending_cheques: [
    { id: 31, number: "CH-9001", amount: "519.84", due_date: "2027-01-10", status: "PENDING" },
  ],
  allocations: [],
  lines: [
    {
      id: 1,
      product: 1,
      product_name: "صنف تجريبي طويل الاسم لقياس التفاف النص",
      unit: 1,
      unit_name: "كرتونة",
      quantity: "4.000",
      unit_cost: "114.00",
      tax_rate: "14.00",
      line_total: "519.84",
    },
  ],
};

/** القيد الذي أنشأته فاتورة الشراء (نفس شكل /accounting/journals/). */
const JOURNAL = {
  id: 502,
  number: "JV-00077",
  entry_date: "2026-12-24",
  status: "POSTED",
  description: "فاتورة شراء PI-00021 — شركة الأسمنت المصرية",
  source_type: "purchase_invoice",
  source_id: "7",
  source_label: "فاتورة شراء",
  source_number: "PI-00021",
  partner_name: "شركة الأسمنت المصرية",
  total_debit: "519.84",
  total_credit: "519.84",
  lines: [
    {
      id: 1,
      account: 1,
      account_code: "1301",
      account_name: "المخزون",
      debit: "456.00",
      credit: "0.00",
      description: "فاتورة شراء PI-00021",
    },
    {
      id: 2,
      account: 2,
      account_code: "1401",
      account_name: "ضريبة القيمة المضافة — مشتريات",
      debit: "63.84",
      credit: "0.00",
      description: "ضريبة فاتورة شراء PI-00021",
    },
    {
      id: 3,
      account: 3,
      account_code: "2101",
      account_name: "موردون",
      debit: "0.00",
      credit: "519.84",
      description: "فاتورة شراء PI-00021 — شركة الأسمنت المصرية",
      partner_name: "شركة الأسمنت المصرية",
    },
  ],
};

function json(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function pick(url: string): unknown {
  if (url.includes("/permissions/me/")) {
    return { roles: ["admin"], permissions: PERMS, company_permissions: PERMS };
  }
  if (url.includes("/auth/me") || url.includes("/users/me")) return USER;
  if (url.includes("/retail/invoices/next-number/")) return { next_number: "INV-00003" };
  if (/\/retail\/invoices\/\d+\//.test(url)) return INVOICE;
  if (url.includes("/retail/invoices/")) return { count: 1, results: [INVOICE], next: null, previous: null };
  if (url.includes("/partners/customers/")) return CUSTOMERS;
  if (url.includes("/partners/suppliers/")) return SUPPLIERS;
  if (url.includes("/purchasing/orders/")) return [];
  if (url.includes("/purchasing/goods-receipts/")) return [];
  if (/\/purchasing\/invoices\/\d+\/history\//.test(url)) return [];
  // مسودة (id 8): شريط المستند بأزرار تعديل/نسخ/ترحيل/حذف المسودة.
  if (/\/purchasing\/invoices\/8\//.test(url)) return { ...PURCHASE_INVOICE, id: 8, number: null, status: "DRAFT", journal_number: null };
  if (/\/accounting\/journals\/\d+\//.test(url)) return JOURNAL;
  if (url.includes("/accounting/journals/")) return [JOURNAL];
  if (/\/purchasing\/invoices\/\d+\//.test(url)) return PURCHASE_INVOICE;
  if (url.includes("/purchasing/invoices/")) return [];
  if (url.includes("/partners/payment-terms/")) return PAYMENT_TERMS;
  if (url.includes("/retail/products/")) return PRODUCTS;
  if (url.includes("/retail/product-units/")) return UNITS;
  if (url.includes("/retail/batches/")) return [];
  if (url.includes("/retail/invoices/salesmen/")) return [];
  if (url.includes("/warehouses/warehouses/")) return WAREHOUSES;
  if (url.includes("/treasury/accounts/")) return TREASURY;
  if (url.includes("/core/branches/")) return BRANCHES;
  if (url.includes("/core/companies/")) return COMPANY;
  if (url.includes("/currency/rates/")) return [];
  if (url.includes("/price-lists/")) return [];
  // أرصدة المخزون: بدونها يظهر تحذير «المتاح 0» أحمر على كل سطر.
  if (url.includes("/retail/stock/"))
    return [
      { product: 1, quantity: "120.000" },
      { product: 2, quantity: "40.000" },
    ];
  if (url.includes("/stock/")) return [];
  return [];
}

const realFetch = window.fetch.bind(window);
window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
  if (url.includes("/api/")) return json(pick(url));
  return realFetch(input, init);
};

// لون البرنامج الأخضر (ثيم «زمردي») — نفس لون شاشته، والخط المتحرك
// في التابات بياخد var(--accent) من الثيم.
applyTheme("emerald");
localStorage.setItem("erp_token", "preview-token");
localStorage.setItem("erp_user", JSON.stringify(USER));
localStorage.setItem("erp_branch", "1");

// نفس التطبيق الحقيقي: تحويل جداول ٦ أعمدة وأكتر لكروت تحت 700px.
installTableCards();

const route = new URLSearchParams(window.location.search).get("route") ?? "/purchasing/invoices/new";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <MemoryRouter initialEntries={[route]}>
      <AuthProvider>
        <PermissionsProvider>
          {/* نفس هيكل التطبيق: الشريط الجانبي ٢٤٨px ثم المحتوى — حتى تكون
              عروض الأعمدة في الصورة هي نفسها اللي يشوفها المستخدم فعلًا. */}
          <div className="shell">
            <aside className="sidebar" aria-label="القائمة الرئيسية">
              <div className="brand">Admrail ERP</div>
              <nav style={{ padding: "0.75rem" }}>
                <div className="muted" style={{ fontSize: "0.8rem" }}>لوحة التحكم</div>
                <div style={{ marginTop: "0.75rem" }}>المبيعات</div>
                <div style={{ marginTop: "0.5rem" }}>المشتريات</div>
                <div style={{ marginTop: "0.5rem", fontWeight: 700 }}>فواتير الشراء</div>
              </nav>
            </aside>
            <main className="content">
              <Routes>
                <Route path="/purchasing/invoices/new" element={<PurchaseInvoicesPage />} />
                <Route path="/purchasing/invoices/:id" element={<PurchaseInvoiceDetailPage />} />
                <Route path="/purchasing/invoices" element={<PurchaseInvoicesPage />} />
              </Routes>
            </main>
          </div>
        </PermissionsProvider>
      </AuthProvider>
    </MemoryRouter>
  </StrictMode>,
);
