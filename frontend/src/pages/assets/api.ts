// مساعدات API الخاصة بصفحات الأصول (نقل + جرد فعلي) — محلية لهذا
// المجلد فقط، ولا تمسّ src/api.ts المركزي.
import {
  apiDelete,
  apiGet,
  apiPost,
  apiPostNoBody,
} from "../../api";

export interface AssetMovement {
  id: number;
  company?: number;
  asset: number;
  asset_code?: string;
  asset_name?: string;
  document_number: string;
  movement_date: string;
  from_branch?: number | null;
  from_branch_name?: string | null;
  to_branch?: number | null;
  to_branch_name?: string | null;
  from_employee?: number | null;
  from_employee_name?: string | null;
  to_employee?: number | null;
  to_employee_name?: string | null;
  from_custodian?: string;
  to_custodian?: string;
  from_location?: string;
  to_location?: string;
  reason?: string;
  notes?: string;
  status: string;
  status_label?: string;
  created_at?: string;
  completed_at?: string | null;
  /** قيد نقل الأصل بين الفروع (asset_branch_transfer). */
  journal_entry?: number | null;
  journal_number?: string | null;
}

export interface AssetPhysicalInventoryLine {
  id: number;
  inventory: number;
  asset: number;
  asset_code?: string;
  asset_name?: string;
  expected_branch?: number | null;
  expected_branch_name?: string | null;
  expected_location?: string;
  expected_custodian?: string;
  counted_branch?: number | null;
  counted_branch_name?: string | null;
  counted_location?: string;
  counted_custodian?: string;
  found: boolean;
  result: string;
  result_label?: string;
  resolved: boolean;
  resolution: string;
  resolution_label?: string;
  resolution_note?: string;
  movement?: number | null;
  movement_number?: string | null;
  notes?: string;
}

export interface AssetPhysicalInventory {
  id: number;
  company?: number;
  document_number: string;
  branch?: number | null;
  branch_name?: string | null;
  count_date: string;
  status: string;
  status_label?: string;
  notes?: string;
  lines: AssetPhysicalInventoryLine[];
  found_count?: number;
  missing_count?: number;
  moved_count?: number;
  unresolved_count?: number;
  created_at?: string;
}

export interface PhysicalInventorySummary {
  id: number;
  document_number: string;
  count_date: string;
  status: string;
  total: number;
  found: number;
  missing: number;
  moved: number;
  missing_codes: string[];
  moved_codes: string[];
  unresolved: number;
  unresolved_codes: string[];
}

export const assetMovementsApi = {
  list: (company: number, opts?: { status?: string; asset?: number }) => {
    const q = new URLSearchParams({ company: String(company) });
    if (opts?.status) q.set("status", opts.status);
    if (opts?.asset) q.set("asset", String(opts.asset));
    return apiGet<AssetMovement[]>(`/assets/movements/?${q.toString()}`);
  },
  create: (body: unknown) =>
    apiPost<AssetMovement>("/assets/movements/", body),
  complete: (id: number) =>
    apiPostNoBody<AssetMovement>(`/assets/movements/${id}/complete/`),
  cancel: (id: number) =>
    apiPostNoBody<AssetMovement>(`/assets/movements/${id}/cancel/`),
  remove: (id: number) => apiDelete(`/assets/movements/${id}/`),
};

export const assetPhysicalApi = {
  list: (company: number, opts?: { status?: string }) => {
    const q = new URLSearchParams({ company: String(company) });
    if (opts?.status) q.set("status", opts.status);
    return apiGet<AssetPhysicalInventory[]>(
      `/assets/physical-inventories/?${q.toString()}`,
    );
  },
  get: (id: number) =>
    apiGet<AssetPhysicalInventory>(`/assets/physical-inventories/${id}/`),
  create: (body: unknown) =>
    apiPost<AssetPhysicalInventory>("/assets/physical-inventories/", body),
  complete: (id: number) =>
    apiPostNoBody<PhysicalInventorySummary>(
      `/assets/physical-inventories/${id}/complete/`,
    ),
  summary: (id: number) =>
    apiGet<PhysicalInventorySummary>(
      `/assets/physical-inventories/${id}/summary/`,
    ),
  markLine: (
    inventoryId: number,
    lineId: number,
    body: {
      counted_branch?: number | null;
      counted_location?: string;
      counted_custodian?: string;
      found?: boolean;
      notes?: string;
    },
  ) =>
    apiPost<AssetPhysicalInventoryLine>(
      `/assets/physical-inventories/${inventoryId}/lines/${lineId}/mark/`,
      body,
    ),
  resolveLine: (
    inventoryId: number,
    lineId: number,
    body: { resolution: string; note?: string },
  ) =>
    apiPost<AssetPhysicalInventoryLine>(
      `/assets/physical-inventories/${inventoryId}/lines/${lineId}/resolve/`,
      body,
    ),
};

export const MOVEMENT_STATUS_LABELS: Record<string, string> = {
  OPEN: "مفتوح",
  COMPLETED: "مكتمل",
  CANCELLED: "ملغى",
};

export const COUNT_RESULT_LABELS: Record<string, string> = {
  FOUND: "موجود",
  MISSING: "مفقود",
  MOVED: "منقول",
};

