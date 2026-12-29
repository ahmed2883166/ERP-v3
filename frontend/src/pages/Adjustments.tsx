import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  apiPost,
  companyIdOf,
  type ProductBatch,
  type StockAdjustment,
  type StockRow,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../components/ui";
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
import { JournalEntryCard, JournalInlineLink } from "../components/JournalEntryCard";
import { DocStatusBadge } from "./procurement/status";
import { SearchSelect } from "../components/SearchSelect";

interface AdjLineDraft {
  product: string;
  /** تشغيلة البند — إلزامية للمنتج المتتبع بالتشغيلة: بند بلا تشغيلة
   * يحرّك رصيد المخزون العام وحده ويترك رصيد التشغيلات، فيختلف
   * الرصيد الفعلي عن رصيد التتبع. */
  batch: string;
  /** نص الحقل كما كتبه المستخدم: "" يعني «لم يُعدّ بعد» وليس صفرًا. */
  counted_quantity: string;
  unit_cost?: string;
}

export default function AdjustmentsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("retail:create");
  const canPost = hasPerm("retail:post");
  // عكس التسوية يحتاج retail:approve على الخادم (retail/views.py permission_map)، لا retail:reverse.
  const canReverse = hasPerm("retail:approve");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/retail/adjustments/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  // فلتر الحالة (طلب أحمد ٢٨/١٢): التسويات كانت بلا أي فلتر حالة.
  const [statusFilter, setStatusFilter] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  // كارت القيد المفتوح من رابط «قيد» تحت الحالة.
  const [journalFor, setJournalFor] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const [branch, setBranch] = useDefaultBranch();
  const [adjustmentDate, setAdjustmentDate] = useState(today());
  // نوع التسوية: «جرد» مطابقة بالفعلي، «تسوية يدوية» تصحيح بلا جرد،
  // و«تلف» شطب بضاعة تالفة — نوعه في الحركة DAMAGE فيُفصل في التقارير.
  // بدون الحقل كانت كل تسوية تُسجَّل «جرد» مهما كان سببها.
  const [kind, setKind] = useState("COUNT");
  // سبب مصنّف للفرق: يفصل التلف/الفاقد عن عجز الجرد في التقارير.
  const [reasonKind, setReasonKind] = useState("CORRECTION");
  const [notes, setNotes] = useState("");
  const [lines, setLines] = useState<AdjLineDraft[]>([{ product: "", batch: "", counted_quantity: "" }]);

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
  const reload = async () => {
    adjustments.setData(await apiGet<StockAdjustment[]>(`/retail/adjustments/?company=${companyId}`));
  };
  // تشغيلات الشركة: بند التسوية المرتبط بتشغيلة يُقارن برصيدها وحدها
  // (لا بإجمالي الفرع) ويُطبَّق الفرق عليها هي.
  const batches = useLoad<ProductBatch[]>(
    () => apiGet<ProductBatch[]>(`/retail/batches/?company=${companyId}`),
    [companyId],
  );
  const productOf = (productId: string) =>
    (lookups.products.data ?? []).find((p) => String(p.id) === productId);
  const isBatchTracked = (productId: string) => productOf(productId)?.tracking_mode === "BATCH";
  const batchOf = (batchId: string) =>
    (batches.data ?? []).find((b) => String(b.id) === batchId);
  const actions = useDocAction("/retail/adjustments", reload);

  // رصيد النظام = مجموع كميات المنتج في كل المخازن/الفروع، لا أول صف مخزن
  // (أول صف كان يعرض رصيد مخزن واحد بينما التسوية تُقارن بإجمالي الرصيد).
  // ببند تشغيلة الرصيد الدفتري هو رصيد التشغيلة نفسها — نفس ما يقارنه
  // الخادم عند الترحيل.
  const systemQty = (productId: string, batchId?: string): number | null => {
    if (!productId) return null;
    if (batchId) {
      const batch = batchOf(batchId);
      return batch ? Number(batch.quantity ?? 0) : 0;
    }
    const rows = (stock.data ?? []).filter((r) => String(r.product) === productId);
    if (rows.length === 0) return 0;
    return rows.reduce((sum, r) => sum + Number(r.quantity ?? 0), 0);
  };

  const setLine = (i: number, patch: Partial<AdjLineDraft>) =>
    setLines((prev) => prev.map((l, idx) => (idx === i ? { ...l, ...patch } : l)));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!branch) return setFormError("اختر الفرع.");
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
    // صنف متتبع بالتشغيلة بلا تشغيلة: الخادم يرفض الترحيل، فنمنعه هنا
    // برسالة واضحة بدل ما المستخدم يعمل التسوية ويُرفض عند الترحيل.
    const missingBatch = valid.find((l) => isBatchTracked(l.product) && !l.batch);
    if (missingBatch)
      return setFormError("الصنف متتبع بالتشغيلة — حدّد التشغيلة في بند التسوية.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<StockAdjustment>("/retail/adjustments/", {
        company: companyId,
        branch: branch ? Number(branch) : null,
        adjustment_date: adjustmentDate,
        kind,
        reason_kind: reasonKind,
        notes: notes.trim() || null,
        lines: valid.map((l) => ({
          product: Number(l.product),
          batch: l.batch ? Number(l.batch) : null,
          counted_quantity: Number(l.counted_quantity),
          ...(l.unit_cost?.trim() ? { unit_cost: l.unit_cost.trim() } : {}),
        })),
      });
      setLines([{ product: "", batch: "", counted_quantity: "" }]);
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

  const statusOptions = Array.from(
    new Set((adjustments.data ?? []).map((row) => String(row.status ?? "").toUpperCase()).filter(Boolean)),
  ).map((value) => ({ value, label: statusAr(value) }));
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
                <select value={branch} onChange={(e) => setBranch(e.target.value)} required>
                  <option value="">— اختر الفرع —</option>
                  {(lookups.branches.data ?? []).map((b) => (
                    <option key={b.id} value={String(b.id)}>{b.name}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>نوع التسوية *</span>
                <select value={kind} onChange={(e) => setKind(e.target.value)} required>
                  <option value="COUNT">جرد (مطابقة بالفعلي)</option>
                  <option value="ADJUSTMENT">تسوية يدوية</option>
                  <option value="DAMAGE">تلف</option>
                </select>
              </label>
              <label className="field">
                <span>سبب الفرق</span>
                <select value={reasonKind} onChange={(e) => setReasonKind(e.target.value)}>
                  <option value="CORRECTION">تصحيح خطأ تسجيل</option>
                  <option value="DAMAGE">تلف</option>
                  <option value="LOSS">فاقد/سرقة</option>
                  <option value="COUNT">عجز/فائض جرد</option>
                  <option value="OTHER">أخرى</option>
                </select>
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={adjustmentDate} onChange={(v) => setAdjustmentDate(v)} required />
              </label>
            </div>
            <label className="field">
              <span>سبب التسوية / ملاحظات</span>
              <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
            </label>
            <h3 className="sub-title">البنود</h3>
            {lines.map((l, i) => {
              const sys = systemQty(l.product, l.batch);
              const counted = l.counted_quantity.trim() === "" ? null : Number(l.counted_quantity);
              const diff = sys == null || counted == null ? null : counted - sys;
              return (
                <div key={i} className="line-row">
                  <SearchSelect
                    bare
                    ariaLabel="المنتج"
                    value={l.product}
                    onChange={(v) => setLine(i, { product: v, batch: "", unit_cost: "" })}
                    emptyLabel="— اختر المنتج —"
                    placeholder="اسم الصنف أو كوده"
                    options={(lookups.products.data ?? []).map((p) => ({
                      value: String(p.id),
                      label: p.name,
                      code: p.sku,
                    }))}
                  />
                  {isBatchTracked(l.product) ? (
                    <select
                      value={l.batch}
                      required
                      onChange={(e) => setLine(i, { batch: e.target.value })}
                    >
                      <option value="">— اختر التشغيلة * —</option>
                      {(batches.data ?? [])
                        .filter((b) => String(b.product) === l.product)
                        .map((b) => (
                          <option key={b.id} value={String(b.id)}>
                            {b.batch_number} (تنتهي {fmtDateDMY(b.expiry_date)})
                          </option>
                        ))}
                    </select>
                  ) : null}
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
            <Button variant="outline-secondary" type="button" onClick={() => setLines((prev) => [...prev, { product: "", batch: "", counted_quantity: "" }])}
            >
              + إضافة سطر
            </Button>
            <p className="muted small">
              رصيد النظام المعروض هنا = إجمالي رصيد الفرع في كل مخازنه، والتسوية من هذه الشاشة تُطبَّق على
              الفرع. التسوية المرتبطة بمخزن بعينه تُقارن برصيد ذلك المخزن وحده، لا بإجمالي الفرع. وسطر
              التشغيلة يُقارن برصيد تلك التشغيلة وحدها ويُطبَّق الفرق عليها.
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
          <label className="field" style={{ maxWidth: "14rem", marginBottom: "0.6rem" }}>
            <span>الحالة</span>
            <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
              <option value="">كل الحالات</option>
              {statusOptions.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
        {adjustments.loading ? (
          <Loading />
        ) : adjustments.error ? (
          <ErrorBox message={adjustments.error} />
        ) : (adjustments.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد تسويات بعد." />
        ) : (
          <DataTable<StockAdjustment>
            rows={(adjustments.data ?? []).filter((row) =>
              statusFilter ? String(row.status ?? "").toUpperCase() === statusFilter.toUpperCase() : true,
            )}
            rowKey={(a) => a.id}
            columns={[
              { key: "number", header: "الرقم", render: (a) => a.number ?? a.id },
              {
                key: "adjustment_date",
                header: "التاريخ",
                date: true,
                render: (a) => fmtDateDMY(a.adjustment_date),
              },
              { key: "branch", header: "الفرع", render: (a) => a.branch_name ?? "—" },
              {
                key: "status",
                header: "الحالة",
                render: (a) => (
                  <>
                    <DocStatusBadge status={a.status} label={statusAr(a.status)} />
                    {a.journal_entry ? (
                      <div>
                        <JournalInlineLink onClick={() => setJournalFor(Number(a.journal_entry))} />
                      </div>
                    ) : null}
                  </>
                ),
              },
              {
                key: "lines",
                header: "البنود",
                text: true,
                render: (a) =>
                  (a.lines ?? []).length === 0
                    ? "—"
                    : (a.lines ?? [])
                        .map(
                          (l) =>
                            `${l.product_name ?? "?"}: نظام ${l.system_quantity ?? "?"} / معدود ${l.counted_quantity} (فرق ${l.difference ?? "?"})`,
                        )
                        .join("، "),
              },
              ...(canPost || canReverse
                ? [
                    {
                      key: "actions",
                      header: "إجراءات",
                      render: (a: StockAdjustment) => (
                        <>
                          {a.status === "DRAFT" && canPost && (
                            <Button variant="outline-secondary" size="sm" type="button" disabled={actions.busy(a.id)} onClick={() => void actions.act(a.id, "post", a.number)}>
                              ترحيل
                            </Button>
                          )}
                          {a.status === "POSTED" && canReverse && (
                            <Button variant="outline-danger" size="sm" type="button" disabled={actions.busy(a.id)} onClick={() => void actions.act(a.id, "reverse", a.number)}>
                              عكس
                            </Button>
                          )}
                        </>
                      ),
                    },
                  ]
                : []),
            ]}
          />
        )}
      </Card>
        </>
      )}
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد تسوية المخزون" onClose={() => setJournalFor(null)} />
      )}
    </div>
  );
}
