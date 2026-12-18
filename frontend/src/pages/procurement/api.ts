// أنواع ومسارات المشتريات الداخلية (البنود 3، 5، 6، 10).
// ملف محلي للموديول — لا يعدّل api.ts المركزي.
import {
  apiDelete,
  apiGet,
  apiPost,
  apiPostNoBody,
  apiPut,
} from "../../api";

export const PROC_BASE = "/procurement";

export const PROC_STATUS_AR: Record<string, string> = {
  DRAFT: "مسودة",
  SUBMITTED: "مقدَّم",
  REVIEWED: "مراجَع",
  CONVERTED: "محوَّل",
  CANCELLED: "ملغي",
  POSTED: "مرحّل",
  REVERSED: "معكوس",
  ACCEPTED: "مستلَمة",
  APPROVED: "معتمد",
  REJECTED: "مرفوض",
  PARTIAL: "جزئي",
  RECEIVED: "مستلَم",
  OPEN: "مفتوح",
  CLOSED: "مغلق",
  CONFIRMED: "مؤكد",
  INVOICED: "مفوتر",
  PENDING_APPROVAL: "بانتظار الاعتماد",
};

export function procStatusAr(s?: string | null): string {
  if (!s) return "—";
  return PROC_STATUS_AR[s] ?? s;
}

export interface RequisitionLine {
  id: number;
  product: number;
  product_name?: string;
  quantity: number;
  estimated_unit_cost: number | string;
  line_total?: number | string;
  notes?: string;
}

export interface PurchaseRequisition {
  id: number;
  branch: number;
  branch_name?: string;
  number: string;
  requisition_date: string;
  department: string;
  purpose: string;
  status: string;
  requester?: number | null;
  requester_name?: string;
  reviewer?: number | null;
  reviewer_name?: string | null;
  reviewed_at?: string | null;
  converted_rfq?: number | null;
  converted_order?: number | null;
  total: number | string;
  notes?: string;
  lines: RequisitionLine[];
  created_at?: string;
}

export interface LandedCostLine {
  id: number;
  kind: string;
  description?: string;
  amount: number | string;
}

export interface LandedCostAllocation {
  id: number;
  invoice_line: number;
  product: number;
  product_name?: string;
  allocated_amount: number | string;
  cost_method: string;
  basis_weight: number | string;
  remaining_quantity: number | string;
  consumed_quantity: number | string;
  unit_extra: number | string;
  old_unit_cost: number | string;
  new_unit_cost: number | string;
}

export interface LandedCostDocument {
  id: number;
  branch: number;
  purchase_invoice: number;
  invoice_number?: string;
  supplier: number;
  supplier_name?: string;
  number: string;
  document_date: string;
  allocation_basis: string;
  status: string;
  total_amount: number | string;
  journal_entry?: number | null;
  journal_number?: string | null;
  posted_at?: string | null;
  notes?: string;
  cost_lines: LandedCostLine[];
  allocations: LandedCostAllocation[];
  created_at?: string;
}

export interface CustomerRefund {
  id: number;
  branch: number;
  customer: number;
  customer_name?: string;
  receipt: number;
  receipt_number?: string;
  receipt_remaining?: string;
  treasury_account: number;
  treasury_name?: string;
  treasury_transaction?: number | null;
  number: string;
  refund_date: string;
  amount: number | string;
  status: string;
  journal_number?: string | null;
  notes?: string;
  created_at?: string;
}

export interface SupplierRefund {
  id: number;
  branch: number;
  supplier: number;
  supplier_name?: string;
  purchase_return: number;
  return_number?: string;
  return_remaining?: string;
  method: string;
  treasury_account: number;
  treasury_name?: string;
  treasury_transaction?: number | null;
  number: string;
  refund_date: string;
  amount: number | string;
  status: string;
  journal_number?: string | null;
  notes?: string;
  created_at?: string;
}

export interface ServiceAcceptanceLine {
  id: number;
  purchase_order_line: number;
  product_name?: string;
  quantity_accepted: number;
  notes?: string;
}

export interface PurchaseServiceAcceptance {
  id: number;
  branch: number;
  supplier: number;
  supplier_name?: string;
  purchase_order: number;
  order_number?: string;
  number: string;
  acceptance_date: string;
  status: string;
  received_by?: number | null;
  received_by_name?: string | null;
  notes?: string;
  lines: ServiceAcceptanceLine[];
  created_at?: string;
}

