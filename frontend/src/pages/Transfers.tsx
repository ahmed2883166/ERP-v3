import { Fragment, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  apiPost,
  companyIdOf,
  type StockTransfer,
} from "../api";
import { useAuth } from "../auth";
import { docNumber } from "../labels";
import { usePermissions } from "../permissions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../components/ui";
import {
  draftLineError,
  QtyLinesEditor,
  today,
  useDocAction,
  useLookups,
  type QtyLineDraft,
} from "./commercial";
import { inputValue, readInput } from "./commercial";
import { fmtDateDMY } from "../dates";
import { DateInput } from "../components/DateInput";
import { Button } from "../components/Button";
import { RowActions } from "../components/RowActions";
import { EmptyState } from "../components/EmptyState";
import { resolveDefaultBranch } from "../hooks/useDefaultBranch";
import { SearchSelect } from "../components/SearchSelect";

// تحويل مخزون: خطوة واحدة (ترحيل مباشر) أو خطوتان — شحن إلى مخزن
// عابر «في الطريق» ثم تأكيد استلام الوجهة كليًا أو جزئيًا؛ النقص
// عند الإغلاق يُسجَّل فرقًا مُعلَّمًا ويبقى في المخزن العابر.
interface TransferLineExt {
  id?: number;
  product: number;
  product_name?: string;
  quantity: number;
  shipped_quantity?: string;
  received_quantity?: string;
  in_transit_quantity?: string;
}

interface WarehouseOption {
  id: number;
  name: string;
}

type TransferExt = Omit<StockTransfer, "lines"> & {
  lines: TransferLineExt[];
  has_discrepancy?: boolean;
  transit_warehouse_name?: string | null;
  shipped_date?: string | null;
};

const TRANSFER_STATUS_AR: Record<string, string> = {
  DRAFT: "مسودة",
  POSTED: "مرحّل (خطوة واحدة)",
  IN_TRANSIT: "مشحون — في الطريق",
  PARTIALLY_RECEIVED: "مستلم جزئيًا",
  RECEIVED: "مستلم بالكامل",
  RECEIVED_WITH_DISCREPANCY: "مستلم مع فرق (نقص مُسجَّل)",
};

const RECEIVABLE = ["IN_TRANSIT", "PARTIALLY_RECEIVED", "RECEIVED_WITH_DISCREPANCY"];

/** حالات يقبلها العكس: المرحّل بخطوة واحدة والمستلم. المشحون لم يُستلم بعد، والمسودة تُحذف. */
const REVERSIBLE = ["POSTED", "RECEIVED", "PARTIALLY_RECEIVED", "RECEIVED_WITH_DISCREPANCY"];

/** استلام تحويل: كل تأكيد استلام يُسجَّل مستندًا مستقلًا (GET transfers/{id}/receipts/). */
interface TransferReceiptLine {
  id: number;
  product_name?: string | null;
  quantity_received: string;
  shortage_quantity?: string | null;
}

interface TransferReceipt {
  id: number;
  number: string;
  receipt_date: string;
  received_by_name?: string | null;
  close_transfer: boolean;
  notes?: string;
  lines?: TransferReceiptLine[];
}

