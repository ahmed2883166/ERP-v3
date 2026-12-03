import { useMemo, useState, type FormEvent } from "react";
import { apiGet, apiPost, companyIdOf, fmtMoney, type Branch, type Invoice, type Product, type TreasuryAccount } from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";

interface CartLine {
  product: Product;
  quantity: number;
}

export default function PosPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [search, setSearch] = useState("");
  const [cart, setCart] = useState<CartLine[]>([]);
  const [branch, setBranch] = useState("");
  const [paymentMethod, setPaymentMethod] = useState("CASH");
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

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

  const filtered = useMemo(() => {
    const q = search.trim();
    if (!q) return products.data ?? [];
    return (products.data ?? []).filter(
      (p) =>
        p.name.includes(q) ||
        (p.barcode ?? "").includes(q) ||
        String(p.id) === q,
    );
  }, [search, products.data]);

  const total = cart.reduce((s, l) => s + l.quantity * Number(l.product.sale_price), 0);

  const addToCart = (p: Product) =>
    setCart((prev) => {
      const hit = prev.find((l) => l.product.id === p.id);
      if (hit)
        return prev.map((l) =>
          l.product.id === p.id ? { ...l, quantity: l.quantity + 1 } : l,
        );
      return [...prev, { product: p, quantity: 1 }];
    });

  const setQty = (id: number, qty: number) =>
    setCart((prev) =>
      qty <= 0
        ? prev.filter((l) => l.product.id !== id)
        : prev.map((l) => (l.product.id === id ? { ...l, quantity: qty } : l)),
    );

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (cart.length === 0) {
      setError("أضف منتجًا واحدًا على الأقل.");
      return;
    }
    if (!branch) {
      setError("اختر الفرع.");
      return;
    }
    if (!treasuryAccount) {
      setError("اختر حساب الخزينة / البنك.");
      return;
    }
    setError(null);
    setSuccess(null);
    setBusy(true);
    try {
      const inv = await apiPost<Invoice>("/retail/pos-sale/", {
        company: companyId,
        branch: Number(branch),
        payment_method: paymentMethod,
        treasury_account: Number(treasuryAccount),
        items: cart.map((l) => ({ product: l.product.id, quantity: l.quantity })),
      });
      setSuccess(`تم إنشاء الفاتورة ${inv.number ?? inv.id} بنجاح — الإجمالي ${fmtMoney(inv.total ?? total)}`);
      setCart([]);
      setSearch("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر إتمام البيع");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <PageHeader title="نقطة البيع (POS)" subtitle="بيع سريع: ابحث بالاسم أو الباركود وأضف إلى السلة" />
      <div className="pos-layout">
        <Card title="المنتجات">
          <input
            className="search-input"
            type="text"
            placeholder="ابحث بالاسم أو الباركود…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          {products.loading ? (
            <Loading />
          ) : products.error ? (
            <ErrorBox message={products.error} />
          ) : (
            <div className="product-grid">
              {filtered.map((p) => (
                <button key={p.id} type="button" className="product-tile" onClick={() => addToCart(p)}>
                  <span className="product-name">{p.name}</span>
                  <span className="product-price">{fmtMoney(p.sale_price)}</span>
                  {p.barcode && <span className="muted small">{p.barcode}</span>}
                </button>
              ))}
              {filtered.length === 0 && <p className="muted">لا توجد منتجات مطابقة.</p>}
            </div>
          )}
        </Card>

        <Card title="السلة">
          <form className="form-col" onSubmit={submit}>
            {cart.length === 0 ? (
              <p className="muted">السلة فارغة.</p>
            ) : (
              <table className="table">
                <thead>
                  <tr>
                    <th>المنتج</th>
                    <th>الكمية</th>
                    <th>السعر</th>
                    <th>المجموع</th>
                  </tr>
                </thead>
                <tbody>
                  {cart.map((l) => (
                    <tr key={l.product.id}>
                      <td>{l.product.name}</td>
                      <td>
                        <input
                          className="qty-input"
                          type="number"
                          min="0"
                          step="1"
                          value={l.quantity}
                          onChange={(e) => setQty(l.product.id, Number(e.target.value))}
                        />
                      </td>
                      <td>{fmtMoney(l.product.sale_price)}</td>
                      <td>{fmtMoney(l.quantity * Number(l.product.sale_price))}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            <div className="total-bar">
              الإجمالي النقدي: <strong>{fmtMoney(total)}</strong>
            </div>
            <div className="form-grid">
              <label className="field">
                <span>الفرع *</span>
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
                  <option value="CASH">نقدي</option>
                  <option value="BANK">تحويل بنكي</option>
                  <option value="CREDIT">آجل</option>
                </select>
              </label>
              <label className="field">
                <span>حساب الخزينة / البنك *</span>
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
            <ErrorBox message={error} />
            {success && <div className="success-box">{success}</div>}
            <button className="btn btn-primary btn-block" type="submit" disabled={busy || cart.length === 0}>
              {busy ? "جارٍ إتمام البيع…" : "إتمام البيع"}
            </button>
          </form>
        </Card>
      </div>
    </div>
  );
}
