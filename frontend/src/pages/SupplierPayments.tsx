import { useEffect, useState, type FormEvent } from "react";
import {
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
  type SupplierPayment,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { today, useLookups } from "./commercial";

export default function SupplierPaymentsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  // Creating a supplier payment requires purchasing:post on the backend.
  const canCreate = hasPerm("purchasing:post");
  const companyId = companyIdOf(user);
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [supplier, setSupplier] = useState("");
  const [branch, setBranch] = useState("");
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [paymentDate, setPaymentDate] = useState(today());
  const [amount, setAmount] = useState("");
  const [notes, setNotes] = useState("");
  const [outstanding, setOutstanding] = useState<number | null>(null);
  const [outstandingError, setOutstandingError] = useState<string | null>(null);

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (dateFrom) q.set("date_from", dateFrom);
    if (dateTo) q.set("date_to", dateTo);
    return `/purchasing/payments/?${q.toString()}`;
  };
  const payments = useLoad<SupplierPayment[]>(
    () => apiGet<SupplierPayment[]>(listUrl()),
    [companyId, debouncedSearch, dateFrom, dateTo],
  );

  useEffect(() => {
    if (!supplier || !companyId) {
      setOutstanding(null);
      setOutstandingError(null);
      return;
    }
    let alive = true;
    apiGet<{ supplier: number; outstanding: string }>(
      `/purchasing/payments/outstanding/?company=${companyId}&supplier=${supplier}`,
    )
      .then((d) => {
        if (alive) {
          setOutstanding(Number(d.outstanding));
          setOutstandingError(null);
        }
      })
      .catch((err: unknown) => {
        if (alive) {
          setOutstanding(null);
          setOutstandingError(err instanceof Error ? err.message : "تعذّر جلب المستحق");
        }
      });
    return () => {
      alive = false;
    };
  }, [supplier, companyId]);

  const amountNum = Number(amount);
  const exceeds = outstanding != null && amountNum > outstanding;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!supplier) return setFormError("اختر المورد.");
    if (!branch) return setFormError("اختر الفرع.");
    if (!treasuryAccount) return setFormError("اختر حساب الخزينة / البنك.");
    if (!(amountNum > 0)) return setFormError("أدخل مبلغًا صحيحًا أكبر من صفر.");
    if (exceeds) return setFormError(`المبلغ أكبر من المستحق على المورد (${fmtMoney(outstanding ?? 0)}).`);
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<SupplierPayment>("/purchasing/payments/", {
        company: companyId,
        branch: Number(branch),
        supplier: Number(supplier),
        treasury_account: Number(treasuryAccount),
        payment_date: paymentDate,
        amount: amountNum,
        notes: notes || undefined,
      });
      setAmount("");
      setNotes("");
      setOutstanding(null);
      payments.setData(await apiGet<SupplierPayment[]>(listUrl()));
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الدفعة");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader title="مدفوعات الموردين" subtitle="سداد المستحق للموردين من الخزينة أو البنك" />
      {canCreate && (
        <Card title="دفعة جديدة">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>المورد *</span>
                <select value={supplier} onChange={(e) => setSupplier(e.target.value)} required>
                  <option value="">— اختر المورد —</option>
                  {(lookups.suppliers.data ?? []).map((s) => (
                    <option key={s.id} value={String(s.id)}>{s.name}</option>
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
                      {t.name} ({t.kind}) — {fmtMoney(t.current_balance)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <input type="date" value={paymentDate} onChange={(e) => setPaymentDate(e.target.value)} required />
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
            {supplier && (
              <div className="total-bar">
                {outstandingError ? (
                  <span className="error-box">{outstandingError}</span>
                ) : outstanding == null ? (
                  "جارٍ جلب المستحق…"
                ) : (
                  <>المستحق على المورد: <strong>{fmtMoney(outstanding)}</strong></>
                )}
                {exceeds && (
                  <span className="error-box">المبلغ أكبر من المستحق — قلّل المبلغ.</span>
                )}
              </div>
            )}
            <ErrorBox message={formError} />
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={saving || exceeds}>
                {saving ? "جارٍ الحفظ…" : "حفظ الدفعة"}
              </button>
            </div>
          </form>
        </Card>
      )}

      <Card title="قائمة المدفوعات">
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الدفعة أو اسم المورد…"
          showDates
          dateFrom={dateFrom}
          dateTo={dateTo}
          onDateFromChange={setDateFrom}
          onDateToChange={setDateTo}
          count={(payments.data ?? []).length}
          onClear={() => {
            setSearch("");
            setDateFrom("");
            setDateTo("");
          }}
        />
        {payments.loading ? (
          <Loading />
        ) : payments.error ? (
          <ErrorBox message={payments.error} />
        ) : (payments.data ?? []).length === 0 ? (
          <p className="muted">لا توجد مدفوعات بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th><th>التاريخ</th><th>المورد</th><th>حساب الخزينة</th><th>المبلغ</th><th>ملاحظات</th>
                </tr>
              </thead>
              <tbody>
                {(payments.data ?? []).map((p) => (
                  <tr key={p.id}>
                    <td>{p.number ?? p.id}</td>
                    <td>{p.payment_date}</td>
                    <td>{p.supplier_name ?? "—"}</td>
                    <td>{p.treasury_name ?? "—"}</td>
                    <td>{fmtMoney(p.amount)}</td>
                    <td>{p.notes ?? "—"}</td>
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