export default function TransfersPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("retail:create");
  const canPost = hasPerm("retail:post");
  const canReverse = hasPerm("retail:reverse");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/retail/transfers/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // فرع المصدر يبدأ بفرع الترويسة؛ الوجهة يختارها المستخدم (بند ٩٩).
  const [fromBranch, setFromBranch] = useState(() => resolveDefaultBranch(user?.branch));
  const [toBranch, setToBranch] = useState("");
  const [transferDate, setTransferDate] = useState(today());
  // المخزن داخل الفرع: التحويل داخل نفس الفرع مسموح فقط بين مخزنين مختلفين،
  // وبين فرعين مختلفين المخزن اختياري (الافتراضي للفرع يُستخدم إن تُرك فارغًا).
  const [fromWarehouse, setFromWarehouse] = useState("");
  const [toWarehouse, setToWarehouse] = useState("");
  const [notes, setNotes] = useState("");
  const [lines, setLines] = useState<QtyLineDraft[]>([{ product: "", quantity: 1 }]);

  // تأكيد الاستلام لتحويل مشحون واحد في كل مرة.
  const [receivingId, setReceivingId] = useState<number | null>(null);
  const [receiveQty, setReceiveQty] = useState<Record<number, number>>({});
  const [closeTransfer, setCloseTransfer] = useState(false);
  const [receiverName, setReceiverName] = useState("");
  const [receiveError, setReceiveError] = useState<string | null>(null);
  const [receiving, setReceiving] = useState(false);
  // سجل استلامات التحويل: البيانات موجودة في الـAPI وكانت الشاشة لا تعرضها.
  const [receiptsFor, setReceiptsFor] = useState<number | null>(null);
  const [receiptsData, setReceiptsData] = useState<TransferReceipt[]>([]);
  const [receiptsLoading, setReceiptsLoading] = useState(false);
  const [receiptsError, setReceiptsError] = useState<string | null>(null);

  const toggleReceipts = async (transferId: number) => {
    if (receiptsFor === transferId) {
      setReceiptsFor(null);
      return;
    }
    setReceiptsFor(transferId);
    setReceiptsError(null);
    setReceiptsLoading(true);
    try {
      setReceiptsData(await apiGet<TransferReceipt[]>(`/retail/transfers/${transferId}/receipts/`));
    } catch (err) {
      setReceiptsData([]);
      setReceiptsError(err instanceof Error ? err.message : "تعذّر جلب استلامات التحويل");
    } finally {
      setReceiptsLoading(false);
    }
  };

  const fromWarehouses = useLoad<WarehouseOption[]>(
    () =>
      fromBranch
        ? apiGet<WarehouseOption[]>(`/warehouses/warehouses/?company=${companyId}&branch=${fromBranch}`)
        : Promise.resolve([] as WarehouseOption[]),
    [companyId, fromBranch],
  );
  const toWarehouses = useLoad<WarehouseOption[]>(
    () =>
      toBranch
        ? apiGet<WarehouseOption[]>(`/warehouses/warehouses/?company=${companyId}&branch=${toBranch}`)
        : Promise.resolve([] as WarehouseOption[]),
    [companyId, toBranch],
  );

  const transfers = useLoad<TransferExt[]>(
    () => apiGet<TransferExt[]>(`/retail/transfers/?company=${companyId}`),
    [companyId],
  );
  const reload = async () => {
    transfers.setData(await apiGet<TransferExt[]>(`/retail/transfers/?company=${companyId}`));
  };
  const actions = useDocAction("/retail/transfers", reload);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    const lineError = draftLineError(lines, {  });
    if (lineError) return setFormError(lineError);
    const valid = lines.filter((l) => l.product);
    if (!fromBranch || !toBranch) return setFormError("اختر فرع المصدر وفرع الوجهة.");
    // داخل الفرع نفسه: لازم مخزنين مختلفين (نقل بين مخازن الفرع).
    if (fromBranch === toBranch) {
      if (!fromWarehouse || !toWarehouse) return setFormError("تحويل داخل الفرع نفسه يحتاج مخزن المصدر ومخزن الوجهة.");
      if (fromWarehouse === toWarehouse) return setFormError("مخزن المصدر ومخزن الوجهة هما نفس المخزن.");
    }
    if (valid.length === 0) return setFormError("أضف سطرًا واحدًا على الأقل بمنتج وكمية صحيحة.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<StockTransfer>("/retail/transfers/", {
        company: companyId,
        from_branch: fromBranch ? Number(fromBranch) : null,
        to_branch: toBranch ? Number(toBranch) : null,
        transfer_date: transferDate,
        from_warehouse: fromWarehouse ? Number(fromWarehouse) : null,
        to_warehouse: toWarehouse ? Number(toWarehouse) : null,
        notes: notes.trim() || null,
        lines: valid.map((l) => ({ product: Number(l.product), quantity: l.quantity })),
      });
      setLines([{ product: "", quantity: 1 }]);
      setNotes("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/retail/transfers");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ التحويل");
    } finally {
      setSaving(false);
    }
  };

  const startReceive = (t: TransferExt) => {
    setReceivingId(t.id);
    setCloseTransfer(false);
    setReceiveError(null);
    const initial: Record<number, number> = {};
    for (const l of t.lines ?? []) {
      if (l.id != null) initial[l.id] = Number(l.in_transit_quantity ?? 0);
    }
    setReceiveQty(initial);
  };

  const submitReceive = async (t: TransferExt) => {
    for (let i = 0; i < (t.lines ?? []).length; i += 1) {
      const l = t.lines![i];
      if (l.id == null) continue;
      const qty = receiveQty[l.id] ?? 0;
      if (!Number.isFinite(qty) || qty < 0) {
        return setReceiveError(`السطر ${i + 1}: أدخل كمية مستلمة صحيحة.`);
      }
      if (qty > Number(l.in_transit_quantity ?? 0)) {
        return setReceiveError(
          `السطر ${i + 1}: الكمية المستلمة أكبر من الكمية في الطريق (${l.in_transit_quantity ?? 0}).`,
        );
      }
    }
    const payloadLines = (t.lines ?? [])
      .filter((l) => l.id != null && (receiveQty[l.id] ?? 0) > 0)
      .map((l) => ({
        transfer_line: l.id,
        quantity_received: receiveQty[l.id as number],
      }));
    if (payloadLines.length === 0)
      return setReceiveError("أدخل كمية مستلمة أكبر من صفر في بند واحد على الأقل.");
    setReceiveError(null);
    setReceiving(true);
    try {
      await apiPost(`/retail/transfers/${t.id}/receive/`, {
        receipt_date: today(),
        received_by_name: receiverName,
        close_transfer: closeTransfer,
        lines: payloadLines,
      });
      setReceivingId(null);
      setReceiverName("");
      await reload();
    } catch (err) {
      setReceiveError(err instanceof Error ? err.message : "تعذّر تأكيد الاستلام");
    } finally {
      setReceiving(false);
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

  const linesSummary = (t: TransferExt) =>
    (t.lines ?? [])
      .map((l) => {
        const base = `${l.product_name ?? "?"} × ${l.quantity}`;
        if (t.status === "DRAFT" || t.status === "POSTED") return base;
        return `${base} (مشحون ${l.shipped_quantity ?? 0}، مستلم ${l.received_quantity ?? 0}، في الطريق ${l.in_transit_quantity ?? 0})`;
      })
      .join("، ") || "—";

  return (
    <div>
      <PageHeader
        title={isNew ? "تحويل مخزون جديد" : "تحويلات المخزون"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "نقل بضاعة بين الفروع — خطوة واحدة أو شحن ثم تأكيد استلام"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/retail/transfers">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && canCreate && (
        <Card title="بيانات التحويل">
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
              {/* بحث بالكتابة بدل السكرول (قرار أحمد ٥:٤٧ م): نفس الخانة. */}
              <SearchSelect
                label="مخزن المصدر"
                value={fromWarehouse}
                onChange={setFromWarehouse}
                placeholder="اكتب اسم المخزن"
                emptyLabel="— المخزن الافتراضي للفرع —"
                options={(fromWarehouses.data ?? []).map((w) => ({
                  value: String(w.id),
                  label: w.name,
                }))}
              />
              <SearchSelect
                label="مخزن الوجهة"
                value={toWarehouse}
                onChange={setToWarehouse}
                placeholder="اكتب اسم المخزن"
                emptyLabel="— المخزن الافتراضي للفرع —"
                options={(toWarehouses.data ?? []).map((w) => ({
                  value: String(w.id),
                  label: w.name,
                }))}
              />
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={transferDate} onChange={(v) => setTransferDate(v)} required />
              </label>
            </div>
            <label className="field">
              <span>ملاحظات</span>
              <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
            </label>
            <h3 className="sub-title">البنود</h3>
            <QtyLinesEditor
              lines={lines}
              onChange={setLines}
              products={lookups.products.data ?? []}
            />
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ التحويل"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/retail/transfers">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="قائمة التحويلات">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/retail/transfers/new">+ تحويل جديد</CreateLink>
        </div>
        <ErrorBox message={actions.error} />
        {transfers.loading ? (
          <Loading />
        ) : transfers.error ? (
          <ErrorBox message={transfers.error} />
        ) : (transfers.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد تحويلات بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th><th>التاريخ</th><th>من</th><th>إلى</th><th>الحالة</th><th>البنود</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(transfers.data ?? []).map((t) => (
                  <Fragment key={t.id}>
                    <tr>
                      <td>{docNumber(t)}</td>
                      <td className="nowrap">{fmtDateDMY(t.transfer_date)}</td>
                      <td>{t.from_branch_name ?? "—"}</td>
                      <td>{t.to_branch_name ?? "—"}</td>
                      <td>
                        {TRANSFER_STATUS_AR[t.status ?? ""] ?? t.status}
                        {t.has_discrepancy ? " ⚠ فرق" : ""}
                      </td>
                      <td>{linesSummary(t)}</td>
                      <td className="row-actions">
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => void toggleReceipts(t.id)}
                        >
                          {receiptsFor === t.id ? "إخفاء الاستلامات" : "الاستلامات"}
                        </Button>
                        <RowActions
                          primary={
                            <>
                              {canPost && t.status === "DRAFT" && (
                                <Button variant="outline-secondary" size="sm" type="button" disabled={actions.busy(t.id)} onClick={() => void actions.act(t.id, "post", docNumber(t))}
                                >
                                  ترحيل (خطوة واحدة)
                                </Button>
                              )}
                              {canPost && RECEIVABLE.includes(t.status ?? "") && (
                                <Button variant="outline-secondary" size="sm" type="button" onClick={() => startReceive(t)}
                                >
                                  تأكيد الاستلام
                                </Button>
                              )}
                              {/* العكس متاح للمرحّل والمستلم فقط: المشحون بضاعته في الطريق
                                  (يُستلم أولًا)، والمسودة تُحذف لا تُعكس. */}
                              {canReverse && REVERSIBLE.includes(t.status ?? "") && (
                                <Button variant="outline-danger" size="sm" type="button" disabled={actions.busy(t.id)} onClick={() => void actions.act(t.id, "reverse", docNumber(t))}
                                >
                                  عكس
                                </Button>
                              )}
                            </>
                          }
                        >
                        {canPost && t.status === "DRAFT" && (
                          <Button variant="outline-secondary" size="sm" type="button" disabled={actions.busy(t.id)} onClick={() => void actions.act(t.id, "ship")}
                          >
                            شحن (خطوتان)
                          </Button>
                        )}
                        </RowActions>
                      </td>
                    </tr>
                    {receiptsFor === t.id && (
                      <tr key={`${t.id}-receipts`}>
                        <td colSpan={7}>
                          <h3 className="sub-title">استلامات التحويل {docNumber(t)}</h3>
                          <ErrorBox message={receiptsError} />
                          {receiptsLoading ? (
                            <Loading />
                          ) : receiptsData.length === 0 ? (
                            <p className="muted small">لا استلامات مسجلة لهذا التحويل بعد.</p>
                          ) : (
                            <DataTable<TransferReceipt>
                              rows={receiptsData}
                              searchable={false}
                              rowKey={(r) => r.id}
                              columns={[
                                { key: "number", header: "رقم الاستلام", render: (r) => r.number },
                                {
                                  key: "receipt_date",
                                  header: "التاريخ",
                                  date: true,
                                  render: (r) => fmtDateDMY(r.receipt_date),
                                },
                                {
                                  key: "received_by",
                                  header: "المستلِم",
                                  emphasis: "name",
                                  render: (r) => r.received_by_name ?? "—",
                                },
                                {
                                  key: "close_transfer",
                                  header: "أغلق التحويل",
                                  render: (r) => (r.close_transfer ? "نعم" : "لا"),
                                },
                                {
                                  key: "lines",
                                  header: "الكميات المستلمة",
                                  text: true,
                                  render: (r) =>
                                    (r.lines ?? []).length === 0
                                      ? "—"
                                      : (r.lines ?? [])
                                          .map((l) => `${l.product_name ?? "?"}: ${l.quantity_received}`)
                                          .join("، "),
                                },
                                {
                                  key: "notes",
                                  header: "ملاحظات",
                                  text: true,
                                  render: (r) => r.notes || "—",
                                },
                              ]}
                            />
                          )}
                        </td>
                      </tr>
                    )}
                    {receivingId === t.id && (
                      <tr key={`${t.id}-receive`}>
                        <td colSpan={canPost ? 7 : 6}>
                          <div className="form-col">
                            <h3 className="sub-title">
                              تأكيد استلام التحويل {docNumber(t)} — الكميات الواصلة فعلًا
                            </h3>
                            {(t.lines ?? []).map((l) => (
                              <label className="field" key={l.id}>
                                <span>
                                  {l.product_name ?? "?"} — مشحون {l.shipped_quantity ?? 0}،
                                  مستلم سابقًا {l.received_quantity ?? 0}،
                                  في الطريق {l.in_transit_quantity ?? 0}
                                </span>
                                <input
                                  type="number"
                                  min="0"
                                  step="0.001"
                                  value={l.id != null ? inputValue(receiveQty[l.id] ?? 0) : 0}
                                  onChange={(e) => {
                                    if (l.id == null) return;
                                    setReceiveQty({ ...receiveQty, [l.id]: readInput(e.target.value) });
                                  }}
                                />
                              </label>
                            ))}
                            <label className="field">
                              <span>اسم المستلِم</span>
                              <input
                                value={receiverName}
                                onChange={(e) => setReceiverName(e.target.value)}
                              />
                            </label>
                            <label className="field">
                              <span>
                                إغلاق التحويل بهذا الاستلام (أي نقص يُسجَّل فرقًا
                                ويبقى في المخزن العابر — لا يُمتص بصمت)
                              </span>
                              <input
                                type="checkbox"
                                checked={closeTransfer}
                                onChange={(e) => setCloseTransfer(e.target.checked)}
                              />
                            </label>
                            <ErrorBox message={receiveError} />
                            <div className="form-actions">
                              <Button variant="primary" type="button" disabled={receiving} onClick={() => void submitReceive(t)}
                              >
                                {receiving ? "جارٍ التأكيد…" : "تأكيد الاستلام"}
                              </Button>
                              <Button variant="outline-secondary" type="button" disabled={receiving} onClick={() => setReceivingId(null)}
                              >
                                إلغاء
                              </Button>
                            </div>
                          </div>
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
