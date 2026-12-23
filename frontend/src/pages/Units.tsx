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
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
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
          <DataTable<UnitOfMeasure>
            rows={units.data ?? []}
            rowKey={(u) => u.id}
            columns={[
              { key: "name", header: "الوحدة", emphasis: "name" },
              {
                key: "linked",
                header: "أصناف تستخدمها",
                numeric: true,
                render: (u) => linkedCount(u.id),
              },
              {
                key: "status",
                header: "الحالة",
                render: (u) => (u.is_active === false ? "موقوفة" : "نشطة"),
              },
              {
                key: "actions",
                header: "إجراءات",
                render: (u) => (
                  <>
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
                  </>
                ),
              },
            ]}
          />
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
          <DataTable<ProductUnit>
            rows={productUnits.data ?? []}
            rowKey={(row) => row.id}
            columns={[
              {
                key: "product",
                header: "الصنف",
                emphasis: "name",
                render: (row) => (
                  <Link to={`/retail/products?search=${encodeURIComponent(productName(row.product))}`}>
                    {productName(row.product)}
                  </Link>
                ),
              },
              { key: "unit", header: "الوحدة", render: (row) => row.unit_name ?? row.unit },
              {
                key: "factor",
                header: "المعامل",
                numeric: true,
                render: (row) => Number(row.factor).toLocaleString("en-US"),
              },
              {
                key: "purchase_price",
                header: "سعر الشراء",
                numeric: true,
                render: (row) => row.purchase_price ?? "—",
              },
              {
                key: "sale_price",
                header: "سعر البيع",
                numeric: true,
                render: (row) => row.sale_price ?? "—",
              },
            ]}
          />
        )}
      </Card>
    </div>
  );
}
