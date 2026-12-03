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
  barcode?: string;
  sale_price: number;
  cost_price?: number;
  tax_rate?: number;
  category?: number | null;
  category_name?: string;
}

export interface StockRow {
  product_name: string;
  quantity: number;
  product?: number;
  branch?: number;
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
