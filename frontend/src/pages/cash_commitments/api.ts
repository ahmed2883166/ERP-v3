import {
  apiGet,
  apiPost,
  apiPostNoBody,
} from "../../api";

export interface CashCommitmentPayment {
  id: number;
  commitment: number;
  company: number;
  treasury_account: number;
  treasury_account_name?: string;
  amount: string;
  exchange_rate: string;
  amount_base: string;
  payment_date: string;
  transaction?: number | null;
  reversal_transaction?: number | null;
  status: string;
  created_at: string;
}

export interface CashCommitment {
  id: number;
  company: number;
  type: string;
  title: string;
  description: string;
  amount: string;
  currency: number;
  currency_code?: string;
  exchange_rate: string;
  due_date: string;
  payable_account: number;
  payable_account_code?: string;
  payable_account_name?: string;
  status: string;
  amount_base: string;
  paid_amount: string;
  paid_base: string;
  remaining_amount: string;
  remaining_base: string;
  payments: CashCommitmentPayment[];
  created_at: string;
}

export interface PlanningMonth {
  month: number;
  label_ar: string;
  due_base: string;
  paid_base: string;
  remaining_base: string;
  commitments_count: number;
}

export interface MonthlyPlanning {
  year: number;
  as_of: string;
  currency: string;
  cash_available: string;
  overdue_before_year_base: string;
  overdue_count: number;
  totals: {
    due_base: string;
    paid_base: string;
    remaining_base: string;
  };
  months: PlanningMonth[];
}

function qs(params: Record<string, string | number | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== "") q.set(k, String(v));
  }
  const s = q.toString();
  return s ? `?${s}` : "";
}

export const cashCommitmentsApi = {
  commitments: {
    list: (
      company: number,
      opts?: { type?: string; status?: string; search?: string },
    ) =>
      apiGet<CashCommitment[]>(
        `/cash_commitments/commitments/${qs({
          company,
          type: opts?.type,
          status: opts?.status,
          search: opts?.search,
        })}`,
      ),
    get: (id: number) =>
      apiGet<CashCommitment>(`/cash_commitments/commitments/${id}/`),
    create: (body: unknown) =>
      apiPost<CashCommitment>("/cash_commitments/commitments/", body),
    pay: (id: number, body: unknown) =>
      apiPost<CashCommitmentPayment>(
        `/cash_commitments/commitments/${id}/pay/`,
        body,
      ),
    planning: (company: number, year: number) =>
      apiGet<MonthlyPlanning>(
        `/cash_commitments/commitments/planning/${qs({ company, year })}`,
      ),
  },
  payments: {
    reverse: (id: number) =>
      apiPostNoBody<CashCommitmentPayment>(
        `/cash_commitments/payments/${id}/reverse/`,
      ),
  },
};