export const COST_KIND_AR: Record<string, string> = {
  FREIGHT: "شحن/نقل",
  CLEARANCE: "تخليص جمركي",
  CUSTOMS: "جمارك/رسوم",
  OTHER: "أخرى",
};

export async function listRequisitions(q: string): Promise<PurchaseRequisition[]> {
  return apiGet<PurchaseRequisition[]>(`${PROC_BASE}/requisitions/?${q}`);
}
export async function createRequisition(
  body: unknown,
): Promise<PurchaseRequisition> {
  return apiPost<PurchaseRequisition>(`${PROC_BASE}/requisitions/`, body);
}
export async function requisitionAction(
  id: number,
  action: string,
  body?: unknown,
): Promise<PurchaseRequisition> {
  if (body === undefined) {
    return apiPostNoBody<PurchaseRequisition>(
      `${PROC_BASE}/requisitions/${id}/${action}/`,
    );
  }
  return apiPost<PurchaseRequisition>(
    `${PROC_BASE}/requisitions/${id}/${action}/`,
    body,
  );
}
export async function deleteRequisition(id: number): Promise<void> {
  return apiDelete<void>(`${PROC_BASE}/requisitions/${id}/`);
}

export async function listLandedCosts(q: string): Promise<LandedCostDocument[]> {
  return apiGet<LandedCostDocument[]>(`${PROC_BASE}/landed-costs/?${q}`);
}
export async function createLandedCost(
  body: unknown,
): Promise<LandedCostDocument> {
  return apiPost<LandedCostDocument>(`${PROC_BASE}/landed-costs/`, body);
}
export async function landedCostAction(
  id: number,
  action: "post" | "reverse",
): Promise<LandedCostDocument> {
  return apiPostNoBody<LandedCostDocument>(
    `${PROC_BASE}/landed-costs/${id}/${action}/`,
  );
}

export async function listCustomerRefunds(q: string): Promise<CustomerRefund[]> {
  return apiGet<CustomerRefund[]>(`${PROC_BASE}/customer-refunds/?${q}`);
}
export async function createCustomerRefund(
  body: unknown,
): Promise<CustomerRefund> {
  return apiPost<CustomerRefund>(`${PROC_BASE}/customer-refunds/`, body);
}
export async function customerRefundAction(
  id: number,
  action: "post" | "reverse",
): Promise<CustomerRefund> {
  return apiPostNoBody<CustomerRefund>(
    `${PROC_BASE}/customer-refunds/${id}/${action}/`,
  );
}

export async function listSupplierRefunds(q: string): Promise<SupplierRefund[]> {
  return apiGet<SupplierRefund[]>(`${PROC_BASE}/supplier-refunds/?${q}`);
}
export async function createSupplierRefund(
  body: unknown,
): Promise<SupplierRefund> {
  return apiPost<SupplierRefund>(`${PROC_BASE}/supplier-refunds/`, body);
}
export async function supplierRefundAction(
  id: number,
  action: "post" | "reverse",
): Promise<SupplierRefund> {
  return apiPostNoBody<SupplierRefund>(
    `${PROC_BASE}/supplier-refunds/${id}/${action}/`,
  );
}

export async function listServiceAcceptances(
  q: string,
): Promise<PurchaseServiceAcceptance[]> {
  return apiGet<PurchaseServiceAcceptance[]>(
    `${PROC_BASE}/service-acceptances/?${q}`,
  );
}
export async function createServiceAcceptance(
  body: unknown,
): Promise<PurchaseServiceAcceptance> {
  return apiPost<PurchaseServiceAcceptance>(
    `${PROC_BASE}/service-acceptances/`,
    body,
  );
}
export async function serviceAcceptanceAction(
  id: number,
  action: "accept" | "cancel",
): Promise<PurchaseServiceAcceptance> {
  return apiPostNoBody<PurchaseServiceAcceptance>(
    `${PROC_BASE}/service-acceptances/${id}/${action}/`,
  );
}

export async function updateRequisition(
  id: number,
  body: unknown,
): Promise<PurchaseRequisition> {
  return apiPut<PurchaseRequisition>(
    `${PROC_BASE}/requisitions/${id}/`,
    body,
  );
}
