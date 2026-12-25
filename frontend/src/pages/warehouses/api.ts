// واجهة المخازن ومواقع التخزين — مساعدات API محلية (لا تعديل على api.ts المركزي).
import {
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  apiPostNoBody,
} from "../../api";

export interface Warehouse {
  id: number;
  company?: number;
  branch: number;
  branch_name?: string;
  code: string;
  name: string;
  is_transit: boolean;
  is_default: boolean;
  is_active: boolean;
  address?: string;
  notes?: string;
  locations_count?: number;
  created_at?: string;
}

export interface StorageLocation {
  id: number;
  company?: number;
  warehouse: number;
  warehouse_name?: string;
  parent: number | null;
  parent_name?: string;
  code: string;
  name: string;
  kind: "ZONE" | "SHELF" | "BIN";
  is_active: boolean;
  full_path?: string;
  created_at?: string;
}

export interface WarehouseTransferLine {
  id?: number;
  product: number;
  product_name?: string;
  quantity: number | string;
  unit_cost?: number | string;
  batch?: number | null;
  serial_numbers?: string[];
}

export interface WarehouseTransfer {
  id: number;
  company?: number;
  branch: number;
  branch_name?: string;
  from_warehouse: number;
  from_warehouse_name?: string;
  to_warehouse: number;
  to_warehouse_name?: string;
  number: string;
  transfer_date: string;
  status: "DRAFT" | "POSTED" | "CANCELLED";
  notes?: string;
  lines: WarehouseTransferLine[];
  /** التحويل الأصلي الذي يعكسه هذا المستند (null لتحويل عادي). */
  reverses?: number | null;
  /** رقم المستند العكسي إن كان هذا التحويل معكوسًا. */
  reversal_number?: string | null;
  /** معكوس بمستند عكسي مرحّل — زر العكس يختفي. */
  is_reversed?: boolean;
  created_at?: string;
}

export interface WarehouseStockRow {
  product_id: number;
  product_name: string;
  product_sku: string;
  warehouse_id: number;
  warehouse_code: string;
  quantity: string;
  average_cost: string;
  value: string;
  // بند ٢٠٦: القيمة الدفترية مقابل قيمة الطبقات، وحالة الصف.
  book_value: string;
  layers_value: string;
  book_value_gap: string;
  book_value_state: "OK" | "BELOW_LAYERS" | "UNVALUED" | "NEGATIVE";
}

// قراءة خفيفة لكل مخازن الشركة (كود + اسم + فرع) — لاختيار وجهة تحويل
// في فرع آخر بلا كشف أرصدة ذلك المخزن ولا مواقعه ولا تفاصيله.
export interface WarehouseLookupRow {
  id: number;
  code: string;
  name: string;
  branch: number;
  branch_name?: string;
}

// كمية صنف في مخزن — كمية فقط، بلا تكلفة ولا قيمة (لاختيار وجهة تحويل
// أو طلب مخزون من فرع آخر).
export interface WarehouseAvailabilityRow {
  warehouse_id: number;
  warehouse_code: string;
  warehouse_name: string;
  branch: number;
  branch_name?: string;
  quantity: string;
}

export const KIND_AR: Record<string, string> = {
  ZONE: "منطقة",
  SHELF: "رف",
  BIN: "خانة",
};

export function warehousesUrl(companyId: number | null, extra = ""): string {
  const q = new URLSearchParams({ company: String(companyId ?? "") });
  if (extra) {
    for (const [k, v] of new URLSearchParams(extra)) q.set(k, v);
  }
  return `/warehouses/warehouses/?${q.toString()}`;
}

export const warehousesApi = {
  list: (companyId: number | null, opts?: { branch?: number | string }) =>
    apiGet<Warehouse[]>(
      warehousesUrl(
        companyId,
        opts?.branch ? `branch=${opts.branch}` : "",
      ),
    ),
  create: (body: unknown) =>
    apiPost<Warehouse>("/warehouses/warehouses/", body),
  update: (id: number, body: unknown) =>
    apiPatch<Warehouse>(`/warehouses/warehouses/${id}/`, body),
  remove: (id: number) => apiDelete(`/warehouses/warehouses/${id}/`),
  setDefault: (id: number) =>
    apiPostNoBody<Warehouse>(`/warehouses/warehouses/${id}/set-default/`),
  // الـendpoint بيرجّع كائنًا لا مصفوفة (بند ٢٠٦): الصفوف مع عدّادي
  // القيمة الدفترية. النوع القديم كان يكذب على الكود ويكسر أول مستخدم.
  stock: (id: number) =>
    apiGet<{
      rows: WarehouseStockRow[];
      below_layers_count: number;
      unvalued_count: number;
    }>(`/warehouses/warehouses/${id}/stock/`),
  lookup: (companyId: number | null) =>
    apiGet<WarehouseLookupRow[]>(
      `/warehouses/warehouses/lookup/?company=${companyId ?? ""}`,
    ),
  availability: (companyId: number | null, productId: number) =>
    apiGet<WarehouseAvailabilityRow[]>(
      `/warehouses/warehouses/availability/?company=${companyId ?? ""}&product=${productId}`,
    ),
  locations: (companyId: number | null, warehouseId: number) =>
    apiGet<StorageLocation[]>(
      `/warehouses/locations/?company=${companyId}&warehouse=${warehouseId}`,
    ),
  createLocation: (body: unknown) =>
    apiPost<StorageLocation>("/warehouses/locations/", body),
  removeLocation: (id: number) =>
    apiDelete(`/warehouses/locations/${id}/`),
  locationBalances: (id: number) =>
    apiGet<{ product_id: number; product_name: string; product_sku: string; quantity: string }[]>(
      `/warehouses/locations/${id}/balances/`,
    ),
  transfers: (companyId: number | null) =>
    apiGet<WarehouseTransfer[]>(
      `/warehouses/transfers/?company=${companyId}`,
    ),
  createTransfer: (body: unknown) =>
    apiPost<WarehouseTransfer>("/warehouses/transfers/", body),
  postTransfer: (id: number) =>
    apiPostNoBody<WarehouseTransfer>(`/warehouses/transfers/${id}/post/`),
  cancelTransfer: (id: number) =>
    apiPostNoBody<WarehouseTransfer>(`/warehouses/transfers/${id}/cancel/`),
  /** عكس تحويل مرحّل: مستند عكسي من مخزن الوجهة إلى مخزن المصدر. */
  reverseTransfer: (id: number, reason: string) =>
    apiPost<WarehouseTransfer>(`/warehouses/transfers/${id}/reverse/`, { reason }),
};
