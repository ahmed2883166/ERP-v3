import { Fragment, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { inputValue, readInput } from "../commercial";
import { apiGet, apiPost, companyIdOf, fmtMoney, type PurchaseOrder } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { ListFilters } from "../../components/ListFilters";
import { EmptyState } from "../../components/EmptyState";
import { RowActions } from "../../components/RowActions";
import { ProcStatusBadge } from "./status";
import { today, useDocAction } from "../commercial";
import { PrintDocumentButton } from "../../components/PrintDocumentButton";
import { fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";

const RECEIPT_STATUS_OPTIONS = [
  { value: "DRAFT", label: "مسودة" },
  { value: "POSTED", label: "مرحّل" },
  { value: "REVERSED", label: "معكوس" },
];

// إذن استلام بضاعة (GRN) مرتبط بأمر شراء: الترحيل يستلم البضاعة في
// المخزون مقابل حساب 2020 «بضاعة مستلمة لم تُفوتر» — بلا ذمم مورّد
// حتى تصل الفاتورة المرتبطة بالإذن فتُقفل 2020 مقابل المورّد، ولا
// تستلم مخزونًا ثانيةً ولا تفوتر أكثر من المستلم.
export interface GoodsReceiptLine {
  id: number;
  purchase_order_line: number;
  product: number;
  product_name?: string;
  received_quantity: string;
  unit_cost: string;
  invoiced_quantity: string;
  uninvoiced_quantity: string;
}

export interface GoodsReceipt {
  id: number;
  branch: number;
  branch_name?: string;
  supplier: number;
  supplier_name?: string;
  purchase_order: number;
  purchase_order_number?: string;
  number?: string;
  receipt_date: string;
  received_by_name?: string;
  status: string;
  journal_number?: string | null;
  lines: GoodsReceiptLine[];
}

type OrderWithBranch = PurchaseOrder & { branch: number };

interface ReceiptDraftLine {
  purchase_order_line: number;
  product_name: string;
  ordered: number;
  already_received: number;
  quantity: number;
  batch_number: string;
  expiry_date: string;
  serial_numbers: string;
}

export default function GoodsReceiptsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("purchasing:create");
  const canPost = hasPerm("purchasing:post");
  const canReverse = hasPerm("purchasing:reverse");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/purchasing/goods-receipts/new"));
  const navigate = useNavigate();

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [orderId, setOrderId] = useState("");
  const [receiptDate, setReceiptDate] = useState(today());
  const [receiverName, setReceiverName] = useState("");
  // المخزن المستلم: فارغ = المخزن الافتراضي لفرع أمر الشراء. شركة فيها أكثر
  // من مخزن تحتاج تحديد المستودع الذي دخلته البضاعة.
  const [warehouse, setWarehouse] = useState("");
  const [draftLines, setDraftLines] = useState<ReceiptDraftLine[]>([]);

  const orders = useLoad<OrderWithBranch[]>(
    () => apiGet<OrderWithBranch[]>(`/purchasing/orders/?company=${companyId}`),
    [companyId],
  );
  const selectedOrder = (orders.data ?? []).find((o) => String(o.id) === orderId);
  const warehouses = useLoad<{ id: number; name: string }[]>(
    () =>
      selectedOrder?.branch
        ? apiGet<{ id: number; name: string }[]>(
            `/warehouses/warehouses/?company=${companyId}&branch=${selectedOrder.branch}`,
          )
        : Promise.resolve([] as { id: number; name: string }[]),
    [companyId, selectedOrder?.branch],
  );
  const receipts = useLoad<GoodsReceipt[]>(
    () => apiGet<GoodsReceipt[]>(`/purchasing/goods-receipts/?company=${companyId}`),
    [companyId],
  );
  const [receiptSearch, setReceiptSearch] = useState("");
  const [receiptStatus, setReceiptStatus] = useState("");
  // صف التفاصيل: الحقول الثانوية (الفرع/المستلِم/البنود/القيد) تفتح تحت الصف
  // بدل أعمدة تدفع الجدول للعرض الزائد عن الشاشة.
  const [detailId, setDetailId] = useState<number | null>(null);
  const filteredReceipts = (receipts.data ?? []).filter((r) => {
    if (receiptStatus && String(r.status ?? "").toUpperCase() !== receiptStatus) return false;
    const needle = receiptSearch.trim();
    if (!needle) return true;
    return [r.number, r.purchase_order_number, r.supplier_name]
      .filter(Boolean)
      .some((value) => String(value).includes(needle));
  });
  const reload = async () => {
    receipts.setData(
      await apiGet<GoodsReceipt[]>(`/purchasing/goods-receipts/?company=${companyId}`),
    );
    orders.setData(await apiGet<OrderWithBranch[]>(`/purchasing/orders/?company=${companyId}`));
  };
  const actions = useDocAction("/purchasing/goods-receipts", reload);

  const pickOrder = (value: string) => {
    setOrderId(value);
    const order = (orders.data ?? []).find((o) => String(o.id) === value);
    if (!order) {
      setDraftLines([]);
      return;
    }
    setDraftLines(
      (order.lines ?? []).map((l) => ({
        purchase_order_line: l.id ?? 0,
        product_name: l.product_name ?? "",
        ordered: Number(l.quantity),
        already_received: Number(l.received_quantity ?? 0),
        quantity: Math.max(0, Number(l.quantity) - Number(l.received_quantity ?? 0)),
        batch_number: "",
        expiry_date: "",
        serial_numbers: "",
      })),
    );
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    const order = (orders.data ?? []).find((o) => String(o.id) === orderId);
    if (!order) return setFormError("اختر أمر الشراء.");
    for (let i = 0; i < draftLines.length; i += 1) {
      const l = draftLines[i];
      if (!Number.isFinite(l.quantity) || l.quantity < 0) {
        return setFormError(`السطر ${i + 1}: أدخل كمية استلام صحيحة.`);
      }
      const remaining = l.ordered - l.already_received;
      if (l.quantity > remaining) {
        return setFormError(
          `السطر ${i + 1}: الكمية المستلمة ${l.quantity} تتجاوز المتبقي من أمر الشراء (${remaining}).`,
        );
      }
    }
    const valid = draftLines.filter((l) => l.quantity > 0);
    if (valid.length === 0)
      return setFormError("أدخل كمية مستلمة أكبر من صفر في بند واحد على الأقل.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<GoodsReceipt>("/purchasing/goods-receipts/", {
        company: companyId,
        branch: order.branch,
        supplier: order.supplier,
        purchase_order: order.id,
        receipt_date: receiptDate,
        received_by_name: receiverName,
        warehouse: warehouse ? Number(warehouse) : null,
        lines: valid.map((l) => ({
          purchase_order_line: l.purchase_order_line,
          received_quantity: l.quantity,
          batch_number: l.batch_number || undefined,
          expiry_date: l.expiry_date || undefined,
          serial_numbers: l.serial_numbers
            .split(/[\s,]+/)
            .map((s) => s.trim())
            .filter(Boolean),
        })),
      });
      setOrderId("");
      setDraftLines([]);
      setReceiverName("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/purchasing/goods-receipts");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ إذن الاستلام");
    } finally {
      setSaving(false);
    }
  };

  const linesSummary = (r: GoodsReceipt) =>
    (r.lines ?? [])
      .map(
        (l) =>
          `${l.product_name ?? "?"} × ${l.received_quantity}` +
          (Number(l.invoiced_quantity) > 0 ? ` (مفوتر ${l.invoiced_quantity})` : ""),
      )
      .join("، ") || "—";

  return (
    <div>
      <PageHeader
        title={isNew ? "إذن استلام جديد" : "أذونات استلام البضاعة"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "استلام بضاعة أمر شراء قبل فاتورة المورّد — بلا ذمم حتى الفاتورة"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/purchasing/goods-receipts">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && canCreate && (
        <Card title="بيانات إذن الاستلام">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>أمر الشراء *</span>
                <select value={orderId} onChange={(e) => pickOrder(e.target.value)} required>
                  <option value="">— اختر أمر الشراء المعتمد —</option>
                  {(orders.data ?? [])
                    .filter((o) => o.status === "APPROVED" || o.status === "PARTIAL")
                    .map((o) => (
                      <option key={o.id} value={String(o.id)}>
                        {o.number ?? o.id} — {o.supplier_name ?? ""}
                      </option>
                    ))}
                </select>
              </label>
              <label className="field">
                <span>تاريخ الاستلام *</span>
                <DateInput value={receiptDate} onChange={(v) => setReceiptDate(v)} required />
              </label>
              <label className="field">
                <span>اسم المستلِم</span>
                <input value={receiverName} onChange={(e) => setReceiverName(e.target.value)} />
              </label>
              <label className="field">
                <span>المخزن المستلم</span>
                <select value={warehouse} onChange={(e) => setWarehouse(e.target.value)}>
                  <option value="">— المخزن الافتراضي للفرع —</option>
                  {(warehouses.data ?? []).map((w) => (
                    <option key={w.id} value={String(w.id)}>{w.name}</option>
                  ))}
                </select>
              </label>
            </div>
            {draftLines.length > 0 && (
              <>
                <h3 className="sub-title">الكميات المستلمة</h3>
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>المنتج</th><th>المطلوب</th><th>المستلم سابقًا</th>
                        <th>المتبقي</th><th>المستلم الآن</th>
                        <th>التشغيلة / الصلاحية</th><th>السيريالات</th>
                      </tr>
                    </thead>
                    <tbody>
                      {draftLines.map((l, i) => (
                        <tr key={l.purchase_order_line}>
                          <td>{l.product_name}</td>
                          <td>{l.ordered}</td>
                          <td>{l.already_received}</td>
                          <td>{l.ordered - l.already_received}</td>
                          <td>
                            <input
                              type="number"
                              min="0"
                              step="0.001"
                              value={inputValue(l.quantity)}
                              onChange={(e) => {
                                const next = [...draftLines];
                                next[i] = { ...l, quantity: readInput(e.target.value) };
                                setDraftLines(next);
                              }}
                            />
                          </td>
                          <td>
                            <input
                              placeholder="رقم التشغيلة"
                              value={l.batch_number}
                              onChange={(e) => {
                                const next = [...draftLines];
                                next[i] = { ...l, batch_number: e.target.value };
                                setDraftLines(next);
                              }}
                            />
                            <DateInput value={l.expiry_date} onChange={(v) => {
                                const next = [...draftLines];
                                next[i] = { ...l, expiry_date: v };
                                setDraftLines(next);
                              }} />
                          </td>
                          <td>
                            <input
                              placeholder="سيريال لكل وحدة"
                              value={l.serial_numbers}
                              onChange={(e) => {
                                const next = [...draftLines];
                                next[i] = { ...l, serial_numbers: e.target.value };
                                setDraftLines(next);
                              }}
                            />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
            <p className="muted small">
              فرع الإذن ومورّده من أمر الشراء نفسه. الترحيل يدخل البضاعة
              المخزون مقابل 2020
              «بضاعة مستلمة لم تُفوتر» بلا ذمم مورّد.
            </p>
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ إذن الاستلام"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/purchasing/goods-receipts">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="قائمة أذونات الاستلام">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/purchasing/goods-receipts/new">+ جديد</CreateLink>
        </div>
        <ListFilters
          search={receiptSearch}
          onSearchChange={setReceiptSearch}
          searchPlaceholder="ابحث برقم الإذن أو أمر الشراء أو اسم المورد…"
          statusOptions={RECEIPT_STATUS_OPTIONS}
          status={receiptStatus}
          onStatusChange={setReceiptStatus}
          count={filteredReceipts.length}
          onClear={() => {
            setReceiptSearch("");
            setReceiptStatus("");
          }}
        />
        <ErrorBox message={actions.error} />
        {receipts.loading ? (
          <Loading />
        ) : receipts.error ? (
          <ErrorBox message={receipts.error} />
        ) : filteredReceipts.length === 0 ? (
          <EmptyState
            title={
              receiptSearch.trim() || receiptStatus
                ? "لا نتائج مطابقة للبحث."
                : "لا توجد أذونات استلام بعد."
            }
          />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th><th>التاريخ</th><th>أمر الشراء</th><th>المورّد</th>
                  <th>القيمة</th><th>الحالة</th><th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {filteredReceipts.map((r) => (
                  <Fragment key={r.id}>
                  <tr>
                    <td>{r.number ?? r.id}</td>
                    <td className="nowrap">{fmtDateDMY(r.receipt_date)}</td>
                    <td>{r.purchase_order_number ?? "—"}</td>
                    <td>{r.supplier_name ?? "—"}</td>
                    <td className="num">
                      {fmtMoney(
                        (r.lines ?? []).reduce(
                          (sum, l) => sum + Number(l.received_quantity) * Number(l.unit_cost),
                          0,
                        ),
                      )}
                    </td>
                    <td><ProcStatusBadge status={r.status} /></td>
                    <td className="row-actions">
                      <RowActions
                        primary={
                          canPost && r.status === "DRAFT" ? (
                            <Button variant="outline-primary" size="sm" type="button" disabled={actions.busy(r.id)} onClick={() => void actions.act(r.id, "post", r.number)}
                            >
                              ترحيل الاستلام
                            </Button>
                          ) : canReverse && r.status === "POSTED" ? (
                            <Button variant="outline-secondary" size="sm" type="button" disabled={actions.busy(r.id)} onClick={() => void actions.act(r.id, "reverse", r.number)}
                            >
                              عكس
                            </Button>
                          ) : null
                        }
                      >
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => setDetailId(detailId === r.id ? null : r.id)}>
                          {detailId === r.id ? "إخفاء التفاصيل" : "التفاصيل"}
                        </Button>
                        <PrintDocumentButton docType="goods_receipt" id={r.id} />
                      </RowActions>
                    </td>
                  </tr>
                  {detailId === r.id && (
                    <tr>
                      <td colSpan={7}>
                        <p className="muted small">
                          الفرع: {r.branch_name ?? "—"} · المستلِم: {r.received_by_name || "—"} · القيد:{" "}
                          {r.journal_number ?? "—"}
                        </p>
                        <p className="muted small">البنود: {linesSummary(r)}</p>
                      </td>
                    </tr>
                  )}
                  </Fragment>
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
