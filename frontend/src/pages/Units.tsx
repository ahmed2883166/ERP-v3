// شاشة وحدات القياس — «شاشة يتحط فيها القياس» كما طلب أحمد (٢٠ ديسمبر ٢٠٢٦).
// الوحدة تُعرَّف مرة لكل شركة، ثم تُربط بالصنف كوحدة أساسية أو بديلة بمعامل
// تحويل (الكرتونة = ١٢ قطعة). الكميات في المخزون والتكلفة تبقى بالوحدة
// الأساسية دائمًا، والمستندات تحمل الوحدة ومعاملها وقت الإدخال.
import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { apiDelete, apiGet, apiPost, apiPut, companyIdOf, type Product, type ProductUnit, type UnitOfMeasure } from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Button } from "../components/Button";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { EmptyState } from "../components/EmptyState";

export default function UnitsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const canCreate = hasPerm("retail:create");
  const canEdit = hasPerm("retail:edit");
  const canDelete = hasPerm("retail:delete");

  const [name, setName] = useState("");
  const [editingId, setEditingId] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const units = useLoad<UnitOfMeasure[]>(
    () => apiGet(`/retail/units/?company=${companyId}`),
    [companyId],
  );
  const productUnits = useLoad<ProductUnit[]>(
    () => apiGet(`/retail/product-units/?company=${companyId}`),
    [companyId],
  );
  const products = useLoad<Product[]>(
    () => apiGet(`/retail/products/?company=${companyId}`),
    [companyId],
  );

  const refresh = async () => {
    units.setData(await apiGet<UnitOfMeasure[]>(`/retail/units/?company=${companyId}`));
    productUnits.setData(await apiGet<ProductUnit[]>(`/retail/product-units/?company=${companyId}`));
  };

  const reset = () => {
    setName("");
    setEditingId(null);
    setFormError(null);
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) {
      setFormError("اسم الوحدة مطلوب.");
      return;
    }
    setSaving(true);
    setFormError(null);
    setNotice(null);
    try {
      if (editingId) {
        await apiPut(`/retail/units/${editingId}/?company=${companyId}`, { name: name.trim() });
        setNotice(`تم تعديل الوحدة «${name.trim()}».`);
      } else {
        await apiPost("/retail/units/", { company: companyId, name: name.trim() });
        setNotice(`تمت إضافة الوحدة «${name.trim()}» — عرّفها الآن على الأصناف كوحدة أساسية أو بديلة.`);
      }
      reset();
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الوحدة");
    } finally {
      setSaving(false);
    }
  };

  const startEdit = (u: UnitOfMeasure) => {
    setEditingId(u.id);
    setName(u.name);
    setFormError(null);
    setNotice(null);
  };

  const toggleActive = async (u: UnitOfMeasure) => {
    setFormError(null);
    try {
      await apiPut(`/retail/units/${u.id}/?company=${companyId}`, { name: u.name, is_active: !u.is_active });
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر تغيير حالة الوحدة");
    }
  };

  const removeUnit = async (u: UnitOfMeasure) => {
    if (!window.confirm(`حذف الوحدة «${u.name}»؟ الوحدة المستخدمة في صنف أو مستند لا تُحذف — أوقفها بدلًا من ذلك.`))
      return;
    setFormError(null);
    try {
      await apiDelete(`/retail/units/${u.id}/?company=${companyId}`);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف الوحدة");
    }
  };

  const productName = (id: number) => (products.data ?? []).find((p) => p.id === id)?.name ?? String(id);
  const linkedCount = (unitId: number) =>
    (productUnits.data ?? []).filter((row) => row.unit === unitId).length;

  return (
    <div>
      <PageHeader
        title="وحدات القياس"
        subtitle="الوحدة الأساسية للصنف هي أساس كل الأرصدة وطبقات التكلفة؛ والوحدات البديلة تُعرَّف على الصنف بمعامل تحويل (الكرتونة = ١٢ قطعة) وسعر لكل وحدة."
      />

      <Card title={editingId ? "تعديل وحدة" : "إضافة وحدة"}>
        <form onSubmit={submit} className="form-grid">
          <label className="field">
            <span>اسم الوحدة</span>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="كرتونة، قطعة، كيلو، متر…"
              maxLength={64}
              disabled={!canCreate && !canEdit}
            />
          </label>
          <div className="field field-actions">
            <Button type="submit" disabled={saving || (!canCreate && !editingId) || (!canEdit && Boolean(editingId))}>
              {saving ? "جارٍ الحفظ…" : editingId ? "حفظ التعديل" : "إضافة"}
            </Button>
            {editingId && (
              <Button type="button" variant="outline-secondary" onClick={reset}>
                إلغاء
              </Button>
            )}
          </div>
        </form>
        {formError && <ErrorBox message={formError} />}
        {notice && <p className="muted">{notice}</p>}
      </Card>

      <Card title="الوحدات">
        {units.loading ? (
          <Loading />
        ) : units.error ? (
          <ErrorBox message={units.error} />
        ) : (units.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد وحدات بعد — أضف «قطعة» و«كرتونة» من الأعلى." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الوحدة</th>
                  <th className="num">أصناف تستخدمها</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(units.data ?? []).map((u) => (
                  <tr key={u.id}>
                    <td>{u.name}</td>
                    <td className="num">{linkedCount(u.id)}</td>
                    <td>{u.is_active === false ? "موقوفة" : "نشطة"}</td>
                    <td>
                      <div className="row-actions">
                        {canEdit && (
                          <>
                            <Button type="button" variant="outline-secondary" onClick={() => startEdit(u)}>
                              تعديل
                            </Button>
                            <Button type="button" variant="outline-secondary" onClick={() => void toggleActive(u)}>
                              {u.is_active === false ? "تفعيل" : "إيقاف"}
                            </Button>
                          </>
                        )}
                        {canDelete && (
                          <Button type="button" variant="outline-secondary" onClick={() => void removeUnit(u)}>
                            حذف
                          </Button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="وحدات الأصناف البديلة">
        <p className="muted">
          تُعرَّف من شاشة الصنف نفسها (الوحدة الأساسية + جدول الوحدات البديلة بمعاملها وسعرها). هذه القائمة للمتابعة فقط.
        </p>
        {productUnits.loading ? (
          <Loading />
        ) : productUnits.error ? (
          <ErrorBox message={productUnits.error} />
        ) : (productUnits.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد وحدات بديلة معرَّفة بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الصنف</th>
                  <th>الوحدة</th>
                  <th className="num">المعامل</th>
                  <th className="num">سعر الشراء</th>
                  <th className="num">سعر البيع</th>
                </tr>
              </thead>
              <tbody>
                {(productUnits.data ?? []).map((row) => (
                  <tr key={row.id}>
                    <td>
                      <Link to={`/retail/products?search=${encodeURIComponent(productName(row.product))}`}>
                        {productName(row.product)}
                      </Link>
                    </td>
                    <td>{row.unit_name ?? row.unit}</td>
                    <td className="num">{Number(row.factor).toLocaleString("en-US")}</td>
                    <td className="num">{row.purchase_price ?? "—"}</td>
                    <td className="num">{row.sale_price ?? "—"}</td>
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
