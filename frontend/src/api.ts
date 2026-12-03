// API client for ERP-v3 backend (DRF, Token auth).
// الافتراضي مسار نسبي "/api" — نفس الأصل (same-origin) في كل الأوضاع:
// تطوير (Vite proxy) + شبكة محلية (Caddy) + سحابة (Caddy + HTTPS).
// إن كان الـ API على أصل آخر، اضبط VITE_API_URL (مثال: http://192.168.1.10:8000/api).
const BASE: string =
  (import.meta.env.VITE_API_URL as string | undefined) ?? "/api";

export function getToken(): string | null {
  return localStorage.getItem("erp_token");
}

function headers(): Record<string, string> {
  const h: Record<string, string> = { "Content-Type": "application/json" };
  const t = getToken();
  if (t) h["Authorization"] = `Token ${t}`;
  return h;
}

function base(): string {
  return BASE.replace(/\/$/, "");
}

async function handle<T>(res: Response): Promise<T> {
  if (res.status === 204) return undefined as T;
  let data: unknown = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!res.ok) {
    const d = data as { detail?: string } | null;
    let msg = `خطأ ${res.status}`;
    if (d && typeof d.detail === "string") msg = d.detail;
    else if (d && typeof d === "object") {
      const parts: string[] = [];
      for (const [k, v] of Object.entries(d)) {
        parts.push(Array.isArray(v) ? `${k}: ${v.join(", ")}` : `${k}: ${String(v)}`);
      }
      if (parts.length) msg = parts.join(" | ");
    }
    throw new Error(msg);
  }
  return data as T;
}

export async function apiGet<T>(path: string): Promise<T> {
  const res = await fetch(`${base()}${path}`, { headers: headers() });
  return handle<T>(res);
}

export async function apiPost<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(`${base()}${path}`, {
    method: "POST",
    headers: headers(),
    body: JSON.stringify(body),
  });
  return handle<T>(res);
}

export async function apiPostNoBody<T>(path: string): Promise<T> {
  const res = await fetch(`${base()}${path}`, {
    method: "POST",
    headers: headers(),
  });
  return handle<T>(res);
}

export async function apiDelete<T>(path: string): Promise<T> {
  const res = await fetch(`${base()}${path}`, {
    method: "DELETE",
    headers: headers(),
  });
  return handle<T>(res);
}

// ---------- Types ----------
export interface User {
  id: number;
  username: string;
  first_name?: string;
  role?: string;
  company?: number | { id: number; name?: string } | null;
}

export interface Company {
  id: number;
  name: string;
  tax_number?: string;
  phone?: string;
  email?: string;
  address?: string;
  currency_code?: string;
}

export interface Activity {
  code: string;
  name_ar: string;
  name_en: string;
}

export interface ModuleInfo {
  code: string;
  name_ar: string;
  name_en: string;
  activity?: string;
  is_core: boolean;
  is_active: boolean;
  description_ar?: string;
  version?: string;
}

export interface MenuItem {
  key: string;
  label_ar: string;
  path: string;
  module?: string;
}

export interface Branch {
  id: number;
  name: string;
  company?: number;
}

export interface Currency {
  code: string;
  name?: string;
  symbol?: string;
}

export interface Account {
  id: number;
  code: string;
  name_ar: string;
  kind?: string;
  parent?: number | null;
}

export interface JournalLine {
  account?: number;
  account_name?: string;
  debit: number | string;
  credit: number | string;
}

export interface Journal {
  id: number;
  number?: string;
  entry_date: string;
  status?: string;
  description?: string;
  lines: JournalLine[];
}

export interface TrialBalanceRow {
  account: string;
  code?: string;
  kind?: string;
  debit: number;
  credit: number;
  balance: number;
}

export interface TrialBalance {
  rows: TrialBalanceRow[];
  totals: { debit: number; credit: number };
}

export interface TreasuryAccount {
  id: number;
  name: string;
  kind: string;
  current_balance: number;
}

export interface TreasuryTx {
  id: number;
  treasury_account: number;
  treasury_account_name?: string;
  kind: string;
  amount: number;
  transaction_date: string;
  description?: string;
  counterpart_account?: number | null;
}

export interface Partner {
  id: number;
  name: string;
  phone?: string;
  email?: string;
  opening_balance?: number;
}

export interface Role {
  id: number;
  company?: number;
  code: string;
  name_ar: string;
  description?: string;
  is_default: boolean;
  permissions: string[];
}

export interface PermissionItem {
  id: number;
  code: string;
  name_ar: string;
  module: number;
  module_code: string;
  module_name: string;
  action: string;
}

