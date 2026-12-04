import { useState, type FormEvent } from "react";
import {
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
  type PurchaseInvoice,
  type PurchaseOrder,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, DocumentStatusBadge, ErrorBox, Loading, PageHeader, PaymentStatusBadge, useLoad } from "../components/ui";
import { PrintPreview } from "../components/PrintPreview";
import {
  emptyPricedLine,
  linesSummary,
  PricedLinesEditor,
  today,
  useDocAction,
  useLookups,
  type PricedLineDraft,
} from "./commercial";

export default function PurchaseInvoicesPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("purchasing:create");
  const canPost = hasPerm("purchasing:post");
  const canReverse = hasPerm("purchasing:reverse");
  const showActions = canPost || canReverse;
  const companyId = companyIdOf(user);
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [printInvoice, setPrintInvoice] = useState<PurchaseInvoice | null>(null);
  const [supplier, setSupplier] = useState("");
  const [branch, setBranch] = useState("");
  const [invoiceDate, setInvoiceDate] = useState(today());
  const [purchaseOrder, setPurchaseOrder] = useState("");
  const [lines, setLines] = useState<PricedLineDraft[]>([emptyPricedLine()]);

  const invoices = useLoad<PurchaseInvoice[]>(
    () => apiGet<PurchaseInvoice[]>(`/purchasing/invoices/?company=${companyId}`),
    [companyId],
  );
  const orders = useLoad<PurchaseOrder[]>(
    () => apiGet<PurchaseOrder[]>(`/purchasing/orders/?company=${companyId}`),
    [companyId],
  );
  const reload = async () => {
    invoices.setData(await apiGet<PurchaseInvoice[]>(`/purchasing/invoices/?company=${companyId}`));
  };
  const actions = useDocAction("/purchasing/invoices", reload);

  const pickOrder = (orderId: string) => {
    setPurchaseOrder(orderId);
    if (!orderId) return;
    const po = (orders.data ?? []).find((o) => String(o.id) === orderId);
    if (!po) return;
    setSupplier(String(po.supplier ?? ""));
    setBranch("");
    setLines(
      (po.lines ?? []).map((l) => ({
        product: String(l.product),
        quantity: l.quantity,
        unit_price: Number(l.unit_cost),
        tax_rate: Number(l.tax_rate),
        discount_amount: 0,
        link: l.id ?? null,
        linkLabel: `مستلم ${l.received_quantity ?? 0} من ${l.quantity}`,
      })),
    );
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    const valid = lines.filter((l) => l.product && l.quantity > 0);
    if (!supplier) return setFormError("اختر المورد.");
    if (!branch) return setFormError("اختر الفرع.");
    if (valid.length === 0) return setFormError("أضف سطرًا واحدًا على الأقل بمنتج وكمية صحيحة.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<PurchaseInvoice>("/purchasing/invoices/", {
        company: companyId,
        branch: Number(branch),
        supplier: Number(supplier),
        purchase_order: purchaseOrder ? Number(purchaseOrder) : null,
        invoice_date: invoiceDate,
        lines: valid.map((l) => ({
          product: Number(l.product),
          purchase_order_line: l.link ?? null,
          quantity: l.quantity,
          unit_cost: l.unit_price,
          tax_rate: l.tax_rate,
        })),
      });
      setLines([emptyPricedLine()]);
      setPurchaseOrder("");
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ فاتورة الشراء");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader title="فواتير الشراء" subtitle="فواتير الموردين وترحيلها إلى المخزون والحسابات" />
      {canCreate && (
        <Card title="فاتورة شراء جديدة">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>أمر الشراء (اختياري — يعبئ البنود)</span>
                <select value={purchaseOrder} onChange={(e) => pickOrder(e.target.value)}>
                  <option value="">— بدون أمر شراء —</option>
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
                <span>المورد *</span>
                <select value={supplier} onChange={(e) => setSupplier(e.target.value)} required>
                  <option value="">— اختر المورد —</option>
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
                <span>التاريخ *</span>
                <input type="date" value={invoiceDate} onChange={(e) => setInvoiceDate(e.target.value)} required />
              </label>
            </div>
            <h3 className="sub-title">البنود</h3>
            <PricedLinesEditor
              lines={lines}
              onChange={setLines}
              products={lookups.products.data ?? []}
              priceLabel="تكلفة الوحدة"
              saleMode={false}
            />
            <ErrorBox message={formError} />
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ فاتورة الشراء"}
              </button>
            </div>
          </form>
        </Card>
      )}

      <Card title="قائمة فواتير الشراء">
        <ErrorBox message={actions.error} />
        {invoices.loading ? (
          <Loading />
        ) : invoices.error ? (
          <ErrorBox message={invoices.error} />
        ) : (invoices.data ?? []).length === 0 ? (
          <p className="muted">لا توجد فواتير شراء بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th><th>التاريخ</th><th>المورد</th><th>الحالة</th>
                  <th>حالة السداد</th>
                  <th>البنود</th><th>الإجمالي</th><th>رقم القيد</th>
                  {showActions && <th>إجراءات</th>}
                </tr>
              </thead>
              <tbody>
                {(invoices.data ?? []).map((inv) => (
                  <tr key={inv.id}>
                    <td>{inv.number ?? inv.id}</td>
                    <td>{inv.invoice_date}</td>
                    <td>{inv.supplier_name ?? "—"}</td>
                    <td><DocumentStatusBadge status={inv.status} /></td>
                    <td>
                      <PaymentStatusBadge status={inv.payment_status} />
                      {inv.payment_status === "partial" && inv.remaining_amount != null && (
                        <div className="muted" style={{ fontSize: "0.8rem" }}>
                          المتبقي: {fmtMoney(inv.remaining_amount)}
                        </div>
                      )}
                    </td>
                    <td>{linesSummary(inv.lines ?? [])}</td>
                    <td>{fmtMoney(inv.total ?? 0)}</td>
                    <td>{inv.journal_number ?? "—"}</td>
                    {showActions && (
                      <td className="row-actions">
                        {canPost && inv.status === "DRAFT" && (
                          <button className="btn btn-sm btn-outline-secondary" disabled={actions.busy(inv.id)} onClick={() => void actions.act(inv.id, "post")}>
                            ترحيل
                          </button>
                        )}
                        {canReverse && inv.status === "POSTED" && (
                          <button className="btn btn-sm btn-outline-danger" disabled={actions.busy(inv.id)} onClick={() => void actions.act(inv.id, "reverse")}>
                            عكس
                          </button>
                        )}
                        <button className="btn btn-sm btn-outline-secondary" onClick={() => setPrintInvoice(inv)}>
                          طباعة
                        </button>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {printInvoice && (
        <PrintPreview
          docType="purchase_invoice"
          title={`فاتورة شراء رقم ${printInvoice.number ?? printInvoice.id}`}
          companyName={typeof user?.company === "object" ? user.company?.name : ""}
          meta={[
            { label: "التاريخ", value: printInvoice.invoice_date },
            { label: "المورد", value: printInvoice.supplier_name ?? "—" },
            { label: "تاريخ الاستحقاق", value: printInvoice.due_date ?? "—" },
            { label: "رقم القيد", value: printInvoice.journal_number ?? "—" },
          ]}
          totals={[
            { label: "الإجمالي الفرعي", value: fmtMoney(printInvoice.subtotal ?? printInvoice.total ?? 0) },
            { label: "الضريبة", value: fmtMoney(printInvoice.tax_total ?? 0) },
            { label: "الإجمالي", value: fmtMoney(printInvoice.total ?? 0), strong: true },
          ]}
          onClose={() => setPrintInvoice(null)}
        >
          <table>
            <thead>
              <tr>
                <th>المنتج</th>
                <th>الكمية</th>
                <th>تكلفة الوحدة</th>
                <th>الإجمالي</th>
              </tr>
            </thead>
            <tbody>
              {(printInvoice.lines ?? []).map((line, i) => (
                <tr key={i}>
                  <td>{line.product_name ?? line.product ?? "—"}</td>
                  <td>{line.quantity}</td>
                  <td>{fmtMoney(line.unit_cost)}</td>
                  <td>{fmtMoney(line.line_total ?? line.quantity * line.unit_cost)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </PrintPreview>
      )}
    </div>
  );
}
