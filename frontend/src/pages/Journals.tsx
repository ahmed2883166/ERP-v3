import { useState, type FormEvent } from "react";
import { apiGet, apiPost, apiPostNoBody, companyIdOf, costCentersApi, fmtMoney, type Account, type CostCenter, type Journal } from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";

interface DraftLine {
  account: string;
  debit: number;
  credit: number;
  // مركز التكلفة اختياري — يُعرض لسطور حسابات المصروفات فقط.
  cost_center?: string;
}

function today(): string {
  return new Date().toISOString().slice(0, 10);
}

export default function JournalsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  // Backend: creating a journal requires accounting:post.
  const canPost = hasPerm("accounting:post");
  const canReverse = hasPerm("accounting:reverse");
  const companyId = companyIdOf(user);
  const [formError, setFormError] = useState<string | null>(null);
  const [rowError, setRowError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);

  const [entryDate, setEntryDate] = useState(today());
  const [description, setDescription] = useState("");
  const [lines, setLines] = useState<DraftLine[]>([
    { account: "", debit: 0, credit: 0 },
    { account: "", debit: 0, credit: 0 },
  ]);

  const journals = useLoad<Journal[]>(
    () => apiGet<Journal[]>(`/accounting/journals/?company=${companyId}`),
    [companyId],
  );
  const accounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    [companyId],
  );
  const centers = useLoad<CostCenter[]>(
    () => costCentersApi.list(companyId ?? 0),
    [companyId],
  );

  const totalDebit = lines.reduce((s, l) => s + (Number(l.debit) || 0), 0);
  const totalCredit = lines.reduce((s, l) => s + (Number(l.credit) || 0), 0);
  const balanced = Math.abs(totalDebit - totalCredit) < 0.005;

  const setLine = (i: number, patch: Partial<DraftLine>) =>
    setLines((prev) => prev.map((l, idx) => (idx === i ? { ...l, ...patch } : l)));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    const validLines = lines.filter((l) => l.account);
    if (validLines.length < 2) {
      setFormError("القيد يحتاج سطرين على الأقل بحسابات محددة.");
      return;
    }
    if (!balanced) {
      setFormError("القيد غير متوازن — مجموع المدين يجب أن يساوي مجموع الدائن.");
      return;
    }
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<Journal>("/accounting/journals/", {
        company: companyId,
        entry_date: entryDate,
        description,
        lines: validLines.map((l) => ({
          account: Number(l.account),
          debit: Number(l.debit) || 0,
          credit: Number(l.credit) || 0,
          ...(l.cost_center ? { cost_center: Number(l.cost_center) } : {}),
        })),
      });
      setDescription("");
      setLines([
        { account: "", debit: 0, credit: 0 },
        { account: "", debit: 0, credit: 0 },
      ]);
      const fresh = await apiGet<Journal[]>(`/accounting/journals/?company=${companyId}`);
      journals.setData(fresh);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ القيد");
    } finally {
      setSaving(false);
    }
  };

  const reverse = async (j: Journal) => {
    setBusyId(j.id);
    setRowError(null);
    try {
      await apiPostNoBody(`/accounting/journals/${j.id}/reverse/`);
      const fresh = await apiGet<Journal[]>(`/accounting/journals/?company=${companyId}`);
      journals.setData(fresh);
    } catch (err) {
      setRowError(err instanceof Error ? err.message : "تعذّر عكس القيد");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div>
      <PageHeader title="القيود المحاسبية" subtitle="قيود اليومية اليدوية وعكس القيود" />
      {canPost && (
        <Card title="قيد جديد">
        <form className="form-col" onSubmit={submit}>
          <div className="form-grid">
            <label className="field">
              <span>التاريخ *</span>
              <input type="date" value={entryDate} onChange={(e) => setEntryDate(e.target.value)} required />
            </label>
            <label className="field">
              <span>البيان</span>
              <input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="وصف القيد" />
            </label>
          </div>
          <h3 className="sub-title">بنود القيد</h3>
          {lines.map((l, i) => (
            <div key={i} className="line-row">
              <select value={l.account} onChange={(e) => setLine(i, { account: e.target.value, cost_center: undefined })}>
                <option value="">— اختر الحساب —</option>
                {(accounts.data ?? []).map((a) => (
                  <option key={a.id} value={String(a.id)}>
                    {a.code} — {a.name_ar}
                  </option>
                ))}
              </select>
              {(accounts.data ?? []).find((a) => String(a.id) === l.account)?.kind === "expense" && (
                <select
                  value={l.cost_center ?? ""}
                  onChange={(e) => setLine(i, { cost_center: e.target.value || undefined })}
                  title="مركز التكلفة (اختياري)"
                >
                  <option value="">— مركز التكلفة —</option>
                  {(centers.data ?? []).map((c) => (
                    <option key={c.id} value={String(c.id)}>
                      {c.code} — {c.name}
                    </option>
                  ))}
                </select>
              )}
              <input
                type="number"
                min="0"
                step="0.01"
                placeholder="مدين"
                value={l.debit}
                onChange={(e) => setLine(i, { debit: Number(e.target.value) })}
              />
              <input
                type="number"
                min="0"
                step="0.01"
                placeholder="دائن"
                value={l.credit}
                onChange={(e) => setLine(i, { credit: Number(e.target.value) })}
              />
              <button
                type="button"
                className="btn btn-sm btn-outline-secondary"
                onClick={() => setLines((prev) => prev.filter((_, idx) => idx !== i))}
                disabled={lines.length <= 2}
              >
                حذف
              </button>
            </div>
          ))}
          <button
            type="button"
            className="btn btn-outline-secondary"
            onClick={() => setLines((prev) => [...prev, { account: "", debit: 0, credit: 0 }])}
          >
            + إضافة سطر
          </button>
          <div className={`balance-bar ${balanced ? "balanced" : "unbalanced"}`}>
            مجموع المدين: {fmtMoney(totalDebit)} — مجموع الدائن: {fmtMoney(totalCredit)} —{" "}
            {balanced ? "القيد متوازن ✓" : "القيد غير متوازن"}
          </div>
          <ErrorBox message={formError} />
          <div className="form-actions">
            <button className="btn btn-primary" type="submit" disabled={saving || !balanced}>
              {saving ? "جارٍ الحفظ…" : "حفظ القيد"}
            </button>
          </div>
        </form>
        </Card>
      )}

      <Card title="قيود اليومية">
        <ErrorBox message={rowError} />
        {journals.loading ? (
          <Loading />
        ) : journals.error ? (
          <ErrorBox message={journals.error} />
        ) : (journals.data ?? []).length === 0 ? (
          <p className="muted">لا توجد قيود بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th>
                  <th>التاريخ</th>
                  <th>البيان</th>
                  <th>الحالة</th>
                  <th>البنود</th>
                  {canReverse && <th>إجراءات</th>}
                </tr>
              </thead>
              <tbody>
                {(journals.data ?? []).map((j) => (
                  <tr key={j.id}>
                    <td>{j.number ?? j.id}</td>
                    <td>{j.entry_date}</td>
                    <td>{j.description ?? "—"}</td>
                    <td>{j.status ?? "—"}</td>
                    <td>
                      {(j.lines ?? []).map((l, i) => (
                        <div key={i} className="small">
                          {l.account_name ?? l.account} — مدين {fmtMoney(l.debit)} / دائن{" "}
                          {fmtMoney(l.credit)}
                          {l.cost_center_code ? ` — مركز: ${l.cost_center_code}` : ""}
                        </div>
                      ))}
                    </td>
                    {canReverse && (
                      <td>
                        <button
                          className="btn btn-sm btn-outline-danger"
                          disabled={busyId === j.id}
                          onClick={() => void reverse(j)}
                        >
                          عكس
                        </button>
                      </td>
                    )}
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