export interface Category {
  id: number;
  name: string;
}

export interface Product {
  id: number;
  name: string;
  sku?: string;
  barcode?: string;
  sale_price: number;
  cost_price?: number;
  purchase_price?: number;
  tax_rate?: number;
  category?: number | null;
  category_name?: string;
  reorder_level?: number;
  cost_method?: string;
  standard_cost?: number;
}

export interface StockRow {
  product_name: string;
  quantity: number;
  product?: number;
  branch?: number;
  branch_name?: string;
  average_cost?: number;
}

export interface InvoiceLine {
  product?: number;
  product_name?: string;
  quantity: number;
  price: number;
  total?: number;
}

export interface Invoice {
  id: number;
  number?: string;
  invoice_date: string;
  status?: string;
  payment_method?: string;
  total: number;
  customer_name?: string;
  customer?: number | null;
  lines: InvoiceLine[];
}

// ---------- Commercial (Phase 2) ----------

export interface SalesInvoiceLine {
  id?: number;
  product: number;
  product_name?: string;
  quantity: number;
  unit_price: number;
  tax_rate: number;
  discount_amount?: number;
  line_total?: number;
  unit_cost?: number;
  cogs_amount?: number;
}

export interface SalesPayment {
  id?: number;
  treasury_account: number;
  treasury_account_name?: string;
  method: string;
  amount: number;
}

export interface SalesInvoice {
  id: number;
  number?: string;
  invoice_date: string;
  status?: string;
  payment_method?: string;
  subtotal?: number;
  discount_total?: number;
  tax_total?: number;
  total: number;
  customer?: number | null;
  customer_name?: string;
  branch_name?: string;
  sales_order?: number | null;
  treasury_account?: number | null;
  lines: SalesInvoiceLine[];
  payments?: SalesPayment[];
  company_name?: string;
  company_tax_number?: string;
  company_phone?: string;
  company_address?: string;
}

export interface PurchaseOrderLine {
  id?: number;
  product: number;
  product_name?: string;
  quantity: number;
  received_quantity?: number;
  unit_cost: number;
  tax_rate: number;
  line_total?: number;
}

export interface PurchaseOrder {
  id: number;
  number?: string;
  order_date: string;
  status?: string;
  supplier?: number | null;
  supplier_name?: string;
  branch_name?: string;
  subtotal?: number;
  tax_total?: number;
  total?: number;
  lines: PurchaseOrderLine[];
}

export interface PurchaseInvoiceLine {
  id?: number;
  product: number;
  product_name?: string;
  purchase_order_line?: number | null;
  quantity: number;
  unit_cost: number;
  tax_rate: number;
  line_total?: number;
}

export interface PurchaseInvoice {
  id: number;
  number?: string;
  invoice_date: string;
  status?: string;
  supplier?: number | null;
  supplier_name?: string;
  purchase_order?: number | null;
  branch_name?: string;
  subtotal?: number;
  tax_total?: number;
  total?: number;
  journal_number?: string | null;
  lines: PurchaseInvoiceLine[];
}

export interface PurchaseReturnLine {
  id?: number;
  product: number;
  product_name?: string;
  invoice_line?: number | null;
  quantity: number;
  unit_cost: number;
  tax_rate: number;
  line_total?: number;
  removed_cost?: number;
}

export interface PurchaseReturn {
  id: number;
  number?: string;
  return_date: string;
  status?: string;
  supplier?: number | null;
  supplier_name?: string;
  purchase_invoice?: number | null;
  branch_name?: string;
  subtotal?: number;
  tax_total?: number;
  total?: number;
  journal_number?: string | null;
  lines: PurchaseReturnLine[];
}

export interface SupplierPayment {
  id: number;
  number?: string;
  payment_date: string;
  amount: number;
  supplier?: number | null;
  supplier_name?: string;
  treasury_account?: number | null;
  treasury_name?: string;
  branch_name?: string;
  notes?: string;
}

export interface QuotationLine {
  id?: number;
  product: number;
  product_name?: string;
  quantity: number;
  unit_price: number;
  tax_rate: number;
  discount_amount?: number;
  line_total?: number;
}

export interface Quotation {
  id: number;
  number?: string;
  quotation_date: string;
  valid_until?: string | null;
  status?: string;
  customer?: number | null;
  customer_name?: string;
  branch_name?: string;
  subtotal?: number;
  discount_total?: number;
  tax_total?: number;
  total?: number;
  lines: QuotationLine[];
}

export interface SalesOrderLine extends QuotationLine {
  invoiced_quantity?: number;
}