export interface AssetImpairmentReversal {
  id: number;
  asset: number;
  asset_code?: string;
  asset_name?: string;
  component?: number | null;
  component_code?: string | null;
  status: string;
  status_label?: string;
  event_date: string;
  recoverable_value: string;
  hypothetical_book_value: string;
  carrying_amount_before: string;
  reversal_amount: string;
  carrying_amount_after: string;
  is_capped: boolean;
  notes?: string;
  journal_number?: string | null;
  /** معرّفا القيدين: الأصلي والعكسي — بيفتحوا كارت القيد. */
  journal_entry?: number | null;
  reversal_journal?: number | null;
  reversal_journal_number?: string | null;
}

export const impairmentReversalsApi = {
  list: (company: number, asset: number) => {
    const q = new URLSearchParams({
      company: String(company),
      asset: String(asset),
    });
    return apiGet<AssetImpairmentReversal[]>(
      `/assets/impairment-reversals/?${q.toString()}`,
    );
  },
  create: (body: {
    asset: number;
    component?: number | null;
    recoverable_value: number;
    event_date: string;
    notes?: string;
  }) => apiPost<AssetImpairmentReversal>("/assets/impairment-reversals/", body),
  post: (id: number) =>
    apiPostNoBody<AssetImpairmentReversal>(
      `/assets/impairment-reversals/${id}/post/`,
    ),
  reverse: (id: number) =>
    apiPost<AssetImpairmentReversal>(
      `/assets/impairment-reversals/${id}/reverse/`,
      {},
    ),
};

export const IMPAIRMENT_REVERSAL_STATUS_LABELS: Record<string, string> = {
  DRAFT: "مسودة",
  POSTED: "مرحّل",
  REVERSED: "معكوس",
};


export interface AssetInsuranceClaim {
  id: number;
  asset: number;
  asset_code?: string;
  asset_name?: string;
  incident_date: string;
  incident_type: string;
  incident_type_label?: string;
  description?: string;
  net_book_value_at_incident: string;
  damage_loss_amount: string;
  claimed_amount: string;
  approved_amount?: string | null;
  approval_date?: string | null;
  entitlement_journal?: number | null;
  entitlement_journal_number?: string | null;
  collected_amount: string;
  outstanding_amount: string;
  status: string;
  status_label?: string;
  collections: {
    id: number;
    collection_date: string;
    amount: string;
    treasury_name?: string;
    journal_number?: string;
    is_reversed?: boolean;
  }[];
}

export const insuranceClaimsApi = {
  list: (company: number) =>
    apiGet<AssetInsuranceClaim[]>(
      `/assets/insurance-claims/?company=${company}`,
    ),
  create: (company: number, body: unknown) =>
    apiPost<AssetInsuranceClaim>(
      `/assets/insurance-claims/?company=${company}`,
      body,
    ),
  approve: (id: number, body: unknown) =>
    apiPost<AssetInsuranceClaim>(`/assets/insurance-claims/${id}/approve/`, body),
  collect: (id: number, body: unknown) =>
    apiPost<AssetInsuranceClaim>(`/assets/insurance-claims/${id}/collect/`, body),
  reject: (id: number) =>
    apiPost<AssetInsuranceClaim>(`/assets/insurance-claims/${id}/reject/`, {}),
  dispute: (id: number) =>
    apiPost<AssetInsuranceClaim>(`/assets/insurance-claims/${id}/dispute/`, {}),
  settle: (id: number, body: unknown) =>
    apiPost<AssetInsuranceClaim>(`/assets/insurance-claims/${id}/settle/`, body),
  reverseApproval: (id: number) =>
    apiPost<AssetInsuranceClaim>(`/assets/insurance-claims/${id}/reverse-approval/`, {}),
  reverseCollection: (id: number, collection: number) =>
    apiPost<AssetInsuranceClaim>(`/assets/insurance-claims/${id}/reverse-collection/`, { collection }),
};

export interface AssetEstimateChange {
  id: number;
  asset: number;
  component?: number | null;
  component_code?: string | null;
  effective_date: string;
  reason: string;
  old_salvage_value: string;
  new_salvage_value: string;
  old_remaining_life_months: string;
  new_remaining_life_months: string;
  old_declining_rate?: string | null;
  new_declining_rate?: string | null;
  old_remaining_units?: string | null;
  new_remaining_units?: string | null;
  book_value_at_effective: string;
  accumulated_at_effective: string;
  previous_monthly_amount: string;
  new_monthly_amount: string;
  created_by_name?: string | null;
  created_at?: string;
}

export const estimateChangesApi = {
  list: (asset: number) =>
    apiGet<AssetEstimateChange[]>(`/assets/assets/${asset}/estimate-changes/`),
  create: (
    asset: number,
    body: {
      component?: number | null;
      effective_date: string;
      reason: string;
      new_salvage_value?: number;
      new_remaining_life_months?: number;
      new_declining_rate?: number;
      new_remaining_units?: number;
    },
  ) =>
    apiPost<AssetEstimateChange>(
      `/assets/assets/${asset}/change-estimate/`,
      body,
    ),
};
