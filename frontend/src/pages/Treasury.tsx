import { useState, type FormEvent } from "react";
import { apiGet, apiPost, companyIdOf, fmtMoney, type Account, type TreasuryAccount, type TreasuryTx } from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";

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

  const [txAccount, setTxAccount] = useState("");
  const [txKind, setTxKind] = useState("RECEIPT");
  const [txAmount, setTxAmount] = useState("");
  const [txDate, setTxDate] = useState(today());
  const [txDesc, setTxDesc] = useState("");
  const [txCounterpart, setTxCounterpart] = useState("");

  const accounts = useLoad<TreasuryAccount[]>(
    () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
    [companyId],
  );
  const transactions = useLoad<TreasuryTx[]>(
    () => apiGet<TreasuryTx[]>(`/treasury/transactions/?company=${companyId}`),
    [companyId],
  );
  const glAccounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    [companyId],
  );

  const refreshAccounts = async () => {
    const fresh = await apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`);
    accounts.setData(fresh);
  };
  const refreshTx = async () => {
    const fresh = await apiGet<TreasuryTx[]>(`/treasury/transactions/?company=${companyId}`);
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
      });
      setAccName("");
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
                  <th>الرصيد الحالي</th>
                </tr>
              </thead>
              <tbody>
                {(accounts.data ?? []).map((a) => (
                  <tr key={a.id}>
                    <td>{a.id}</td>
                    <td>{a.name}</td>
                    <td>{a.kind}</td>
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