export interface SalesOrder {
  id: number;
  number?: string;
  order_date: string;
  status?: string;
  customer?: number | null;
  customer_name?: string;
  quotation?: number | null;
  branch_name?: string;
  subtotal?: number;
  discount_total?: number;
  tax_total?: number;
  total?: number;
  lines: SalesOrderLine[];
}

export interface SalesReturnLine {
  id?: number;
  product: number;
  product_name?: string;
  invoice_line?: number | null;
  quantity: number;
  unit_price: number;
  tax_rate: number;
  discount_amount?: number;
  line_total?: number;
  unit_cost?: number;
  cogs_amount?: number;
}

export interface SalesReturn {
  id: number;
  number?: string;
  return_date: string;
  status?: string;
  customer?: number | null;
  customer_name?: string;
  sales_invoice?: number | null;
  treasury_account?: number | null;
  branch_name?: string;
  subtotal?: number;
  discount_total?: number;
  tax_total?: number;
  total?: number;
  lines: SalesReturnLine[];
}

export interface CustomerReceipt {
  id: number;
  number?: string;
  receipt_date: string;
  amount: number;
  customer?: number | null;
  customer_name?: string;
  treasury_account?: number | null;
  treasury_account_name?: string;
  branch_name?: string;
  notes?: string;
}

export interface StockTransferLine {
  id?: number;
  product: number;
  product_name?: string;
  quantity: number;
  unit_cost?: number;
}

export interface StockTransfer {
  id: number;
  number?: string;
  transfer_date: string;
  status?: string;
  from_branch?: number | null;
  from_branch_name?: string;
  to_branch?: number | null;
  to_branch_name?: string;
  lines: StockTransferLine[];
}

export interface StockAdjustmentLine {
  id?: number;
  product: number;
  product_name?: string;
  system_quantity?: number;
  counted_quantity: number;
  unit_cost?: number;
  difference?: number;
  difference_value?: number;
}

export interface StockAdjustment {
  id: number;
  number?: string;
  adjustment_date: string;
  status?: string;
  branch?: number | null;
  branch_name?: string;
  kind?: string;
  lines: StockAdjustmentLine[];
}

export interface PosSession {
  id: number;
  branch?: number | null;
  branch_name?: string;
  treasury_account?: number | null;
  treasury_account_name?: string;
  status: string;
  opening_balance: number;
  expected_cash?: number | null;
  counted_cash?: number | null;
  cash_difference?: number | null;
}

export interface ZReport {
  date?: string;
  branch?: number | null;
  sales_count: number;
  sales_total: number;
  discount_total: number;
  tax_total: number;
  cash_total: number;
  bank_total: number;
  returns_count: number;
  returns_total: number;
  cash_returns: number;
  net_cash: number;
  net_total: number;
}

export interface IncomeStatement {
  revenue: number;
  cogs: number;
  gross_profit: number;
  standard_cost_variance: number;
  stock_difference: number;
  other_expenses: number;
  net_income: number;
}

export interface BalanceSheet {
  assets: number;
  liabilities: number;
  equity: number;
  net_income: number;
  total_equity: number;
  balanced: boolean;
  difference: number;
}

export interface ArAgingBuckets {
  current: number;
  "31_60": number;
  "61_90": number;
  over_90: number;
}

export interface ArAgingCustomerRow extends ArAgingBuckets {
  customer_name: string;
  total: number;
}

export interface ArAging {
  buckets: ArAgingBuckets;
  total: number;
  customers: ArAgingCustomerRow[];
}

export interface SalesByProductRow {
  product_name: string;
  sku?: string;
  quantity: number;
  revenue: number;
  cogs: number;
  gross_profit: number;
}

export interface SalesByCustomerRow {
  customer_name: string;
  invoices_count: number;
  sales: number;
  returns: number;
  net_sales: number;
}

export interface SalesByPeriodRow {
  period: string;
  count: number;
  total: number;
}

export interface StockReportRow {
  product_name: string;
  sku?: string;
  branch_name?: string;
  quantity: number;
  unit_cost: number;
  value: number;
  reorder_level?: number;
  low_stock?: boolean;
}

export function companyIdOf(user: User | null | undefined): number | null {
  if (!user || user.company == null) return null;
  if (typeof user.company === "number") return user.company;
  return user.company.id ?? null;
}

export function fmtMoney(n: number | string | null | undefined): string {
  const v = typeof n === "string" ? parseFloat(n) : n;
  if (v == null || Number.isNaN(v)) return "0.00";
  return v.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

export function fmtDate(d: string | null | undefined): string {
  return d ?? "—";
}
