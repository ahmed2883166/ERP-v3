import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  apiPost,
  companyIdOf,
  type StockAdjustment,
  type StockRow,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../components/ui";
import { fmtDateDMY } from "../dates";
import {
  statusAr,
  today,
  useDocAction,
  useLookups,
} from "./commercial";
import { DateInput } from "../components/DateInput";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { DocStatusBadge } from "./procurement/status";

interface AdjLineDraft {
  product: string;
  /** نص الحقل كما كتبه المستخدم: "" يعني «لم يُعدّ بعد» وليس صفرًا. */
  counted_quantity: string;
  unit_cost?: string;
}

const REASONS: Record<string, string> = {
  CORRECTION: "تصحيح خطأ تسجيل",
  DAMAGE: "تلف",
  LOSS: "فاقد/سرقة",
  COUNT: "عجز/فائض جرد",
  OTHER: "أخرى",
};

export default function AdjustmentsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("retail:create");
  const canPost = hasPerm("retail:post");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/retail/adjustments/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [branch, setBranch] = useDefaultBranch();
  const [warehouse, setWarehouse] = useState("");
  const [adjustmentDate, setAdjustmentDate] = useState(today());
  // نوع التسوية: «جرد» يعني مطابقة بالفعلي، و«تسوية يدوية» تصحيح بلا جرد.
  // بدون الحقل كانت كل تسوية تُسجَّل «جرد» مهما كان سببها.
  const [kind, setKind] = useState("COUNT");
  // سبب مصنّف للفرق: يفصل التلف/الفاقد عن عجز الجرد في التقارير.
  const [reasonKind, setReasonKind] = useState("");
  const [reasonMissing, setReasonMissing] = useState(false);
  const [notes, setNotes] = useState("");
  const [lines, setLines] = useState<AdjLineDraft[]>([{ product: "", counted_quantity: "" }]);

  const adjustments = useLoad<StockAdjustment[]>(
    () => apiGet<StockAdjustment[]>(`/retail/adjustments/?company=${companyId}`),
    [companyId],
  );
  // System quantities for the chosen branch, to show next to counted qty.
  const stock = useLoad<StockRow[]>(
    () =>
      branch
        ? apiGet<StockRow[]>(`/retail/stock/?company=${companyId}&branch=${branch}`)
        : Promise.resolve([] as StockRow[]),
    [companyId, branch],
  );
  const warehouses = useLoad<{ id: number; name: string; branch: number; is_active: boolean }[]>(
    () => isNew && companyId && branch
      ? apiGet(`/warehouses/warehouses/?company=${companyId}&branch=${branch}&is_transit=0`)
      : Promise.resolve([]),
    [isNew, companyId, branch],
  );
  const scopedWarehouses = (warehouses.data ?? []).filter((row) => row.is_active && String(row.branch) === branch);
  const changeScope = (nextBranch: string, nextWarehouse: string) => {
    if (lines.some((line) => line.counted_quantity.trim()) && !window.confirm("تغيير المخزن أو الفرع يمسح الكميات المعدودة. هل تريد متابعة تغيير النطاق؟")) return;
    setLines((previous) => previous.map((line) => ({ ...line, counted_quantity: "" })));
    setBranch(nextBranch);
    setWarehouse(nextWarehouse);
  };
  const reload = async () => {
    adjustments.setData(await apiGet<StockAdjustment[]>(`/retail/adjustments/?company=${companyId}`));
  };
  const actions = useDocAction("/retail/adjustments", reload);

  // رصيد النظام = مجموع كميات المنتج في كل المخازن/الفروع، لا أول صف مخزن
  // (أول صف كان يعرض رصيد مخزن واحد بينما التسوية تُقارن بإجمالي الرصيد).
  const systemQty = (productId: string): number | null => {
    if (!productId || stock.loading || stock.error) return null;
    const rows = (stock.data ?? []).filter((r) => String(r.product) === productId && String(r.branch) === branch && (!warehouse || String(r.warehouse) === warehouse));
    if (rows.length === 0) return 0;
    return rows.reduce((sum, r) => sum + Number(r.quantity ?? 0), 0);
  };

  const setLine = (i: number, patch: Partial<AdjLineDraft>) =>
    setLines((prev) => prev.map((l, idx) => (idx === i ? { ...l, ...patch } : l)));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!branch) return setFormError("اختر الفرع.");
    if (!reasonKind) return setReasonMissing(true);
    if (warehouse && !scopedWarehouses.some((row) => String(row.id) === warehouse)) return setFormError("اختر مخزنًا صالحًا في الفرع أو اترك النطاق على الفرع كله.");
    // سطر بمنتج بلا كمية معدودة لا يُرسل صفرًا: الصفر شطب كامل للرصيد.
    for (let i = 0; i < lines.length; i += 1) {
      const l = lines[i];
      if (!l.product) continue;
      const raw = l.counted_quantity.trim();
      if (raw === "") return setFormError(`السطر ${i + 1}: أدخل الكمية المعدودة.`);
      const qty = Number(raw);
      if (!Number.isFinite(qty) || qty < 0) return setFormError(`السطر ${i + 1}: الكمية المعدودة غير صحيحة.`);
      const cost = l.unit_cost?.trim();
      if (cost && (!/^\d{1,10}(?:\.\d{1,4})?$/.test(cost) || Number(cost) <= 0))
        return setFormError(`السطر ${i + 1}: التكلفة البديلة يجب أن تكون أكبر من صفر وبحد أقصى أربع منازل عشرية.`);
    }
    const valid = lines.filter((l) => l.product);
    if (valid.length === 0) return setFormError("أضف سطرًا واحدًا على الأقل بمنتج.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<StockAdjustment>("/retail/adjustments/", {
        company: companyId,
        branch: branch ? Number(branch) : null,
        adjustment_date: adjustmentDate,
        kind,
        warehouse: warehouse ? Number(warehouse) : null,
        reason_kind: reasonKind,
        notes: notes.trim() || null,
        lines: valid.map((l) => ({
          product: Number(l.product),
          counted_quantity: Number(l.counted_quantity),
          ...(l.unit_cost?.trim() ? { unit_cost: l.unit_cost.trim() } : {}),
        })),
      });
      setLines([{ product: "", counted_quantity: "" }]);
      setNotes("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/retail/adjustments");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ التسوية");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "تسوية مخزون جديدة" : "تسويات المخزون"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "جرد فعلي: قارن الكمية المعدودة برصيد النظام وسوِّ الفرق"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/retail/adjustments">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && canCreate && (
        <Card title="بيانات التسوية">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>الفرع *</span>
                <select value={branch} onChange={(e) => changeScope(e.target.value, "")} required>
                  <option value="">— اختر الفرع —</option>
                  {(lookups.branches.data ?? []).map((b) => (
                    <option key={b.id} value={String(b.id)}>{b.name}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>نطاق المخزون</span>
                <select value={warehouse} disabled={!branch || warehouses.loading} onChange={(e) => changeScope(branch, e.target.value)}>
                  <option value="">الفرع كله</option>
                  {scopedWarehouses.map((row) => <option key={row.id} value={String(row.id)}>{row.name}</option>)}
                </select>
                {warehouses.error && <small className="muted">تعذّر تحميل مخازن الفرع.</small>}
              </label>
              <label className="field">
                <span>نوع التسوية *</span>
                <select value={kind} onChange={(e) => setKind(e.target.value)} required>
                  <option value="COUNT">جرد (مطابقة بالفعلي)</option>
                  <option value="ADJUSTMENT">تسوية يدوية</option>
                </select>
              </label>
              <label className="field">
                <span>سبب الفرق *</span>
                <select
                  value={reasonKind}
                  onChange={(e) => {
                    setReasonKind(e.target.value);
                    if (e.target.value) setReasonMissing(false);
                  }}
                  onInvalid={(e) => {
                    e.preventDefault();
                    setReasonMissing(true);
                    e.currentTarget.focus();
                  }}
                  aria-invalid={reasonMissing || undefined}
                  aria-describedby={reasonMissing ? "adjustment-reason-error" : undefined}
                  required
                >
                  <option value="">— اختر سبب الفرق —</option>
                  {Object.entries(REASONS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select>
                {reasonMissing && <small id="adjustment-reason-error" className="text-danger" role="alert">اختر سبب الفرق قبل حفظ التسوية.</small>}
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={adjustmentDate} onChange={(v) => setAdjustmentDate(v)} required />
              </label>
            </div>
            <label className="field">
              <span>ملاحظات</span>
              <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
            </label>
            <h3 className="sub-title">البنود</h3>
            {lines.map((l, i) => {
              const sys = systemQty(l.product);
              const counted = l.counted_quantity.trim() === "" ? null : Number(l.counted_quantity);
              const diff = sys == null || counted == null ? null : counted - sys;
              return (
                <div key={i} className="line-row">
                  <select value={l.product} onChange={(e) => setLine(i, { product: e.target.value, unit_cost: "" })}>
                    <option value="">— اختر المنتج —</option>
                    {(lookups.products.data ?? []).map((p) => (
                      <option key={p.id} value={String(p.id)}>{p.name}</option>
                    ))}
                  </select>
                  <input
                    type="number"
                    min="0"
                    step="0.001"
                    placeholder="الكمية المعدودة"
                    value={l.counted_quantity}
                    onChange={(e) => setLine(i, { counted_quantity: e.target.value })}
                  />
                  <input
                    type="number"
                    min="0.0001"
                    step="0.0001"
                    placeholder="تكلفة الوحدة عند عدم توفرها"
                    aria-label="تكلفة وحدة الزيادة البديلة"
                    value={l.unit_cost ?? ""}
                    onChange={(e) => setLine(i, { unit_cost: e.target.value })}
                  />
                  <span className="line-total">
                    {sys == null ? "رصيد النظام: —" : `رصيد النظام: ${sys}`}
                    {diff != null && diff !== 0 && (
                      <>, الفرق: <strong><bdi dir="ltr">{diff > 0 ? `+${diff}` : diff}</bdi></strong></>
                    )}
                  </span>
                  <Button variant="outline-secondary" size="sm" type="button" onClick={() => setLines((prev) => prev.filter((_, idx) => idx !== i))}
                    disabled={lines.length === 1}
                  >
                    حذف
                  </Button>
                </div>
              );
            })}
            <Button variant="outline-secondary" type="button" onClick={() => setLines((prev) => [...prev, { product: "", counted_quantity: "" }])}
            >
              + إضافة سطر
            </Button>
            <p className="muted small">
              {warehouse ? "الرصيد المعروض والتسوية يخصّان المخزن المحدد فقط." : "الرصيد المعروض يشمل كل مخازن الفرع، والتسوية تُطبَّق على مستوى الفرع."}
            </p>
            <p className="muted small">التكلفة البديلة للزيادة فقط، ويستخدمها النظام إذا لم يجد تكلفة معروفة للمخزون.</p>
            <p className="muted small">عند الترحيل يُرفض إذا تغيّر رصيد المخزون منذ إنشاء التسوية.</p>
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ التسوية"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/retail/adjustments">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="قائمة التسويات">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/retail/adjustments/new">+ جديد</CreateLink>
        </div>
        <ErrorBox message={actions.error} />
        {adjustments.loading ? (
          <Loading />
        ) : adjustments.error ? (
          <ErrorBox message={adjustments.error} />
        ) : (adjustments.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد تسويات بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th><th>التاريخ</th><th>الفرع</th><th>الحالة</th><th>البنود</th>
                  {canPost && <th>إجراءات</th>}
                </tr>
              </thead>
              <tbody>
                {(adjustments.data ?? []).map((a) => (
                  <tr key={a.id}>
                    <td>{a.number ?? a.id}</td>
                    <td className="nowrap">{fmtDateDMY(a.adjustment_date)}</td>
                    <td>{a.branch_name ?? "—"}{a.warehouse_name && <div className="muted small">{a.warehouse_name}</div>}{a.reason_kind && <div className="muted small">{REASONS[a.reason_kind] ?? "غير محدد"}</div>}</td>
                    <td><DocStatusBadge status={a.status} label={statusAr(a.status)} /></td>
                    <td>
                      {(a.lines ?? []).length === 0
                        ? "—"
                        : (a.lines ?? [])
                            .map((l) => `${l.product_name ?? "?"}: نظام ${l.system_quantity ?? "?"} / معدود ${l.counted_quantity} (فرق ${l.difference ?? "?"})`)
                            .join("، ")}
                    </td>
                    {canPost && (
                      <td className="row-actions">
                        {a.status === "DRAFT" && (
                          <Button variant="outline-secondary" size="sm" type="button" disabled={actions.busy(a.id)} onClick={() => void actions.act(a.id, "post", a.number)}>
                            ترحيل
                          </Button>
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
        </>
      )}
    </div>
  );
}
