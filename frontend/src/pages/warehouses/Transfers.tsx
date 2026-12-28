// تحويلات المخازن: نقل كمية + تكلفة بين مخزنين (داخل الفرع أو بين فرعين).
import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { apiGet, companyIdOf, type Branch } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import { fmtDateDMY } from "../../dates";
import {
  draftLineError,
  inputValue,
  readInput,
  statusAr,
  today,
  useLookups,
  type QtyLineDraft,
} from "../commercial";
import {
  warehousesApi,
  type Warehouse,
  type WarehouseAvailabilityRow,
  type WarehouseLookupRow,
  type WarehouseTransfer,
} from "./api";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { RowActions } from "../../components/RowActions";
import { DocStatusBadge } from "../procurement/status";

export default function WarehouseTransfersPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("warehouses:create");
  const canEdit = hasPerm("warehouses:edit");
  // العكس ينشئ تحويلًا مرحّلًا — نفس صلاحية الترحيل لا التعديل.
  const canPost = hasPerm("warehouses:post");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/warehouses/transfers/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [formError, setFormError] = useState<string | null>(null);
  // التحويل المطلوب عكسه — نافذة تأكيد داخلية بدل window.confirm: أزرارها
  // عربية وبنفس ثيم الشاشة (الوضع الليلي)، ورسالتها متعددة السطور.
  const [reverseTarget, setReverseTarget] = useState<WarehouseTransfer | null>(null);
  // كارت القيد المفتوح من عمود «القيد» (مصدر warehouse_transfer برقم التحويل).
  const [journalSource, setJournalSource] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [branch, setBranch] = useDefaultBranch();
  const [fromWarehouse, setFromWarehouse] = useState("");
  const [toWarehouse, setToWarehouse] = useState("");
  const [transferDate, setTransferDate] = useState(today());
  const [notes, setNotes] = useState("");
  const [lines, setLines] = useState<QtyLineDraft[]>([{ product: "", quantity: 1 }]);

  const warehouses = useLoad<Warehouse[]>(
    () => warehousesApi.list(companyId),
    [companyId],
  );
  // وجهات التحويل: قراءة خفيفة لكل مخازن الشركة (كود + اسم + فرع) —
  // فيمكن اختيار وجهة في فرع آخر دون كشف أرصدة مخازن ذلك الفرع.
  const destinationWarehouses = useLoad<WarehouseLookupRow[]>(
    () => warehousesApi.lookup(companyId),
    [companyId],
  );
  const transfers = useLoad<WarehouseTransfer[]>(
    () => apiGet<WarehouseTransfer[]>(`/warehouses/transfers/?company=${companyId}`),
    [companyId],
  );
  const reload = async () => {
    transfers.setData(
      await apiGet<WarehouseTransfer[]>(`/warehouses/transfers/?company=${companyId}`),
    );
  };

  const products = lookups.products.data ?? [];
  const branches = (lookups.branches.data ?? []) as Branch[];
  const allWarehouses = warehouses.data ?? [];
  // مخزن المصدر من فرع المصدر المختار؛ مخزن الوجهة من أي فرع (تحويل بين فرعين).
  const warehouseList = branch
    ? allWarehouses.filter((w) => String(w.branch) === branch)
    : allWarehouses;
  // فروع المصدر: التي يرى المستخدم مخزنًا فيها فقط (مستخدم الفرع يرى فرعه).
  const sourceBranches = branches.filter((b) =>
    allWarehouses.some((w) => w.branch === b.id),
  );
  const destinationList = destinationWarehouses.data ?? [];
  const fromWh = warehouseList.find((w) => String(w.id) === fromWarehouse);
  const toWh = destinationList.find((w) => String(w.id) === toWarehouse);
  // الكميات المعروضة في قائمة الوجهة لصنف واحد فقط (صنف البند الوحيد):
  // بند بأكثر من صنف لا تُعرض له كمية مخزن واحدة تلبسًا. كمية فقط —
  // لا تكلفة ولا قيمة لأي مخزن في فرع آخر.
  const lineProducts = [...new Set(lines.map((l) => l.product).filter(Boolean))];
  const availabilityProduct = lineProducts.length === 1 ? Number(lineProducts[0]) : 0;
  const availability = useLoad<WarehouseAvailabilityRow[]>(
    () =>
      availabilityProduct
        ? warehousesApi.availability(companyId, availabilityProduct)
        : Promise.resolve([]),
    [companyId, availabilityProduct],
  );
  const availableByWarehouse = new Map(
    (availability.data ?? []).map((row) => [row.warehouse_id, row.quantity]),
  );
  // المتاح السالب (بيع زيادة على الرصيد الفعلي) يُفضح قبل كتابة أي كمية:
  // رقم أحمر + وسم «بيع زيادة»، منفصل عن تحذير «المطلوبة أكبر من المتاح».
  const availableValue = (warehouseId: number): number | null => {
    const raw = availableByWarehouse.get(warehouseId);
    if (raw === undefined) return null;
    return Number(raw);
  };
  const negativeAvailable = (warehouseId: number): boolean => {
    const value = availableValue(warehouseId);
    return value !== null && value < 0;
  };
  const availableQty = (warehouseId: number): string | null => {
    const qty = availableByWarehouse.get(warehouseId);
    if (qty === undefined || !availabilityProduct) return null;
    return Number(qty).toLocaleString("en-US", { maximumFractionDigits: 3 });
  };
  // المتاح في مخزن المصدر هو ما يحدد نجاح التحويل: تُعرض الكمية قبل
  // الإرسال، ويُنبَّه إن كانت المطلوبة أكبر منها (الخادم يرفضها).
  const sourceAvailable = fromWh ? availableByWarehouse.get(fromWh.id) : undefined;
  const requestedQty = lines.reduce((sum, l) => sum + (Number(l.quantity) || 0), 0);
  const shortOnSource =
    sourceAvailable !== undefined && availabilityProduct !== 0 && requestedQty > Number(sourceAvailable);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    const lineError = draftLineError(lines, {  });
    if (lineError) return setFormError(lineError);
    const valid = lines.filter((l) => l.product);
    if (!fromWarehouse || !toWarehouse) {
      return setFormError("اختر مخزن المصدر ومخزن الوجهة.");
    }
    if (fromWarehouse === toWarehouse) {
      return setFormError("مخزن المصدر والوجهة هما نفس المخزن.");
    }
    if (valid.length === 0) {
      return setFormError("أضف سطرًا واحدًا على الأقل بمنتج وكمية صحيحة.");
    }
    setFormError(null);
    setNotice(null);
    setSaving(true);
    // خطوتان منفصلتان: الإنشاء أولًا، ثم الترحيل. فشل الترحيل لا يعني
    // أن التحويل لم يُحفظ — المسودة موجودة، وإعادة الإدخال تُكرّرها.
    let created: WarehouseTransfer;
    try {
      created = await warehousesApi.createTransfer({
        company: companyId,
        branch: fromWh ? fromWh.branch : Number(branch),
        from_warehouse: Number(fromWarehouse),
        to_warehouse: Number(toWarehouse),
        transfer_date: transferDate,
        notes: notes.trim() || null,
        lines: valid.map((l) => ({ product: Number(l.product), quantity: l.quantity })),
      });
    } catch (err) {
      setFormError(
        `تعذّر إنشاء التحويل: ${err instanceof Error ? err.message : "خطأ غير متوقع"}`,
      );
      setSaving(false);
      return;
    }
    // حُفظت المسودة: يُفرَّغ النموذج فورًا حتى لا يُدخل المستخدم نفس
    // التحويل مرة أخرى فيتكرر.
    setLines([{ product: "", quantity: 1 }]);
    setNotes("");
    try {
      await warehousesApi.postTransfer(created.id);
      setNotice(`أُنشئ التحويل ${created.number ?? created.id} ورُحّل.`);
    } catch (err) {
      setFormError(
        `حُفظ التحويل ${created.number ?? created.id} كمسودة، لكن الترحيل فشل: ` +
          `${err instanceof Error ? err.message : "خطأ غير متوقع"}. ` +
          "التحويل موجود في القائمة أدناه — رحّله من هناك بدل إدخاله مرة أخرى.",
      );
    } finally {
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/warehouses/transfers");
      setSaving(false);
    }
  };

  const setLine = (idx: number, patch: Partial<QtyLineDraft>) => {
    setLines((prev) => prev.map((l, i) => (i === idx ? { ...l, ...patch } : l)));
  };

  // عكس تحويل مرحّل: تأكيد صريح يشرح الأثر، ثم تمرير رسالة رفض الخادم كما هي
  // (مثل «طبقات التحويل الأصلي … غير كافية للعكس» عند صرف جزء من الكمية).
  const doReverse = async (t: WarehouseTransfer) => {
    setFormError(null);
    setNotice(null);
    setReverseTarget(null);
    try {
      const reversal = await warehousesApi.reverseTransfer(t.id, "عكس تحويل مخازن من الشاشة");
      setNotice(`أُنشئ التحويل العكسي ${reversal.number ?? reversal.id} للتحويل ${t.number}.`);
    } catch (err) {
      setFormError(
        `تعذّر عكس التحويل ${t.number}: ` +
          `${err instanceof Error ? err.message : "خطأ غير متوقع"}`,
      );
    } finally {
      await reload();
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "تحويل مخازن جديد" : "تحويلات المخازن"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "نقل كمية وتكلفة بين مخزنين — داخل الفرع نفسه أو بين فرعين"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/warehouses/transfers">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && canCreate && (
        <Card title="بيانات التحويل">
          <form onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>فرع المصدر</span>
                <select
                  value={branch}
                  onChange={(e) => {
                    setBranch(e.target.value);
                    setFromWarehouse("");
                    setToWarehouse("");
                  }}
                >
                  <option value="">— اختر الفرع —</option>
                  {sourceBranches.map((b) => (
                    <option key={b.id} value={String(b.id)}>
                      {b.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>من مخزن</span>
                <select value={fromWarehouse} onChange={(e) => setFromWarehouse(e.target.value)}>
                  <option value="">— اختر المخزن —</option>
                  {warehouseList.map((w) => (
                    <option key={w.id} value={String(w.id)}>
                      {w.code} — {w.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>إلى مخزن</span>
                <select value={toWarehouse} onChange={(e) => setToWarehouse(e.target.value)}>
                  <option value="">— اختر المخزن —</option>
                  {destinationList.map((w) => {
                    const qty = availableQty(w.id);
                    return (
                      <option key={w.id} value={String(w.id)}>
                        {w.code}
                        {qty !== null ? ` — متاح: ${qty}` : ""} — {w.name}
                        {w.branch !== fromWh?.branch ? ` (${w.branch_name ?? ""})` : ""}
                      </option>
                    );
                  })}
                </select>
              </label>
              <label className="field">
                <span>التاريخ</span>
                <DateInput value={transferDate} onChange={setTransferDate} />
              </label>
              <label className="field">
                <span>ملاحظات</span>
                <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
              </label>
            </div>
            {fromWh && availableQty(fromWh.id) !== null && (
              <p className="muted">
                المتاح في {fromWh.code} — {fromWh.name}:{" "}
                <span style={negativeAvailable(fromWh.id) ? { color: "#b00020", fontWeight: 700 } : undefined}>
                  {availableQty(fromWh.id)} وحدة
                </span>
                {negativeAvailable(fromWh.id) && (
                  <span style={{ color: "#b00020", fontWeight: 700 }}> — بيع زيادة (المحجوز أكبر من الرصيد)</span>
                )}
                {shortOnSource
                  ? " — الكمية المطلوبة أكبر من المتاح، وسيرفض الخادم الترحيل."
                  : ""}
              </p>
            )}
            {toWh && availableQty(toWh.id) !== null && (
              <p className="muted">
                المتاح في {toWh.code} — {toWh.name}
                {toWh.branch !== fromWh?.branch ? ` (${toWh.branch_name ?? ""})` : ""}:{" "}
                <span style={negativeAvailable(toWh.id) ? { color: "#b00020", fontWeight: 700 } : undefined}>
                  {availableQty(toWh.id)} وحدة
                </span>
                {negativeAvailable(toWh.id) && (
                  <span style={{ color: "#b00020", fontWeight: 700 }}> — بيع زيادة (المحجوز أكبر من الرصيد)</span>
                )}
              </p>
            )}
            {fromWh && toWh && fromWh.branch !== toWh.branch && (
              <p className="muted">
                تحويل بين فرعين: تُنقل الكمية والتكلفة والتشغيلات/السيريالات إلى فرع الوجهة.
              </p>
            )}
            <h4>البنود</h4>
            {lines.map((line, idx) => (
              <div className="form-grid" key={idx}>
                <label className="field">
                  <span>المنتج</span>
                  <select
                    value={line.product}
                    onChange={(e) => setLine(idx, { product: e.target.value })}
                  >
                    <option value="">— اختر المنتج —</option>
                    {products.map((p) => (
                      <option key={p.id} value={String(p.id)}>
                        {p.name} ({p.sku})
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span>الكمية</span>
                  <input
                    type="number"
                    min="0"
                    step="0.001"
                    value={inputValue(line.quantity)}
                    onChange={(e) => setLine(idx, { quantity: readInput(e.target.value) })}
                  />
                </label>
                <Button variant="danger" size="sm" type="button" onClick={() => setLines((prev) => prev.filter((_, i) => i !== idx))}
                  disabled={lines.length === 1}
                >
                  حذف السطر
                </Button>
              </div>
            ))}
            <Button variant="primary" type="button" onClick={() => setLines((prev) => [...prev, { product: "", quantity: 1 }])}
            >
              + إضافة سطر
            </Button>
            {notice && <div className="success-box">{notice}</div>}
            {formError && <ErrorBox message={formError} />}
            <div>
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الترحيل…" : "إنشاء وترحيل التحويل"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/warehouses/transfers">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}
      {!isNew && (
        <>
      <Card title="التحويلات">
        {/* نتيجة الترحيل/العكس تظهر في القائمة أيضًا — الرسائل داخل بطاقة
            الإنشاء وحدها كانت تُفقد عند العمل من القائمة. */}
        {notice && <div className="success-box">{notice}</div>}
        {formError && <ErrorBox message={formError} />}
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/warehouses/transfers/new">+ جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم التحويل…"
          count={(transfers.data ?? []).length}
          onClear={() => setSearch("")}
        />
        {transfers.loading ? (
          <Loading />
        ) : transfers.error ? (
          <ErrorBox message={transfers.error} />
        ) : (transfers.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد تحويلات مخازن بعد." />
        ) : (
          <DataTable
            tableClassName="table--mobile-cards"
            rowKey={(t) => t.id}
            rows={(transfers.data ?? []).filter(
              (t) => !debouncedSearch || t.number.toLowerCase().includes(debouncedSearch.toLowerCase()),
            )}
            emptyMessage="لا توجد تحويلات مخازن بعد."
            columns={[
              { key: "number", header: "الرقم", width: "8rem", render: (t) => t.number },
              { key: "date", header: "التاريخ", width: "7rem", render: (t) => fmtDateDMY(t.transfer_date) },
              {
                // «من مخزن» و«إلى مخزن» عمود واحد بسطرين: عمودان مرنان كانا
                // يخرجان الجدول 57px عن الحاوية عند 1024.
                key: "route",
                header: "من مخزن ← إلى مخزن",
                text: true,
                render: (t) => (
                  <>
                    <span>{t.from_warehouse_name ?? t.from_warehouse}</span>
                    <span className="cell-name__secondary">إلى: {t.to_warehouse_name ?? t.to_warehouse}</span>
                  </>
                ),
              },
              {
                key: "lines",
                header: "البنود",
                render: (t) =>
                  t.lines.map((l) => `${l.product_name ?? l.product} × ${l.quantity}`).join("، "),
              },
              {
                key: "status",
                header: "الحالة",
                width: "9rem",
                render: (t) => (
                  <>
                    <DocStatusBadge status={t.status} label={statusAr(t.status)} />
                    {t.status === "POSTED" ? (
                      <div>
                        <JournalInlineLink onClick={() => setJournalSource(t.number)} />
                      </div>
                    ) : null}
                    {t.reverses ? <div className="muted">عكس للتحويل {t.reverses}</div> : null}
                    {t.is_reversed ? (
                      <div className="muted">معكوس بالمستند {t.reversal_number ?? ""}</div>
                    ) : null}
                  </>
                ),
              },
              {
                key: "actions",
                header: "إجراءات",
                width: "12rem",
                render: (t) =>
                  (canEdit && t.status === "DRAFT") ||
                  (canPost && t.status === "POSTED" && !t.is_reversed) ? (
                    <RowActions
                                    primary={
                                      canEdit && t.status === "DRAFT" ? (
                                      <Button variant="outline-primary" size="sm" type="button" onClick={async () => {
                                          setFormError(null);
                                          setNotice(null);
                                          try {
                                            await warehousesApi.postTransfer(t.id);
                                            setNotice(`تم ترحيل التحويل ${t.number}.`);
                                          } catch (err) {
                                            setFormError(
                                              `تعذّر ترحيل التحويل ${t.number}: ` +
                                                `${err instanceof Error ? err.message : "خطأ غير متوقع"}`,
                                            );
                                          } finally {
                                            await reload();
                                          }
                                        }}
                                      >
                                        ترحيل
                                      </Button>
                                      ) : canPost && t.status === "POSTED" && !t.is_reversed ? (
                                        <Button
                                          variant="outline-danger"
                                          size="sm"
                                          type="button"
                                          onClick={() => setReverseTarget(t)}
                                        >
                                          عكس التحويل
                                        </Button>
                                      ) : null
                                    }
                                  >
                                    {canEdit && t.status === "DRAFT" && (
                                      <Button variant="outline-danger" size="sm" type="button" onClick={async () => {
                                          await warehousesApi.cancelTransfer(t.id);
                                          await reload();
                                        }}
                                      >
                                        إلغاء
                                      </Button>
                                    )}
                    </RowActions>
                  ) : (
                    "—"
                  ),
              },
            ]}
          />
        )}
      </Card>
        </>
      )}
      {reverseTarget && (
        <div
          className="erp-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="تأكيد عكس التحويل"
          // تمركز رأسي لهذه النافذة وحدها: الـbackdrop المشترك أعلى الشاشة
          // (مناسب لمعاينة الطباعة الطويلة)، ونافذة قرار قصيرة في النص أهدى.
          style={{ alignItems: "center" }}
          onClick={() => setReverseTarget(null)}
        >
          <div
            className="erp-modal"
            style={{ maxWidth: "34rem" }}
            onClick={(event) => event.stopPropagation()}
          >
            <div className="erp-modal-head">
              <div>
                <h2>عكس التحويل {reverseTarget.number}؟</h2>
                <p className="muted" style={{ margin: 0 }}>
                  يُنشأ تحويل عكسي مرحّل من{" "}
                  {reverseTarget.to_warehouse_name ?? reverseTarget.to_warehouse} إلى{" "}
                  {reverseTarget.from_warehouse_name ?? reverseTarget.from_warehouse}.
                </p>
              </div>
            </div>
            <ul className="muted" style={{ paddingInlineStart: "1.1rem", margin: 0 }}>
              <li>
                الكمية ترجع لمخزن المصدر بتكلفتها الأصلية — تُخصم طبقات التحويل نفسها،
                لا أقدم طبقة في مخزن الوجهة.
              </li>
              <li>قيد فرق التكلفة على 5100 بيتعكس مع القيد الأصلي.</li>
              <li>التحويل الأصلي يفضل في السجل موسومًا «معكوس بالمستند».</li>
            </ul>
            <div className="erp-modal-actions">
              <Button variant="danger" type="button" onClick={() => void doReverse(reverseTarget)}>
                تأكيد العكس
              </Button>
              <Button variant="outline-secondary" type="button" onClick={() => setReverseTarget(null)}>
                رجوع
              </Button>
            </div>
          </div>
        </div>
      )}
      {journalSource && (
        <JournalEntryCard
          sourceType="warehouse_transfer"
          sourceId={journalSource}
          title="قيد التحويل المخزني"
          onClose={() => setJournalSource(null)}
        />
      )}
    </div>
  );
}
