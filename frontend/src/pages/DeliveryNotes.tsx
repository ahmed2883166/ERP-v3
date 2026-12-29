// أذونات التسليم (الحزمة ب): تسليم جزئي أو كامل من أمر بيع — الترحيل
// يخصم المخزون عبر محرك التكلفة ويقيّد مدين 1210 / دائن 1200.
import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
  type DeliveryNote,
  type ProductBatch,
  type SalesOrder,
} from "../api";
import { readInput } from "./commercial";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { linesSummary, statusAr, today, useDocAction, useLookups } from "./commercial";
import { fmtDateDMY } from "../dates";
import { DateInput } from "../components/DateInput";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { JournalEntryCard, JournalInlineLink } from "../components/JournalEntryCard";

interface NoteLineDraft {
  order_line: string;
  product: string;
  quantity: number;
  batch: string;
  serial_numbers: string;
}

export default function DeliveryNotesPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("retail:create");
  const canPost = hasPerm("retail:post");
  // إلغاء الإذن يمر على retail:edit في الخادم (خريطة DeliveryNoteViewSet) —
  // الزر كان ظاهرًا لكل من يرى الشاشة فيأخذ 403.
  const canEdit = hasPerm("retail:edit");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/retail/delivery-notes/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  // كارت القيد المفتوح من رابط «قيد» تحت الحالة.
  const [journalFor, setJournalFor] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const [orderId, setOrderId] = useState("");
  const [branch, setBranch] = useDefaultBranch();
  const [deliveryDate, setDeliveryDate] = useState(today());
  const [notes, setNotes] = useState("");
  // المخزن الذي تخرج منه البضاعة — بدونه يخرج التسليم من المخزن الافتراضي
  // للفرع، وهذا خطأ لو الفرع فيه أكثر من مخزن.
  const [warehouse, setWarehouse] = useState("");
  const [lines, setLines] = useState<NoteLineDraft[]>([
    { order_line: "", product: "", quantity: 0, batch: "", serial_numbers: "" },
  ]);

  const warehouses = useLoad<{ id: number; name: string }[]>(
    () =>
      branch
        ? apiGet<{ id: number; name: string }[]>(`/warehouses/warehouses/?company=${companyId}&branch=${branch}`)
        : Promise.resolve([] as { id: number; name: string }[]),
    [companyId, branch],
  );

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [status, setStatus] = useState("");

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (status) q.set("status", status);
    return `/retail/delivery-notes/?${q.toString()}`;
  };
  const list = useLoad<DeliveryNote[]>(() => apiGet<DeliveryNote[]>(listUrl()), [
    companyId,
    debouncedSearch,
    status,
  ], listUrl());
  const reload = async () => {
    list.setData(await apiGet<DeliveryNote[]>(listUrl()));
  };
  const actions = useDocAction("/retail/delivery-notes", reload);

  const orders = useLoad<SalesOrder[]>(
    () => apiGet<SalesOrder[]>(`/retail/orders/?company=${companyId}`),
    [companyId],
  );
  const order = (orders.data ?? []).find((o) => String(o.id) === orderId);
  const batches = useLoad<ProductBatch[]>(
    () => apiGet<ProductBatch[]>(`/retail/batches/?company=${companyId}`),
    [companyId],
  );

  const setLine = (i: number, patch: Partial<NoteLineDraft>) =>
    setLines((prev) => prev.map((l, idx) => (idx === i ? { ...l, ...patch } : l)));

  const pickOrderLine = (i: number, orderLineId: string) => {
    const ol = order?.lines?.find((x) => String(x.id) === orderLineId);
    setLine(i, {
      order_line: orderLineId,
      product: ol ? String(ol.product) : "",
    });
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!orderId) return setFormError("اختر أمر البيع.");
    if (!branch) return setFormError("اختر الفرع.");
    for (let i = 0; i < lines.length; i += 1) {
      const l = lines[i];
      if (l.order_line && (!Number.isFinite(l.quantity) || l.quantity <= 0)) {
        return setFormError(`السطر ${i + 1}: أدخل كمية أكبر من صفر.`);
      }
    }
    const valid = lines.filter((l) => l.order_line && l.quantity > 0);
    if (valid.length === 0) return setFormError("أضف بندًا واحدًا على الأقل بكمية.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<DeliveryNote>("/retail/delivery-notes/", {
        company: companyId,
        branch: branch ? Number(branch) : null,
        sales_order: orderId ? Number(orderId) : null,
        delivery_date: deliveryDate,
        warehouse: warehouse ? Number(warehouse) : null,
        notes: notes || undefined,
        lines: valid.map((l) => ({
          order_line: Number(l.order_line),
          product: Number(l.product),
          quantity: l.quantity,
          batch: l.batch ? Number(l.batch) : null,
          serial_numbers: l.serial_numbers
            .split(/[\s,]+/)
            .map((s) => s.trim())
            .filter(Boolean),
        })),
      });
      setLines([{ order_line: "", product: "", quantity: 0, batch: "", serial_numbers: "" }]);
      setNotes("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/retail/delivery-notes");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ إذن التسليم");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "إذن تسليم جديد" : "أذونات التسليم"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "تسليم بضاعة من أمر بيع — الترحيل يخصم المخزون ويقيّد 1210 «بضاعة مسلّمة لم تُفوتر» / 1200"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/retail/delivery-notes">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && canCreate && (
        <Card title="بيانات الإذن">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>أمر البيع *</span>
                <select
                  value={orderId}
                  onChange={(e) => {
                    setOrderId(e.target.value);
                    const o = (orders.data ?? []).find((x) => String(x.id) === e.target.value);
                    if (o) setBranch(String((o as unknown as { branch?: number }).branch ?? ""));
                    setLines([{ order_line: "", product: "", quantity: 0, batch: "", serial_numbers: "" }]);
                  }}
                  required
                >
                  <option value="">— اختر الأمر —</option>
                  {(orders.data ?? []).map((o) => (
                    <option key={o.id} value={String(o.id)}>
                      {o.number} — {o.customer_name ?? ""} ({statusAr(o.status)})
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>الفرع *</span>
                <select value={branch} onChange={(e) => setBranch(e.target.value)} required>
                  <option value="">— اختر الفرع —</option>
                  {(lookups.branches.data ?? []).map((b) => (
                    <option key={b.id} value={String(b.id)}>
                      {b.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>المخزن</span>
                <select value={warehouse} onChange={(e) => setWarehouse(e.target.value)}>
                  <option value="">— المخزن الافتراضي للفرع —</option>
                  {(warehouses.data ?? []).map((w) => (
                    <option key={w.id} value={String(w.id)}>{w.name}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={deliveryDate} onChange={(v) => setDeliveryDate(v)} required />
              </label>
              <label className="field">
                <span>ملاحظات</span>
                <input value={notes} onChange={(e) => setNotes(e.target.value)} />
              </label>
            </div>
            {order && (
              <>
                <h3 className="sub-title">البنود (المتبقي من الأمر)</h3>
                {lines.map((l, i) => {
                  const ol = order.lines?.find((x) => String(x.id) === l.order_line);
                  const remaining = ol
                    ? Number(ol.quantity) - Number(ol.delivered_quantity ?? 0)
                    : 0;
                  const product = (lookups.products.data ?? []).find(
                    (p) => String(p.id) === l.product,
                  );
                  return (
                    <div key={i} className="line-row">
                      <select value={l.order_line} onChange={(e) => pickOrderLine(i, e.target.value)}>
                        <option value="">— بند الأمر —</option>
                        {(order.lines ?? []).map((x) => (
                          <option key={x.id} value={String(x.id)}>
                            {x.product_name ?? x.product} — مطلوب {x.quantity}، سُلّم{" "}
                            {x.delivered_quantity ?? 0}، متبقٍ{" "}
                            {Number(x.quantity) - Number(x.delivered_quantity ?? 0)}
                          </option>
                        ))}
                      </select>
                      <input
                        type="number"
                        step="0.001"
                        min="0"
                        max={remaining || undefined}
                        placeholder={`الكمية (متبقٍ ${remaining})`}
                        value={l.quantity || ""}
                        onChange={(e) => setLine(i, { quantity: readInput(e.target.value) })}
                      />
                      {product?.tracking_mode === "BATCH" && (
                        <select value={l.batch} onChange={(e) => setLine(i, { batch: e.target.value })}>
                          <option value="">— التشغيلة —</option>
                          {(batches.data ?? [])
                            .filter((b) => String(b.product) === l.product && Number(b.quantity) > 0)
                            .map((b) => (
                              <option key={b.id} value={String(b.id)}>
                                {b.batch_number} — {b.quantity} (تنتهي {fmtDateDMY(b.expiry_date)})
                              </option>
                            ))}
                        </select>
                      )}
                      {product?.tracking_mode === "SERIAL" && (
                        <input
                          placeholder="أرقام السيريال مفصولة بفاصلة"
                          value={l.serial_numbers}
                          onChange={(e) => setLine(i, { serial_numbers: e.target.value })}
                        />
                      )}
                      <Button variant="primary" size="sm" type="button" onClick={() => setLines((p) => [...p, { order_line: "", product: "", quantity: 0, batch: "", serial_numbers: "" }])}>
                        +
                      </Button>
                    </div>
                  );
                })}
              </>
            )}
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ الإذن (مسودة)"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/retail/delivery-notes">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="أذونات التسليم">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/retail/delivery-notes/new">+ إذن تسليم جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الإذن أو الأمر…"
          statusOptions={[
            { value: "DRAFT", label: "مسودة" },
            { value: "POSTED", label: "مرحّلة" },
            { value: "CANCELLED", label: "ملغاة" },
          ]}
          status={status}
          onStatusChange={setStatus}
          count={(list.data ?? []).length}
          onClear={() => {
            setSearch("");
            setStatus("");
          }}
        />
        <ErrorBox message={actions.error} />
        {list.loading ? (
          <Loading />
        ) : list.error ? (
          <ErrorBox message={list.error} />
        ) : (list.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد أذونات تسليم بعد." />
        ) : (
          <DataTable<DeliveryNote>
            rows={list.data ?? []}
            rowKey={(n) => n.id}
            searchable={false}
            columns={[
              { key: "number", header: "الرقم", render: (n) => n.number ?? n.id },
              {
                key: "delivery_date",
                header: "التاريخ",
                date: true,
                render: (n) => fmtDateDMY(n.delivery_date),
              },
              {
                key: "sales_order",
                header: "أمر البيع",
                render: (n) => n.sales_order_number ?? n.sales_order,
              },
              {
                key: "lines",
                header: "البنود",
                text: true,
                render: (n) =>
                  linesSummary(
                    (n.lines ?? []).map((l) => ({ product_name: l.product_name, quantity: l.quantity })),
                  ),
              },
              {
                key: "status",
                header: "الحالة",
                render: (n) => (
                  <>
                    {statusAr(n.status)}
                    {n.journal_entry ? (
                      <div>
                        <JournalInlineLink onClick={() => setJournalFor(Number(n.journal_entry))} />
                      </div>
                    ) : null}
                  </>
                ),
              },
              {
                key: "actions",
                header: "إجراءات",
                render: (n) => (
                  <>
                    {n.status === "DRAFT" && canPost && (
                      <Button variant="primary" size="sm" type="button" disabled={actions.busy(n.id, "post")} onClick={() => actions.act(n.id, "post", n.number)}>
                        {actions.busy(n.id, "post") ? "…" : "ترحيل"}
                      </Button>
                    )}{" "}
                    {n.status === "DRAFT" && canEdit && (
                      <Button variant="primary" size="sm" type="button" disabled={actions.busy(n.id, "cancel")} onClick={() => actions.act(n.id, "cancel")}>
                        إلغاء
                      </Button>
                    )}
                    {n.status === "POSTED" && (
                      <span className="muted small">
                        قيمة مسلَّمة:{" "}
                        {fmtMoney(
                          (n.lines ?? []).reduce(
                            (s, l) => s + Number(l.unit_cost ?? 0) * Number(l.quantity),
                            0,
                          ),
                        )}
                      </span>
                    )}
                  </>
                ),
              },
            ]}
          />
        )}
      </Card>
      <p className="muted small">
        ملاحظة: استلام البضاعة على جانب الشراء يتم بفاتورة الشراء نفسها (هي سند الاستلام) — لا سند استلام منفصل.
      </p>
        </>
      )}
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد إذن التسليم" onClose={() => setJournalFor(null)} />
      )}
    </div>
  );
}
