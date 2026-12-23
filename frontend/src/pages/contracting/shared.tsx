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
import { StatusBadge, useLoad } from "../../components/ui";
import { useLookups as useCommercialLookups } from "../commercial";
import { todayISO } from "../../dates";
import { useState } from "react";
import { useDebouncedValue } from "../../components/ListFilters";
import { labelOfStatus } from "../../labels";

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

// ألوان الحالة في المقاولات كانت شارات Bootstrap صلبة (bg-success/bg-warning…)
// تختلف عن شارات باقي البرنامج. بنفس المفاتيح، الشكل بقى شارة البرنامج
// الموحّدة (StatusBadge) بنفس ألوان الدلالة: رمادي/كهرماني/أزرق/أخضر/أحمر.
const PILL_TONE: Record<string, "grey" | "amber" | "blue" | "green" | "red"> = {
  secondary: "grey",
  warning: "amber",
  info: "blue",
  primary: "blue",
  success: "green",
  danger: "red",
};

export function StatusPill({
  status,
  labels,
}: {
  status?: string | null;
  labels: Record<string, string>;
}) {
  if (!status) return <>—</>;
  const cls = (PILL_CLASS[status] ?? "bg-secondary").split(" ")[0].replace("bg-", "");
  return (
    <StatusBadge tone={PILL_TONE[cls] ?? "grey"}>
      {labelOfStatus(labels, status)}
    </StatusBadge>
  );
}

function primitiveValues(row: unknown): unknown[] {
  if (!row || typeof row !== "object") return [];
  return Object.values(row as Record<string, unknown>).filter(
    (value) => typeof value === "string" || typeof value === "number",
  );
}

/**
 * بحث موحّد لقوائم المقاولات: كل شاشة عندها قايمة بلا أي بحث، فالمستخدم
 * بيدور بعينه. الهوك بيفلتر في الواجهة على المفاتيح اللي تخص الشاشة.
 */
export function useRowFilter<T>(rows: T[], keys?: (row: T) => unknown[]) {
  const [search, setSearch] = useState("");
  const needle = useDebouncedValue(search).trim();
  const filtered = needle
    ? rows.filter((row) =>
        (keys ? keys(row) : primitiveValues(row))
          .filter((value) => value !== null && value !== undefined && value !== "")
          .some((value) => String(value).includes(needle)),
      )
    : rows;
  return { search, setSearch, filtered };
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
