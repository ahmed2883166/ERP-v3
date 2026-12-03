import { useState, type FormEvent } from "react";
import { apiGet, apiPost, companyIdOf, fmtMoney, type Category, type Product } from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";

export default function ProductsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("retail:create");
  const companyId = companyIdOf(user);
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const [name, setName] = useState("");
  const [barcode, setBarcode] = useState("");
  const [category, setCategory] = useState("");
  const [salePrice, setSalePrice] = useState("");
  const [costPrice, setCostPrice] = useState("");
  const [taxRate, setTaxRate] = useState("0");

  const products = useLoad<Product[]>(
    () => apiGet<Product[]>(`/retail/products/?company=${companyId}`),
    [companyId],
  );
  const categories = useLoad<Category[]>(
    () => apiGet<Category[]>(`/retail/categories/?company=${companyId}`),
    [companyId],
  );

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<Product>("/retail/products/", {
        company: companyId,
        name,
        barcode: barcode || null,
        category: category ? Number(category) : null,
        sale_price: Number(salePrice),
        cost_price: costPrice ? Number(costPrice) : 0,
        tax_rate: taxRate ? Number(taxRate) : 0,
      });
      setName("");
      setBarcode("");
      setCategory("");
      setSalePrice("");
      setCostPrice("");
      setTaxRate("0");
      const fresh = await apiGet<Product[]>(`/retail/products/?company=${companyId}`);
      products.setData(fresh);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ المنتج");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader title="المنتجات" subtitle="إدارة منتجات البيع بالتجزئة" />
      {canCreate && (
        <Card title="إضافة منتج">
        <form className="form-grid" onSubmit={submit}>
          <label className="field">
            <span>اسم المنتج *</span>
            <input value={name} onChange={(e) => setName(e.target.value)} required />
          </label>
          <label className="field">
            <span>الباركود</span>
            <input value={barcode} onChange={(e) => setBarcode(e.target.value)} />
          </label>
          <label className="field">
            <span>الفئة</span>
            <select value={category} onChange={(e) => setCategory(e.target.value)}>
              <option value="">— بدون فئة —</option>
              {(categories.data ?? []).map((c) => (
                <option key={c.id} value={String(c.id)}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>سعر البيع *</span>
            <input type="number" step="0.01" min="0" value={salePrice} onChange={(e) => setSalePrice(e.target.value)} required />
          </label>
          <label className="field">
            <span>سعر التكلفة</span>
            <input type="number" step="0.01" min="0" value={costPrice} onChange={(e) => setCostPrice(e.target.value)} />
          </label>
          <label className="field">
            <span>نسبة الضريبة %</span>
            <input type="number" step="0.01" min="0" value={taxRate} onChange={(e) => setTaxRate(e.target.value)} />
          </label>
          <div className="form-actions">
            <button className="btn btn-primary" type="submit" disabled={saving}>
              {saving ? "جارٍ الحفظ…" : "حفظ المنتج"}
            </button>
          </div>
        </form>
        <ErrorBox message={formError} />
        </Card>
      )}

      <Card title="قائمة المنتجات">
        {products.loading ? (
          <Loading />
        ) : products.error ? (
          <ErrorBox message={products.error} />
        ) : (products.data ?? []).length === 0 ? (
          <p className="muted">لا توجد منتجات بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>الاسم</th>
                  <th>الباركود</th>
                  <th>سعر البيع</th>
                  <th>سعر التكلفة</th>
                  <th>الضريبة %</th>
                </tr>
              </thead>
              <tbody>
                {(products.data ?? []).map((p) => (
                  <tr key={p.id}>
                    <td>{p.id}</td>
                    <td>{p.name}</td>
                    <td>{p.barcode || "—"}</td>
                    <td>{fmtMoney(p.sale_price)}</td>
                    <td>{fmtMoney(p.cost_price ?? 0)}</td>
                    <td>{p.tax_rate ?? 0}</td>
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
