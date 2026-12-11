// Shared helpers for the contracting (Phase 4) pages: status labels,
// Bootstrap status pills, and the common lookups (projects, contracts,
// branches, products, customers, suppliers, treasury).
import {
  companyIdOf,
  contractingApi,
  type Branch,
  type ContractingContract,
  type ContractingProject,
  type Partner,
  type Product,
  type Subcontractor,
  type SubcontractorContract,
  type TreasuryAccount,
} from "../../api";
import { useAuth } from "../../auth";
import { useLoad } from "../../components/ui";
import { useLookups as useCommercialLookups } from "../commercial";
import { todayISO } from "../../dates";

export function today(): string {
  return todayISO();
}

export const PROJECT_STATUS_AR: Record<string, string> = {
  PLANNING: "تخطيط",
  ACTIVE: "جاري",
  ON_HOLD: "متوقف مؤقتًا",
  COMPLETED: "مكتمل",
  CANCELLED: "ملغى",
};

export const CONTRACT_STATUS_AR: Record<string, string> = {
  DRAFT: "مسودة",
  ACTIVE: "ساري",
  COMPLETED: "منتهي",
  CANCELLED: "ملغى",
};

export const BILLING_STATUS_AR: Record<string, string> = {
  DRAFT: "مسودة",
  SUBMITTED: "مقدَّم",
  APPROVED: "معتمَد",
  PAID: "مدفوع",
  REVERSED: "معكوس",
};

export const POSTED_STATUS_AR: Record<string, string> = {
  DRAFT: "مسودة",
  POSTED: "مرحّل",
  REVERSED: "معكوس",
};

const PILL_CLASS: Record<string, string> = {
  PLANNING: "bg-secondary",
  ACTIVE: "bg-primary",
  ON_HOLD: "bg-warning text-dark",
  COMPLETED: "bg-success",
  CANCELLED: "bg-danger",
  DRAFT: "bg-secondary",
  SUBMITTED: "bg-info text-dark",
  APPROVED: "bg-success",
  PAID: "bg-success",
  POSTED: "bg-success",
  REVERSED: "bg-danger",
};

export function StatusPill({
  status,
  labels,
}: {
  status?: string | null;
  labels: Record<string, string>;
}) {
  if (!status) return <>—</>;
  return (
    <span className={`badge ${PILL_CLASS[status] ?? "bg-secondary"}`}>
      {labels[status] ?? status}
    </span>
  );
}

export interface LoadState<T> {
  data: T | null;
  loading: boolean;
  error: string | null;
  setData: (d: T | null) => void;
}

export interface ContractingLookups {
  companyId: number | null;
  projects: LoadState<ContractingProject[]>;
  contracts: LoadState<ContractingContract[]>;
  subcontractors: LoadState<Subcontractor[]>;
  subContracts: LoadState<SubcontractorContract[]>;
  branches: LoadState<Branch[]>;
  products: LoadState<Product[]>;
  customers: LoadState<Partner[]>;
  suppliers: LoadState<Partner[]>;
  treasury: LoadState<TreasuryAccount[]>;
}

/** Company id + every lookup the contracting pages share. */
export function useContractingLookups(): ContractingLookups {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const commercial = useCommercialLookups(companyId);
  const projects = useLoad<ContractingProject[]>(
    () => contractingApi.projects.list(companyId ?? 0),
    [companyId],
  );
  const contracts = useLoad<ContractingContract[]>(
    () => contractingApi.contracts.list(companyId ?? 0),
    [companyId],
  );
  const subcontractors = useLoad<Subcontractor[]>(
    () => contractingApi.subcontractors.list(companyId ?? 0),
    [companyId],
  );
  const subContracts = useLoad<SubcontractorContract[]>(
    () => contractingApi.subContracts.list(companyId ?? 0),
    [companyId],
  );
  return {
    companyId,
    projects,
    contracts,
    subcontractors,
    subContracts,
    branches: commercial.branches,
    products: commercial.products,
    customers: commercial.customers,
    suppliers: commercial.suppliers,
    treasury: commercial.treasury,
  };
}
