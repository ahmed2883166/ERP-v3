// دمج شريك مكرر (هـ١٤): اختيار الأساسي والمكرر، عرض ما سينتقل، ثم تأكيد.
//
// الباك إند هو من يقرر: `merge-preview` يعرض المستندات والأرصدة وجهات
// الاتصال والتعارضات بلا كتابة، و`merge` ينفّذ ويرفض التعارض إلا بتأكيد
// صريح. الشاشة لا تخمّن شيئًا من عندها.
import { useState } from "react";
import { apiGet, apiPost } from "../api";
import { Button } from "../components/Button";
import type { Partner } from "../api";

type Preview = {
  primary_id: number;
  primary_name: string;
  duplicate_id: number;
  duplicate_name: string;
  moved: Record<string, number>;
  contacts: number;
  balances: { primary: string; duplicate: string; total: string } | null;
  conflicts: string[];
  needs_confirmation: boolean;
};

const MOVED_LABELS: Record<string, string> = {
  "retail.SalesInvoice": "فواتير بيع",
  "retail.CustomerReceipt": "إيصالات تحصيل",
  "retail.CustomerAdvance": "دفعات مقدمة",
  "purchasing.PurchaseInvoice": "فواتير شراء",
  "purchasing.SupplierPayment": "مدفوعات موردين",
  "accounting.JournalEntry": "قيود يومية",
  "partners.PartnerContact": "جهات اتصال",
};

const movedLabel = (key: string) => MOVED_LABELS[key] ?? key.split(".").pop() ?? key;

/** جهات الاتصال تُعرض في صفها المستقل بعددها من `contacts`، فإخراجها من
 *  صفوف `moved` يمنع صفين لنفس الرقم بمسميين («جهات اتصال» و«جهات الاتصال»). */
const CONTACTS_MODEL = "partners.PartnerContact";

export function PartnerMerge({
  partner,
  isCustomer,
  companyId,
  candidates,
  onMerged,
}: {
  partner: Partner;
  isCustomer: boolean;
  companyId: number;
  candidates: Partner[];
  onMerged: () => Promise<void>;
}) {
  const base = isCustomer ? "customers" : "suppliers";
  const [duplicateId, setDuplicateId] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [confirmConflict, setConfirmConflict] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const options = candidates.filter((candidate) => candidate.id !== partner.id);
  const movedEntries = (preview?.moved ? Object.entries(preview.moved) : []).filter(([key]) => key !== CONTACTS_MODEL);

  const loadPreview = async () => {
    setError(null);
    setDone(null);
    setPreview(null);
    setConfirmConflict(false);
    if (!duplicateId) return;
    setBusy(true);
    try {
      const data = await apiGet<Preview>(
        `/partners/${base}/${partner.id}/merge-preview/?company=${companyId}&duplicate=${duplicateId}`,
      );
      setPreview(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّرت المعاينة");
    } finally {
      setBusy(false);
    }
  };

  const run = async () => {
    if (!preview) return;
    setError(null);
    setBusy(true);
    try {
      await apiPost(`/partners/${base}/${partner.id}/merge/`, {
        company: companyId,
        duplicate: preview.duplicate_id,
        confirm_conflict: confirmConflict,
      });
      setDone(`تم دمج «${preview.duplicate_name}» في «${preview.primary_name}».`);
      setPreview(null);
      setDuplicateId("");
      await onMerged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر الدمج");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <p className="muted" style={{ marginTop: 0 }}>
        الدمج ينقل مستندات المكرر وأرصدته إلى «{partner.name}» ثم يقفل المكرر ويعلّمه مدموجًا — ولا يحذفه.
      </p>
      {error && <div className="alert alert-danger">{error}</div>}
      {done && <div className="alert alert-success">{done}</div>}

      <div style={{ display: "flex", gap: "0.5rem", alignItems: "end", flexWrap: "wrap" }}>
        <label className="field" style={{ minWidth: "16rem" }}>
          <span>الطرف المكرر</span>
          <select value={duplicateId} onChange={(e) => setDuplicateId(e.target.value)}>
            <option value="">— اختر —</option>
            {options.map((candidate) => (
              <option key={candidate.id} value={candidate.id}>
                {candidate.name}
                {candidate.phone ? ` — ${candidate.phone}` : ""}
              </option>
            ))}
          </select>
        </label>
        <Button type="button" size="sm" variant="outline-secondary" disabled={busy || !duplicateId} onClick={() => void loadPreview()}>
          معاينة ما سينتقل
        </Button>
      </div>

      {preview && (
        <div style={{ marginTop: "0.75rem" }}>
          <div className="table-wrap">
            <table className="table table--compact">
              <tbody>
                {movedEntries.length === 0 ? (
                  <tr>
                    <td>لا مستندات مرتبطة بالمكرر — سينتقل الرصيد وجهات الاتصال فقط.</td>
                  </tr>
                ) : (
                  movedEntries.map(([key, count]) => (
                    <tr key={key}>
                      <td>{movedLabel(key)}</td>
                      <td className="num">{count}</td>
                    </tr>
                  ))
                )}
                <tr>
                  <td>جهات الاتصال</td>
                  <td className="num">{preview.contacts}</td>
                </tr>
                {preview.balances && (
                  <tr>
                    <td>الرصيد الافتتاحي (الأساسي + المكرر)</td>
                    <td className="num">
                      {preview.balances.primary} + {preview.balances.duplicate} = <strong>{preview.balances.total}</strong>
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>

          {preview.conflicts.length > 0 && (
            <div className="alert alert-warning" style={{ marginTop: "0.6rem" }}>
              <strong>الطرفان مختلفان في بيانات أساسية:</strong>
              <ul style={{ margin: "0.3rem 0 0" }}>
                {preview.conflicts.map((conflict) => (
                  <li key={conflict}>{conflict}</li>
                ))}
              </ul>
              <label style={{ display: "flex", gap: "0.4rem", alignItems: "center", marginTop: "0.4rem" }}>
                <input type="checkbox" checked={confirmConflict} onChange={(e) => setConfirmConflict(e.target.checked)} />
                <span>متأكد إنهما نفس الطرف — نفّذ الدمج رغم التعارض</span>
              </label>
            </div>
          )}

          <div style={{ marginTop: "0.6rem" }}>
            <Button
              type="button"
              size="sm"
              disabled={busy || (preview.needs_confirmation && !confirmConflict)}
              onClick={() => void run()}
            >
              نفّذ الدمج
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
