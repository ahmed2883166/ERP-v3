import {
  apiGet,
  apiPost,
  apiPostNoBody,
} from "../../api";

export interface PettyCashExpense {
  id: number;
  fund: number;
  company: number;
  expense_date: string;
  description: string;
  expense_account: number;
  expense_account_code?: string;
  expense_account_name?: string;
  amount: string;
  receipt_ref: string;
  journal?: number | null;
  journal_number?: string | null;
  status: string;
  created_at: string;
}

export interface PettyCashSettlement {
  id: number;
  fund: number;
  company: number;
  settlement_date: string;
  replenishment_amount: string;
  treasury_account: number;
  treasury_account_name?: string;
  transaction?: number | null;
  reversal_transaction?: number | null;
  status: string;
  created_at: string;
}

export interface PettyCashCount {
  id: number;
  fund: number;
  company: number;
  count_date: string;
  counted_amount: string;
  expected_amount: string;
  difference: string;
  notes: string;
  adjustment_journal?: number | null;
  adjustment_journal_number?: string | null;
  created_at: string;
}

export interface PettyCashHandover {
  id: number;
  fund: number;
  company: number;
  from_employee: number;
  from_employee_name?: string;
  to_employee: number;
  to_employee_name?: string;
  handover_date: string;
  counted_amount: string;
  expected_amount: string;
  difference: string;
  notes: string;
  adjustment_journal?: number | null;
  adjustment_journal_number?: string | null;
  created_at: string;
}

export interface PettyCashFund {
  id: number;
  company: number;
  name: string;
  code: string;
  custodian: number;
  custodian_name?: string;
  approved_amount: string;
  initial_funding_amount: string;
  funding_treasury_account: number;
  funding_treasury_account_name?: string;
  status: string;
  funding_transaction?: number | null;
  funding_journal?: number | null;
  current_balance: string;
  funded_total: string;
  spent_total: string;
  replenished_total: string;
  adjustments_total: string;
  replenishment_needed: string;
  expenses: PettyCashExpense[];
  settlements: PettyCashSettlement[];
  counts: PettyCashCount[];
  handovers: PettyCashHandover[];
  created_at: string;
}

function qs(params: Record<string, string | number | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== "") q.set(k, String(v));
  }
  const s = q.toString();
  return s ? `?${s}` : "";
}

export const pettyCashApi = {
  funds: {
    list: (company: number, opts?: { status?: string; search?: string }) =>
      apiGet<PettyCashFund[]>(
        `/petty_cash/funds/${qs({ company, status: opts?.status, search: opts?.search })}`,
      ),
    get: (id: number) => apiGet<PettyCashFund>(`/petty_cash/funds/${id}/`),
    create: (body: unknown) =>
      apiPost<PettyCashFund>("/petty_cash/funds/", body),
    expense: (id: number, body: unknown) =>
      apiPost<PettyCashExpense>(`/petty_cash/funds/${id}/expense/`, body),
    settle: (id: number, body: unknown) =>
      apiPost<PettyCashSettlement>(`/petty_cash/funds/${id}/settle/`, body),
    count: (id: number, body: unknown) =>
      apiPost<PettyCashCount>(`/petty_cash/funds/${id}/count/`, body),
    handover: (id: number, body: unknown) =>
      apiPost<PettyCashHandover>(`/petty_cash/funds/${id}/handover/`, body),
    close: (id: number, body: unknown) =>
      apiPost<PettyCashFund>(`/petty_cash/funds/${id}/close/`, body),
    // إلغاء تمويل صندوق أُنشئ بالخطأ: عكس حركة التمويل وقيدها.
    cancelFunding: (id: number) =>
      apiPost<PettyCashFund>(`/petty_cash/funds/${id}/cancel-funding/`, {}),
  },
  expenses: {
    reverse: (id: number) =>
      apiPostNoBody<PettyCashExpense>(`/petty_cash/expenses/${id}/reverse/`),
  },
  settlements: {
    reverse: (id: number) =>
      apiPostNoBody<PettyCashSettlement>(
        `/petty_cash/settlements/${id}/reverse/`,
      ),
  },
};
