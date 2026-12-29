import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { inputValue, readInput } from "../commercial";
import {
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
  type ProductUnit,
  type PurchaseOrder,
  type PurchaseOrderLine,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { DataTable, Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { ListFilters } from "../../components/ListFilters";
import { EmptyState } from "../../components/EmptyState";
import { RowActions } from "../../components/RowActions";
import { ProcStatusBadge } from "./status";
import { today, useDocAction } from "../commercial";
import { PrintDocumentButton } from "../../components/PrintDocumentButton";
import { fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";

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
  /** وحدة الاستلام: قد تخالف وحدة أمر الشراء (قطعة على أمر بالكرتونة). */
  unit?: number | null;
  unit_name?: string;
  unit_factor?: string | number | null;
  unit_cost: string;
  /** الوحدة الأساسية وتكلفتها — بها تُفوتر الكمية المتبقية. */
  base_unit?: number | null;
  base_unit_name?: string;
  base_unit_cost?: string;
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
  /** قيد إذن الاستلام — يفتح كارت القيد بسطوره. */
  journal_entry?: number | null;
  journal_number?: string | null;
  /** قيمة الإذن محسوبة على الخادم (Σ الكمية المستلمة × تكلفة الوحدة). */
  value?: string | number | null;
  lines: GoodsReceiptLine[];
}

type OrderWithBranch = PurchaseOrder & { branch: number };

interface UnitOption {
  id: number;
  name: string;
  factor: number;
}

interface ReceiptDraftLine {
  purchase_order_line: number;
  product_name: string;
  /** المطلوب والمستلم سابقًا بوحدة بند الأمر، والتحويل للأساس بالمعامل. */
  ordered: number;
  already_received: number;
  po_factor: number;
  quantity: number;
  /** وحدة الاستلام المختارة ومعاملها (١ = الوحدة الأساسية). */
  unit: string;
  unit_factor: number;
  unit_options: UnitOption[];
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
  // وحدات الأصناف: بها يُستلم بوحدة تخالف وحدة أمر الشراء (١٢٠ قطعة على
  // أمر بـ١٠ كراتين)، والمقارنة مع المتبقي تكون بالوحدة الأساسية.
  const productUnits = useLoad<ProductUnit[]>(
    () => apiGet<ProductUnit[]>(`/retail/product-units/?company=${companyId}`),
    [companyId],
  );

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
  // كارت القيد المفتوح من سطر تفاصيل الإذن.
  const [journalFor, setJournalFor] = useState<number | null>(null);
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

  // وحدات بند الأمر: الأساسية أولًا ثم وحدة الأمر ثم البديلة للصنف.
  const unitOptionsFor = (line: PurchaseOrderLine): UnitOption[] => {
    const options: UnitOption[] = [];
    if (line.base_unit) {
      options.push({ id: line.base_unit, name: line.base_unit_name ?? "الوحدة الأساسية", factor: 1 });
    }
    if (line.unit && line.unit !== line.base_unit) {
      options.push({
        id: line.unit,
        name: line.unit_name ?? String(line.unit),
        factor: Number(line.unit_factor ?? 1) || 1,
      });
    }
    for (const row of (productUnits.data ?? []).filter(
      (r) => r.product === line.product && r.is_active !== false,
    )) {
      if (options.some((o) => o.id === row.unit)) continue;
      options.push({ id: row.unit, name: row.unit_name ?? String(row.unit), factor: Number(row.factor) });
    }
    return options;
  };

  const pickOrder = (value: string) => {
    setOrderId(value);
    const order = (orders.data ?? []).find((o) => String(o.id) === value);
    if (!order) {
      setDraftLines([]);
      return;
    }
    setDraftLines(
      (order.lines ?? []).map((l) => {
        const unit_options = unitOptionsFor(l);
        // الافتراضي وحدة أمر الشراء نفسها — الاستلام بوحدة أخرى اختيار صريح.
        const poUnit = l.unit ?? l.base_unit ?? null;
        const po_factor = Number(l.unit_factor ?? 1) || 1;
        return {
          purchase_order_line: l.id ?? 0,
          product_name: l.product_name ?? "",
          ordered: Number(l.quantity),
          already_received: Number(l.received_quantity ?? 0),
          po_factor,
          quantity: Math.max(0, Number(l.quantity) - Number(l.received_quantity ?? 0)),
          unit: poUnit ? String(poUnit) : "",
          unit_factor: unit_options.find((o) => o.id === poUnit)?.factor ?? po_factor,
          unit_options,
          batch_number: "",
          expiry_date: "",
          serial_numbers: "",
        };
      }),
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
      // المقارنة بالوحدة الأساسية: الاستلام بالقطعة على أمر بالكرتونة.
      const remainingBase = Math.round((l.ordered - l.already_received) * l.po_factor * 1000) / 1000;
      const enteredBase = Math.round(l.quantity * (l.unit_factor || 1) * 1000) / 1000;
      if (enteredBase > remainingBase) {
        return setFormError(
          `السطر ${i + 1}: الكمية المستلمة ${enteredBase} تتجاوز المتبقي من أمر الشراء (${remainingBase}) بالوحدة الأساسية.`,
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
          unit: l.unit ? Number(l.unit) : null,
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
          `${l.product_name ?? "?"} × ${l.received_quantity}${l.unit_name ? ` ${l.unit_name}` : ""}` +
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
                        <th>المتبقي</th><th>الوحدة</th><th>المستلم الآن</th>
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
                            <select
                              aria-label="وحدة الاستلام"
                              value={l.unit}
                              disabled={l.unit_options.length <= 1}
                              onChange={(e) => {
                                const unitId = e.target.value;
                                const option = l.unit_options.find((o) => String(o.id) === unitId);
                                const next = [...draftLines];
                                next[i] = {
                                  ...l,
                                  unit: unitId,
                                  unit_factor: option ? option.factor : 1,
                                };
                                setDraftLines(next);
                              }}
                            >
                              {l.unit_options.length === 0 && <option value="">—</option>}
                              {l.unit_options.map((u) => (
                                <option key={u.id} value={String(u.id)}>{u.name}</option>
                              ))}
                            </select>
                          </td>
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
                    <DataTable
            tableClassName="table--mobile-cards"
            rows={filteredReceipts}
            rowKey={(r) => r.id}
            columns={[
              {
                // «أمر الشراء» نزل سطرًا ثانويًا تحت رقم الإذن: عمود 9rem كان
                // يخرج الجدول عن الحاوية عند 1024.
                key: "c0",
                header: "الرقم",
                emphasis: "name",
                render: (r) => r.number ?? r.id,
                secondary: (r) => `أمر شراء ${r.purchase_order_number ?? "—"}`,
              },
              {
                key: "c1",
                header: "التاريخ",
                render: (r) => fmtDateDMY(r.receipt_date),
              },
              {
                key: "c3",
                header: "المورّد",
                text: true,
                render: (r) => r.supplier_name ?? "—",
              },
              {
                key: "c4",
                header: "القيمة",
                numeric: true,
                // القيمة من الخادم (`value`) — نفس الرقم اللى القيد اتحسب
                // عليه. الجمع فى المتصفح fallback للسجلات القديمة بس.
                render: (r) =>
                  fmtMoney(
                    r.value ??
                      (r.lines ?? []).reduce(
                        (sum, l) => sum + Number(l.received_quantity) * Number(l.unit_cost),
                        0,
                      ),
                  ),
              },
              {
                key: "c5",
                header: "الحالة",
                render: (r) => (
                  <>
                    <ProcStatusBadge status={r.status} />
                    {r.journal_entry ? (
                      <div>
                        <JournalInlineLink
                          number={r.journal_number}
                          onClick={() => setJournalFor(Number(r.journal_entry))}
                        />
                      </div>
                    ) : null}
                  </>
                ),
              },
              {
                key: "actions",
                header: "إجراءات",
                render: (r) => (
                  <>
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
                  </>
                ),
              },
            ]}
            renderDetailRow={(r) =>
              detailId === r.id ? (
                <>
  <p className="muted small">
    الفرع: {r.branch_name ?? "—"} · المستلِم: {r.received_by_name || "—"}
  </p>
  <p className="muted small">البنود: {linesSummary(r)}</p>
                </>
              ) : null
            }
          />
        )}
      </Card>
        </>
      )}
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد إذن الاستلام" onClose={() => setJournalFor(null)} />
      )}
    </div>
  );
}
