import { useState, type FormEvent } from "react";
import {
  apiGet,
  apiPost,
  apiPostNoBody,
  companyIdOf,
  fmtMoney,
  type Branch,
  type Invoice,
  type Partner,
  type Product,
  type TreasuryAccount,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";

interface DraftLine {
  product: string;
  quantity: number;
  price: number;
}

const PAYMENT_METHODS = [
  { value: "CASH", label: "نقدي" },
  { value: "BANK", label: "تحويل بنكي" },
  { value: "CREDIT", label: "آجل" },
];

export default function InvoicesPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("retail:create");
  const canPost = hasPerm("retail:post");
  const canReverse = hasPerm("retail:reverse");
  const showActions = canPost || canReverse;
  const companyId = companyIdOf(user);
  const [formError, setFormError] = useState<string | null>(null);
  const [rowError, setRowError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);

  const [customer, setCustomer] = useState("");
  const [branch, setBranch] = useState("");
  const [paymentMethod, setPaymentMethod] = useState("CASH");
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [lines, setLines] = useState<DraftLine[]>([{ product: "", quantity: 1, price: 0 }]);

  const invoices = useLoad<Invoice[]>(
    () => apiGet<Invoice[]>(`/retail/invoices/?company=${companyId}`),
    [companyId],
  );
  const customers = useLoad<Partner[]>(
    () => apiGet<Partner[]>(`/partners/customers/?company=${companyId}`),
    [companyId],
  );
  const products = useLoad<Product[]>(
    () => apiGet<Product[]>(`/retail/products/?company=${companyId}`),
    [companyId],
  );
  const branches = useLoad<Branch[]>(
    () => apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  const treasury = useLoad<TreasuryAccount[]>(
    () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
    [companyId],
  );

  const total = lines.reduce((s, l) => s + l.quantity * l.price, 0);

  const setLine = (i: number, patch: Partial<DraftLine>) =>
    setLines((prev) => prev.map((l, idx) => (idx === i ? { ...l, ...patch } : l)));

  const pickProduct = (i: number, productId: string) => {
    const p = (products.data ?? []).find((x) => String(x.id) === productId);
    setLine(i, { product: productId, price: p ? Number(p.sale_price) : 0 });
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    const validLines = lines.filter((l) => l.product && l.quantity > 0);
    if (validLines.length === 0) {
      setFormError("أضف سطرًا واحدًا على الأقل بمنتج وكمية صحيحة.");
      return;
    }
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<Invoice>("/retail/invoices/", {
        company: companyId,
        branch: branch ? Number(branch) : null,
        customer: customer ? Number(customer) : null,
        payment_method: paymentMethod,
        treasury_account: treasuryAccount ? Number(treasuryAccount) : null,
        lines: validLines.map((l) => ({
          product: Number(l.product),
          quantity: l.quantity,
          price: l.price,
        })),
      });
      setLines([{ product: "", quantity: 1, price: 0 }]);
      const fresh = await apiGet<Invoice[]>(`/retail/invoices/?company=${companyId}`);
      invoices.setData(fresh);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الفاتورة");
    } finally {
      setSaving(false);
    }
  };

  const act = async (inv: Invoice, action: "post" | "reverse") => {
    setBusyId(inv.id);
    setRowError(null);
    try {
      await apiPostNoBody(`/retail/invoices/${inv.id}/${action}/`);
      const fresh = await apiGet<Invoice[]>(`/retail/invoices/?company=${companyId}`);
      invoices.setData(fresh);
    } catch (err) {
      setRowError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div>
      <PageHeader title="فواتير البيع" subtitle="إنشاء فواتير البيع وترحيلها أو عكسها" />
      {canCreate && (
        <Card title="فاتورة جديدة">
        <form className="form-col" onSubmit={submit}>
          <div className="form-grid">
            <label className="field">
              <span>العميل</span>
              <select value={customer} onChange={(e) => setCustomer(e.target.value)}>
                <option value="">— بدون عميل (بيع نقدي) —</option>
                {(customers.data ?? []).map((c) => (
                  <option key={c.id} value={String(c.id)}>
                    {c.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>الفرع</span>
              <select value={branch} onChange={(e) => setBranch(e.target.value)}>
                <option value="">— اختر الفرع —</option>
                {(branches.data ?? []).map((b) => (
                  <option key={b.id} value={String(b.id)}>
                    {b.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>طريقة الدفع</span>
              <select value={paymentMethod} onChange={(e) => setPaymentMethod(e.target.value)}>
                {PAYMENT_METHODS.map((m) => (
                  <option key={m.value} value={m.value}>
                    {m.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>حساب الخزينة / البنك</span>
              <select value={treasuryAccount} onChange={(e) => setTreasuryAccount(e.target.value)}>
                <option value="">— اختر الحساب —</option>
                {(treasury.data ?? []).map((t) => (
                  <option key={t.id} value={String(t.id)}>
                    {t.name} ({t.kind})
                  </option>
                ))}
              </select>
            </label>
          </div>

          <h3 className="sub-title">البنود</h3>
          {lines.map((l, i) => (
            <div key={i} className="line-row">
              <select value={l.product} onChange={(e) => pickProduct(i, e.target.value)}>
                <option value="">— اختر المنتج —</option>
                {(products.data ?? []).map((p) => (
                  <option key={p.id} value={String(p.id)}>
                    {p.name} — {fmtMoney(p.sale_price)}
                  </option>
                ))}
              </select>
              <input
                type="number"
                min="1"
                step="1"
                placeholder="الكمية"
                value={l.quantity}
                onChange={(e) => setLine(i, { quantity: Number(e.target.value) })}
              />
              <input
                type="number"
                min="0"
                step="0.01"
                placeholder="السعر"
                value={l.price}
                onChange={(e) => setLine(i, { price: Number(e.target.value) })}
              />
              <span className="line-total">{fmtMoney(l.quantity * l.price)}</span>
              <button
                type="button"
                className="btn btn-sm btn-outline-secondary"
                onClick={() => setLines((prev) => prev.filter((_, idx) => idx !== i))}
                disabled={lines.length === 1}
              >
                حذف
              </button>
            </div>
          ))}
          <button
            type="button"
            className="btn btn-outline-secondary"
            onClick={() => setLines((prev) => [...prev, { product: "", quantity: 1, price: 0 }])}
          >
            + إضافة سطر
          </button>
          <div className="total-bar">
            الإجمالي: <strong>{fmtMoney(total)}</strong>
          </div>
          <ErrorBox message={formError} />
          <div className="form-actions">
            <button className="btn btn-primary" type="submit" disabled={saving}>
              {saving ? "جارٍ الحفظ…" : "حفظ الفاتورة"}
            </button>
          </div>
        </form>
        </Card>
      )}

      <Card title="قائمة الفواتير">
        <ErrorBox message={rowError} />
        {invoices.loading ? (
          <Loading />
        ) : invoices.error ? (
          <ErrorBox message={invoices.error} />
        ) : (invoices.data ?? []).length === 0 ? (
          <p className="muted">لا توجد فواتير بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th>
                  <th>التاريخ</th>
                  <th>العميل</th>
                  <th>طريقة الدفع</th>
                  <th>الحالة</th>
                  <th>الإجمالي</th>
                  {showActions && <th>إجراءات</th>}
                </tr>
              </thead>
              <tbody>
                {(invoices.data ?? []).map((inv) => (
                  <tr key={inv.id}>
                    <td>{inv.number ?? inv.id}</td>
                    <td>{inv.invoice_date}</td>
                    <td>{inv.customer_name ?? "—"}</td>
                    <td>{inv.payment_method ?? "—"}</td>
                    <td>{inv.status ?? "—"}</td>
                    <td>{fmtMoney(inv.total)}</td>
                    {showActions && (
                      <td className="row-actions">
                        {canPost && (
                          <button
                            className="btn btn-sm btn-outline-secondary"
                            disabled={busyId === inv.id}
                            onClick={() => void act(inv, "post")}
                          >
                            ترحيل
                          </button>
                        )}
                        {canReverse && (
                          <button
                            className="btn btn-sm btn-outline-danger"
                            disabled={busyId === inv.id}
                            onClick={() => void act(inv, "reverse")}
                          >
                            عكس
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
