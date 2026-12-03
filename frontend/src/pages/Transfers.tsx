import { useState, type FormEvent } from "react";
import {
  apiGet,
  apiPost,
  companyIdOf,
  type StockTransfer,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import {
  linesSummary,
  QtyLinesEditor,
  statusAr,
  today,
  useDocAction,
  useLookups,
  type QtyLineDraft,
} from "./commercial";

export default function TransfersPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("retail:create");
  const canPost = hasPerm("retail:post");
  const companyId = companyIdOf(user);
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [fromBranch, setFromBranch] = useState("");
  const [toBranch, setToBranch] = useState("");
  const [transferDate, setTransferDate] = useState(today());
  const [lines, setLines] = useState<QtyLineDraft[]>([{ product: "", quantity: 1 }]);

  const transfers = useLoad<StockTransfer[]>(
    () => apiGet<StockTransfer[]>(`/retail/transfers/?company=${companyId}`),
    [companyId],
  );
  const reload = async () => {
    transfers.setData(await apiGet<StockTransfer[]>(`/retail/transfers/?company=${companyId}`));
  };
  const actions = useDocAction("/retail/transfers", reload);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    const valid = lines.filter((l) => l.product && l.quantity > 0);
    if (!fromBranch || !toBranch) return setFormError("اختر فرع المصدر وفرع الوجهة.");
    if (fromBranch === toBranch) return setFormError("فرع المصدر والوجهة هما نفس الفرع.");
    if (valid.length === 0) return setFormError("أضف سطرًا واحدًا على الأقل بمنتج وكمية صحيحة.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<StockTransfer>("/retail/transfers/", {
        company: companyId,
        from_branch: Number(fromBranch),
        to_branch: Number(toBranch),
        transfer_date: transferDate,
        lines: valid.map((l) => ({ product: Number(l.product), quantity: l.quantity })),
      });
      setLines([{ product: "", quantity: 1 }]);
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ التحويل");
    } finally {
      setSaving(false);
    }
  };

  const branchOptions = (value: string, onChange: (v: string) => void) => (
    <select value={value} onChange={(e) => onChange(e.target.value)} required>
      <option value="">— اختر الفرع —</option>
      {(lookups.branches.data ?? []).map((b) => (
        <option key={b.id} value={String(b.id)}>{b.name}</option>
      ))}
    </select>
  );

  return (
    <div>
      <PageHeader title="تحويلات المخزون" subtitle="نقل بضاعة بين الفروع" />
      {canCreate && (
        <Card title="تحويل جديد">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>من فرع *</span>
                {branchOptions(fromBranch, setFromBranch)}
              </label>
              <label className="field">
                <span>إلى فرع *</span>
                {branchOptions(toBranch, setToBranch)}
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <input type="date" value={transferDate} onChange={(e) => setTransferDate(e.target.value)} required />
              </label>
            </div>
            <h3 className="sub-title">البنود</h3>
            <QtyLinesEditor
              lines={lines}
              onChange={setLines}
              products={lookups.products.data ?? []}
            />
            <ErrorBox message={formError} />
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ التحويل"}
              </button>
            </div>
          </form>
        </Card>
      )}

      <Card title="قائمة التحويلات">
        <ErrorBox message={actions.error} />
        {transfers.loading ? (
          <Loading />
        ) : transfers.error ? (
          <ErrorBox message={transfers.error} />
        ) : (transfers.data ?? []).length === 0 ? (
          <p className="muted">لا توجد تحويلات بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th><th>التاريخ</th><th>من</th><th>إلى</th><th>الحالة</th><th>البنود</th>
                  {canPost && <th>إجراءات</th>}
                </tr>
              </thead>
              <tbody>
                {(transfers.data ?? []).map((t) => (
                  <tr key={t.id}>
                    <td>{t.number ?? t.id}</td>
                    <td>{t.transfer_date}</td>
                    <td>{t.from_branch_name ?? "—"}</td>
                    <td>{t.to_branch_name ?? "—"}</td>
                    <td>{statusAr(t.status)}</td>
                    <td>{linesSummary(t.lines ?? [])}</td>
                    {canPost && (
                      <td className="row-actions">
                        {t.status === "DRAFT" && (
                          <button className="btn btn-sm btn-outline-secondary" disabled={actions.busy(t.id)} onClick={() => void actions.act(t.id, "post")}>
                            ترحيل
                          </button>
                        )}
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
