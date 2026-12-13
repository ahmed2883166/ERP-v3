import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { apiGet, apiPost, apiPostNoBody, companyIdOf, fmtMoney, type SupplierAdvance } from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad, type BadgeTone } from "../components/ui";
import { today, useLookups } from "./commercial";
import { fmtDateDMY } from "../dates";
import { DateInput } from "../components/DateInput";
import { EmptyState } from "../components/EmptyState";
import { Button } from "../components/Button";
import { missingReason } from "../forms/validation";

const STATUS_BADGE: Record<SupplierAdvance["status"], { label: string; tone: BadgeTone }> = {
  OPEN: { label: "مفتوحة", tone: "blue" },
  PARTIALLY_CONSUMED: { label: "مستهلكة جزئيًا", tone: "amber" },
  CONSUMED: { label: "مستهلكة بالكامل", tone: "green" },
  REVERSED: { label: "معكوسة", tone: "red" },
};

export default function SupplierAdvancesPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canPost = hasPerm("purchasing:post");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/purchasing/supplier-advances/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);
  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [supplier, setSupplier] = useState("");
  const [branch, setBranch] = useState("");
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [advanceDate, setAdvanceDate] = useState(today());
  const [amount, setAmount] = useState("");
  const [notes, setNotes] = useState("");

  const advances = useLoad<SupplierAdvance[]>(
    () => apiGet<SupplierAdvance[]>(`/purchasing/supplier-advances/?company=${companyId ?? ""}`),
    [companyId],
  );
  const refresh = async () => {
    advances.setData(await apiGet<SupplierAdvance[]>(`/purchasing/supplier-advances/?company=${companyId ?? ""}`));
  };

  // الزرار مقفول لحد ما البيانات المطلوبة توصل.
  const createBlocker = missingReason([
    { label: "المورّد", ok: Boolean(supplier) },
    { label: "الفرع", ok: Boolean(branch) },
    { label: "حساب الخزينة", ok: Boolean(treasuryAccount) },
    { label: "مبلغ أكبر من صفر", ok: Number(amount) > 0 },
  ]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!supplier) return setFormError("اختر المورّد.");
    if (!branch) return setFormError("اختر الفرع.");
    if (!treasuryAccount) return setFormError("اختر حساب الخزينة / البنك.");
    if (!(Number(amount) > 0)) return setFormError("أدخل مبلغًا صحيحًا أكبر من صفر.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<SupplierAdvance>("/purchasing/supplier-advances/", {
        company: companyId,
        branch: Number(branch),
        supplier: Number(supplier),
        treasury_account: Number(treasuryAccount),
        advance_date: advanceDate,
        amount: Number(amount),
        notes: notes || undefined,
      });
      setAmount("");
      setNotes("");
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/purchasing/supplier-advances");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الدفعة المقدمة");
    } finally {
      setSaving(false);
    }
  };

  const reverseAdvance = async (adv: SupplierAdvance) => {
    if (!window.confirm(`عكس الدفعة المقدمة ${adv.number ?? adv.id}؟ سيُردّ المبلغ إلى الخزينة.`)) return;
    setActionError(null);
    setBusyId(adv.id);
    try {
      await apiPostNoBody<SupplierAdvance>(`/purchasing/supplier-advances/${adv.id}/reverse/`);
      await refresh();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر عكس الدفعة المقدمة");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "دفعة مقدمة جديدة" : "الدفعات المقدمة للموردين"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "مبالغ مدفوعة قبل الفاتورة — أصل (1190) يُستهلك تلقائيًا عند ترحيل فاتورة الشراء"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/purchasing/supplier-advances">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && canPost && (
        <Card title="بيانات الدفعة">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>المورّد *</span>
                <select value={supplier} onChange={(e) => setSupplier(e.target.value)} required>
                  <option value="">— اختر المورّد —</option>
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
                    <option key={t.id} value={String(t.id)}>{t.name} ({t.kind})</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={advanceDate} onChange={(v) => setAdvanceDate(v)} required />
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
            <p className="muted small">تُسجَّل مدينًا على دفعات مقدمة للموردين (1190)، ولا تخفض ذمم المورّد حتى تأتي الفاتورة.</p>
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button
                variant="primary"
                type="submit"
                disabled={saving || Boolean(createBlocker)}
                title={createBlocker ?? undefined}
              >
                {saving ? "جارٍ الحفظ…" : "حفظ الدفعة المقدمة"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/purchasing/supplier-advances">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}
      {!isNew && (
        <>
      <Card title="قائمة الدفعات المقدمة">
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-primary" to="/purchasing/supplier-advances/new">+ دفعة مقدمة جديدة</Link>
        </div>
        <ErrorBox message={actionError} />
        {advances.loading ? (
          <Loading />
        ) : advances.error ? (
          <ErrorBox message={advances.error} />
        ) : (advances.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد دفعات مقدمة بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th><th>التاريخ</th><th>المورّد</th><th>حساب الخزينة</th>
                  <th>المبلغ</th><th>المستهلك</th><th>المتبقي</th><th>الحالة</th><th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(advances.data ?? []).map((adv) => {
                  const badge = STATUS_BADGE[adv.status] ?? { label: adv.status, tone: "grey" as BadgeTone };
                  return (
                    <tr key={adv.id}>
                      <td>{adv.number ?? adv.id}</td>
                      <td className="nowrap">{fmtDateDMY(adv.advance_date)}</td>
                      <td>{adv.supplier_name ?? "—"}</td>
                      <td>{adv.treasury_account_name ?? "—"}</td>
                      <td>{fmtMoney(adv.amount)}</td>
                      <td>{fmtMoney(adv.consumed_amount)}</td>
                      <td>{fmtMoney(adv.remaining_amount)}</td>
                      <td><StatusBadge tone={badge.tone}>{badge.label}</StatusBadge></td>
                      <td>
                        {canPost && adv.status !== "REVERSED" && Number(adv.consumed_amount) === 0 && (
                          <Button variant="primary" size="sm" type="button" disabled={busyId === adv.id} onClick={() => reverseAdvance(adv)}>
                            عكس الدفعة
                          </Button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
        </>
      )}
    </div>
  );
}
