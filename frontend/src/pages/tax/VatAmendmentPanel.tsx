// إقرار قيمة مضافة معدّل (هـ١٣): يسجّل الرقم الصحيح للفترة ويقيّد الفرق
// وحده عن آخر رقم مُعلن. الإقرار الأصلي لا يُعدَّل — التعديل مستند مستقل
// يظهر تحته بتاريخه وسببه وفرقه، وحساب الفرق مربوط من دليل الشركة.
import { useEffect, useState } from "react";
import { apiGet, apiPost, companyIdOf, fmtMoney, type Account } from "../../api";
import { useAuth } from "../../auth";
import { ErrorBox, useLoad } from "../../components/ui";
import { Button } from "../../components/Button";
import { fmtDateDMY } from "../../dates";

interface Amendment {
  id: number;
  period_key: string;
  reason: string;
  declared_net_payable: string;
  corrected_net_payable: string;
  difference: string;
  difference_account_name: string | null;
  created_at: string;
}

export function VatAmendmentPanel({
  vatReturnId,
  periodKey,
  netPayable,
  canManage,
  onChanged,
}: {
  vatReturnId: number;
  periodKey: string;
  netPayable: string;
  canManage: boolean;
  onChanged?: () => void;
}) {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [corrected, setCorrected] = useState(netPayable);
  const [reason, setReason] = useState("");
  const [accountId, setAccountId] = useState("");
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    setCorrected(netPayable);
  }, [netPayable, vatReturnId]);

  useEffect(() => {
    if (!companyId) return;
    let alive = true;
    apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`)
      .then((chart) => {
        if (alive) setAccounts(chart ?? []);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [companyId]);

  const amendments = useLoad(
    () => apiGet<Amendment[]>(`/tax/vat-returns/${vatReturnId}/amendments/?company=${companyId}`),
    [vatReturnId, refreshKey],
  );

  const submit = async () => {
    if (!canManage || busy) return;
    if (!reason.trim()) {
      setError("سبب التعديل مطلوب — الإقرار المعدّل بلا سبب لا يُقبل.");
      return;
    }
    if (!accountId) {
      setError("اختر حساب فرق الإقرار.");
      return;
    }
    if (!window.confirm(`إصدار إقرار معدّل لفترة ${periodKey} بالرقم الصحيح ${fmtMoney(corrected)}؟ سيُقيَّد الفرق وحده.`))
      return;
    setError(null);
    setNote(null);
    setBusy(true);
    try {
      await apiPost<Amendment>(`/tax/vat-returns/${vatReturnId}/amend/`, {
        corrected_net_payable: corrected,
        reason: reason.trim(),
        difference_account: Number(accountId),
      });
      setReason("");
      setNote("تم إصدار الإقرار المعدّل وتقييد الفرق.");
      setRefreshKey((k) => k + 1);
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر إصدار الإقرار المعدّل");
    } finally {
      setBusy(false);
    }
  };

  const rows = amendments.data ?? [];

  return (
    <div style={{ marginTop: "1rem" }}>
      <h3 className="section-title">إقرار معدّل</h3>
      <p className="muted small">
        يسجّل الرقم الصحيح للفترة ويقيّد الفرق عن آخر رقم مُعلن — الأصلي لا يُعدَّل. تصحيح بنفس الرقم مرفوض لأن الفرق
        صفر.
      </p>
      {error && <ErrorBox message={error} />}
      {note && <div className="note">{note}</div>}
      <div className="d-flex flex-wrap gap-2 align-items-end no-print">
        <label className="field">
          <span>الصافي الصحيح</span>
          <input
            type="number"
            step="0.01"
            value={corrected}
            disabled={!canManage}
            onChange={(e) => setCorrected(e.target.value)}
          />
        </label>
        <label className="field">
          <span>سبب التعديل *</span>
          <input value={reason} disabled={!canManage} onChange={(e) => setReason(e.target.value)} />
        </label>
        <label className="field">
          <span>حساب فرق الإقرار *</span>
          <select value={accountId} disabled={!canManage} onChange={(e) => setAccountId(e.target.value)}>
            <option value="">— اختر الحساب —</option>
            {accounts.map((account) => (
              <option key={account.id} value={String(account.id)}>
                {account.code} — {account.name_ar}
              </option>
            ))}
          </select>
        </label>
        <Button onClick={submit} disabled={!canManage || busy}>
          {busy ? "بيتنفذ…" : "إصدار الإقرار المعدّل"}
        </Button>
      </div>
      {rows.length > 0 && (
        <div className="table-wrap" style={{ marginTop: "0.75rem" }}>
          <table className="table">
            <thead>
              <tr>
                <th>التاريخ</th>
                <th>قبل</th>
                <th>بعد</th>
                <th>الفرق</th>
                <th>حساب الفرق</th>
                <th>السبب</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id}>
                  <td>{fmtDateDMY(row.created_at?.slice(0, 10) ?? "")}</td>
                  <td>{fmtMoney(row.declared_net_payable)}</td>
                  <td>{fmtMoney(row.corrected_net_payable)}</td>
                  <td>{fmtMoney(row.difference)}</td>
                  <td>{row.difference_account_name ?? "—"}</td>
                  <td>{row.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
