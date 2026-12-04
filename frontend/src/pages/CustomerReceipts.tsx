import { useState, type FormEvent } from "react";
import {
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
  type CustomerReceipt,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { today, useLookups } from "./commercial";

export default function CustomerReceiptsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("retail:create");
  const companyId = companyIdOf(user);
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [customer, setCustomer] = useState("");
  const [branch, setBranch] = useState("");
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [receiptDate, setReceiptDate] = useState(today());
  const [amount, setAmount] = useState("");
  const [notes, setNotes] = useState("");

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (dateFrom) q.set("date_from", dateFrom);
    if (dateTo) q.set("date_to", dateTo);
    return `/retail/customer-receipts/?${q.toString()}`;
  };
  const receipts = useLoad<CustomerReceipt[]>(
    () => apiGet<CustomerReceipt[]>(listUrl()),
    [companyId, debouncedSearch, dateFrom, dateTo],
  );

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!customer) return setFormError("اختر العميل.");
    if (!branch) return setFormError("اختر الفرع.");
    if (!treasuryAccount) return setFormError("اختر حساب الخزينة / البنك.");
    if (!(Number(amount) > 0)) return setFormError("أدخل مبلغًا صحيحًا أكبر من صفر.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<CustomerReceipt>("/retail/customer-receipts/", {
        company: companyId,
        branch: Number(branch),
        customer: Number(customer),
        treasury_account: Number(treasuryAccount),
        receipt_date: receiptDate,
        amount: Number(amount),
        notes: notes || undefined,
      });
      setAmount("");
      setNotes("");
      receipts.setData(await apiGet<CustomerReceipt[]>(listUrl()));
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الإيصال");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader title="إيصالات العملاء" subtitle="تحصيلات من العملاء تخصم من مستحقاتهم" />
      {canCreate && (
        <Card title="إيصال جديد">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>العميل *</span>
                <select value={customer} onChange={(e) => setCustomer(e.target.value)} required>
                  <option value="">— اختر العميل —</option>
                  {(lookups.customers.data ?? []).map((c) => (
                    <option key={c.id} value={String(c.id)}>{c.name}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>الفرع *</span>
                <select value={branch} onChange={(e) => setBranch(e.target.value)} required>
                  <option value="">— اختر الفرع —</option>
                  {(lookups.branches.data ?? []).map((b) => (
                    <option key={b.id} value={String(b.id)}>{b.name}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>حساب الخزينة / البنك *</span>
                <select value={treasuryAccount} onChange={(e) => setTreasuryAccount(e.target.value)} required>
                  <option value="">— اختر الحساب —</option>
                  {(lookups.treasury.data ?? []).map((t) => (
                    <option key={t.id} value={String(t.id)}>
                      {t.name} ({t.kind})
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <input type="date" value={receiptDate} onChange={(e) => setReceiptDate(e.target.value)} required />
              </label>
              <label className="field">
                <span>المبلغ *</span>
                <input type="number" step="0.01" min="0" value={amount} onChange={(e) => setAmount(e.target.value)} required />
              </label>
              <label className="field">
                <span>ملاحظات</span>
                <input value={notes} onChange={(e) => setNotes(e.target.value)} />
              </label>
            </div>
            <p className="muted small">يُرفض الإيصال إذا تجاوز المبلغ المستحق على العميل.</p>
            <ErrorBox message={formError} />
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ الإيصال"}
              </button>
            </div>
          </form>
        </Card>
      )}

      <Card title="قائمة الإيصالات">
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الإيصال أو اسم العميل…"
          showDates
          dateFrom={dateFrom}
          dateTo={dateTo}
          onDateFromChange={setDateFrom}
          onDateToChange={setDateTo}
          count={(receipts.data ?? []).length}
          onClear={() => {
            setSearch("");
            setDateFrom("");
            setDateTo("");
          }}
        />
        {receipts.loading ? (
          <Loading />
        ) : receipts.error ? (
          <ErrorBox message={receipts.error} />
        ) : (receipts.data ?? []).length === 0 ? (
          <p className="muted">لا توجد إيصالات بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th><th>التاريخ</th><th>العميل</th><th>حساب الخزينة</th><th>المبلغ</th><th>ملاحظات</th>
                </tr>
              </thead>
              <tbody>
                {(receipts.data ?? []).map((r) => (
                  <tr key={r.id}>
                    <td>{r.number ?? r.id}</td>
                    <td>{r.receipt_date}</td>
                    <td>{r.customer_name ?? "—"}</td>
                    <td>{r.treasury_account_name ?? "—"}</td>
                    <td>{fmtMoney(r.amount)}</td>
                    <td>{r.notes ?? "—"}</td>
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
