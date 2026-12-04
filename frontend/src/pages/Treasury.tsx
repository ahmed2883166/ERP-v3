import { useState, type FormEvent } from "react";
import { apiGet, apiPost, companyIdOf, fmtMoney, type Account, type TreasuryAccount, type TreasuryTx } from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";

function today(): string {
  return new Date().toISOString().slice(0, 10);
}

export default function TreasuryPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreateAccount = hasPerm("treasury:create");
  const canPostTx = hasPerm("treasury:post");
  const companyId = companyIdOf(user);
  const [accError, setAccError] = useState<string | null>(null);
  const [txError, setTxError] = useState<string | null>(null);
  const [savingAcc, setSavingAcc] = useState(false);
  const [savingTx, setSavingTx] = useState(false);

  const [accName, setAccName] = useState("");
  const [accKind, setAccKind] = useState("CASH");
  const [accCurrency, setAccCurrency] = useState("");

  const [txAccount, setTxAccount] = useState("");
  const [txKind, setTxKind] = useState("RECEIPT");
  const [txAmount, setTxAmount] = useState("");
  const [txDate, setTxDate] = useState(today());
  const [txDesc, setTxDesc] = useState("");
  const [txCounterpart, setTxCounterpart] = useState("");

  // فلاتر القوائم (بحث + حالة + نطاق تاريخ) — تُرسل للسيرفر مع كل تحميل.
  const [accSearch, setAccSearch] = useState("");
  const debouncedAccSearch = useDebouncedValue(accSearch);
  const [txSearch, setTxSearch] = useState("");
  const debouncedTxSearch = useDebouncedValue(txSearch);
  const [txStatus, setTxStatus] = useState("");
  const [txDateFrom, setTxDateFrom] = useState("");
  const [txDateTo, setTxDateTo] = useState("");

  const accountsQuery = () => {
    const q = new URLSearchParams();
    q.set("company", String(companyId));
    if (debouncedAccSearch) q.set("search", debouncedAccSearch);
    return `/treasury/accounts/?${q.toString()}`;
  };
  const txQuery = () => {
    const q = new URLSearchParams();
    q.set("company", String(companyId));
    if (debouncedTxSearch) q.set("search", debouncedTxSearch);
    if (txStatus) q.set("status", txStatus);
    if (txDateFrom) q.set("date_from", txDateFrom);
    if (txDateTo) q.set("date_to", txDateTo);
    return `/treasury/transactions/?${q.toString()}`;
  };

  const accounts = useLoad<TreasuryAccount[]>(
    () => apiGet<TreasuryAccount[]>(accountsQuery()),
    [companyId, debouncedAccSearch],
  );
  const transactions = useLoad<TreasuryTx[]>(
    () => apiGet<TreasuryTx[]>(txQuery()),
    [companyId, debouncedTxSearch, txStatus, txDateFrom, txDateTo],
  );
  const glAccounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    [companyId],
  );
  const currencies = useLoad<{
    base_currency: { id: number; code: string; name_ar: string };
    currencies: { id: number; code: string; name_ar: string }[];
  }>(
    () => apiGet<{
      base_currency: { id: number; code: string; name_ar: string };
      currencies: { id: number; code: string; name_ar: string }[];
    }>(`/currency/list/?company=${companyId}`),
    [companyId],
  );

  const refreshAccounts = async () => {
    const fresh = await apiGet<TreasuryAccount[]>(accountsQuery());
    accounts.setData(fresh);
  };
  const refreshTx = async () => {
    const fresh = await apiGet<TreasuryTx[]>(txQuery());
    transactions.setData(fresh);
  };

  const submitAccount = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    setAccError(null);
    setSavingAcc(true);
    try {
      await apiPost<TreasuryAccount>("/treasury/accounts/", {
        company: companyId,
        name: accName,
        kind: accKind,
        currency: accCurrency ? Number(accCurrency) : null,
      });
      setAccName("");
      setAccCurrency("");
      await refreshAccounts();
    } catch (err) {
      setAccError(err instanceof Error ? err.message : "تعذّر حفظ الحساب");
    } finally {
      setSavingAcc(false);
    }
  };

  const submitTx = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    setTxError(null);
    setSavingTx(true);
    try {
      await apiPost<TreasuryTx>("/treasury/transactions/", {
        company: companyId,
        treasury_account: Number(txAccount),
        kind: txKind,
        amount: Number(txAmount),
        transaction_date: txDate,
        description: txDesc,
        counterpart_account: txCounterpart ? Number(txCounterpart) : null,
      });
      setTxAmount("");
      setTxDesc("");
      setTxCounterpart("");
      await refreshTx();
      await refreshAccounts();
    } catch (err) {
      setTxError(err instanceof Error ? err.message : "تعذّر حفظ الحركة");
    } finally {
      setSavingTx(false);
    }
  };

  return (
    <div>
      <PageHeader title="الخزينة والبنوك" subtitle="حسابات النقدية والبنوك وحركات القبض والصرف" />
      <Card title="حسابات الخزينة والبنوك">
        <ListFilters
          search={accSearch}
          onSearchChange={setAccSearch}
          searchPlaceholder="ابحث باسم الحساب…"
          count={(accounts.data ?? []).length}
          onClear={() => setAccSearch("")}
        />
        {accounts.loading ? (
          <Loading />
        ) : accounts.error ? (
          <ErrorBox message={accounts.error} />
        ) : (accounts.data ?? []).length === 0 ? (
          <p className="muted">لا توجد حسابات بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>الاسم</th>
                  <th>النوع</th>
                  <th>العملة</th>
                  <th>الرصيد الحالي</th>
                </tr>
              </thead>
              <tbody>
                {(accounts.data ?? []).map((a) => (
                  <tr key={a.id}>
                    <td>{a.id}</td>
                    <td>{a.name}</td>
                    <td>{a.kind}</td>
                    <td>
                      {(currencies.data?.currencies ?? []).find((c) => c.id === a.currency)?.code
                        ?? currencies.data?.base_currency.code ?? "—"}
                    </td>
                    <td>{fmtMoney(a.current_balance)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {canCreateAccount && (
          <form className="form-grid" onSubmit={submitAccount}>
            <label className="field">
              <span>اسم الحساب *</span>
              <input value={accName} onChange={(e) => setAccName(e.target.value)} required />
            </label>
            <label className="field">
              <span>النوع *</span>
              <select value={accKind} onChange={(e) => setAccKind(e.target.value)}>
                <option value="CASH">نقدية (خزينة)</option>
                <option value="BANK">بنك</option>
              </select>
            </label>
            <label className="field">
              <span>العملة</span>
              <select value={accCurrency} onChange={(e) => setAccCurrency(e.target.value)}>
                <option value="">
                  — عملة الشركة ({currencies.data?.base_currency.code ?? "…"}) —
                </option>
                {(currencies.data?.currencies ?? [])
                  .filter((c) => c.id !== currencies.data?.base_currency.id)
                  .map((c) => (
                    <option key={c.id} value={String(c.id)}>
                      {c.code} — {c.name_ar}
                    </option>
                  ))}
              </select>
            </label>
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={savingAcc}>
                {savingAcc ? "جارٍ الحفظ…" : "إضافة حساب"}
              </button>
            </div>
          </form>
        )}
        <ErrorBox message={accError} />
      </Card>

      {canPostTx && (
        <Card title="حركات الخزينة">
        <form className="form-col" onSubmit={submitTx}>
          <div className="form-grid">
            <label className="field">
              <span>حساب الخزينة *</span>
              <select value={txAccount} onChange={(e) => setTxAccount(e.target.value)} required>
                <option value="">— اختر الحساب —</option>
                {(accounts.data ?? []).map((a) => (
                  <option key={a.id} value={String(a.id)}>
                    {a.name} ({a.kind})
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>نوع الحركة *</span>
              <select value={txKind} onChange={(e) => setTxKind(e.target.value)}>
                <option value="RECEIPT">قبض</option>
                <option value="PAYMENT">صرف</option>
              </select>
            </label>
            <label className="field">
              <span>المبلغ *</span>
              <input type="number" step="0.01" min="0" value={txAmount} onChange={(e) => setTxAmount(e.target.value)} required />
            </label>
            <label className="field">
              <span>التاريخ *</span>
              <input type="date" value={txDate} onChange={(e) => setTxDate(e.target.value)} required />
            </label>
            <label className="field">
              <span>الحساب المقابل (دفتر الأستاذ)</span>
              <select value={txCounterpart} onChange={(e) => setTxCounterpart(e.target.value)}>
                <option value="">— بدون حساب مقابل —</option>
                {(glAccounts.data ?? []).map((a) => (
                  <option key={a.id} value={String(a.id)}>
                    {a.code} — {a.name_ar}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>البيان</span>
              <input value={txDesc} onChange={(e) => setTxDesc(e.target.value)} />
            </label>
          </div>
          <ErrorBox message={txError} />
          <div className="form-actions">
            <button className="btn btn-primary" type="submit" disabled={savingTx}>
              {savingTx ? "جارٍ الحفظ…" : "تسجيل الحركة"}
            </button>
          </div>
        </form>
        </Card>
      )}

      <Card title="سجل الحركات">
        <ListFilters
          search={txSearch}
          onSearchChange={setTxSearch}
          searchPlaceholder="ابحث في البيان…"
          statusOptions={[
            { value: "RECEIPT", label: "قبض" },
            { value: "PAYMENT", label: "صرف" },
          ]}
          status={txStatus}
          onStatusChange={setTxStatus}
          showDates
          dateFrom={txDateFrom}
          dateTo={txDateTo}
          onDateFromChange={setTxDateFrom}
          onDateToChange={setTxDateTo}
          count={(transactions.data ?? []).length}
          onClear={() => {
            setTxSearch("");
            setTxStatus("");
            setTxDateFrom("");
            setTxDateTo("");
          }}
        />
        {transactions.loading ? (
          <Loading />
        ) : transactions.error ? (
          <ErrorBox message={transactions.error} />
        ) : (transactions.data ?? []).length === 0 ? (
          <p className="muted">لا توجد حركات بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>التاريخ</th>
                  <th>النوع</th>
                  <th>المبلغ</th>
                  <th>البيان</th>
                </tr>
              </thead>
              <tbody>
                {(transactions.data ?? []).map((t) => (
                  <tr key={t.id}>
                    <td>{t.id}</td>
                    <td>{t.transaction_date}</td>
                    <td>{t.kind === "RECEIPT" ? "قبض" : t.kind === "PAYMENT" ? "صرف" : t.kind}</td>
                    <td>{fmtMoney(t.amount)}</td>
                    <td>{t.description ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
