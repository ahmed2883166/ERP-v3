import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPost,
  apiPut,
  apiUploadForm,
  companyIdOf,
  fmtMoney,
  type Category,
  type Product,
  type ProductUnit,
  type UnitOfMeasure,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, CreatePermissionNotice, DataTable, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { Button } from "../components/Button";
import { ExtraOptions } from "../components/ExtraOptions";
import { EmptyState } from "../components/EmptyState";
import { ProductCategoryAccounts } from "../components/CategoryAccountLinks";
import { ProductCardLink, ProductThumb } from "../components/ProductCard";

export default function ProductsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("retail:create");
  const canEdit = hasPerm("retail:edit");
  const canDelete = hasPerm("retail:delete");
  const companyId = companyIdOf(user);
  const [formError, setFormError] = useState<string | null>(null);
  // شاشتان: قائمة المنتجات ومسار إضافة/تعديل منتج.
  const isNew = Boolean(useMatch("/retail/products/new"));
  const navigate = useNavigate();
  const [saving, setSaving] = useState(false);

  const [name, setName] = useState("");
  // كود الصنف إلزامي في الخادم (فريد داخل الشركة) — الشاشة كانت لا
  // ترسله فيرفض الحفظ.
  const [sku, setSku] = useState("");
  // نوع سلع الجدول في شيت إقرار القيمة المضافة (0 لا يوجد / 1 جدول أول / 2 جدول ثاني).
  const [scheduleGoodsType, setScheduleGoodsType] = useState("0");
  // الوحدة: افتراضي «قطعة» كما في الموديل.
  const [unit, setUnit] = useState("قطعة");
  // الوحدة الأساسية المسجّلة (شاشة وحدات القياس) — فارغة = الوحدة النصية.
  const [baseUnit, setBaseUnit] = useState("");
  // الوحدات البديلة للصنف: وحدة + معامل تحويل + سعر لكل وحدة.
  const [altUnits, setAltUnits] = useState<
    { id?: number; unit: string; factor: string; purchase_price: string; sale_price: string }[]
  >([]);
  // منتج خدمة: بلا مخزون ولا تكلفة بضاعة — يُفوتر كإيراد فقط.
  const [isService, setIsService] = useState(false);
  const [barcode, setBarcode] = useState("");
  // صورة الصنف: ملف يُرفع بعد حفظ الصنف نفسه (يحتاج معرّفه).
  const [imageFile, setImageFile] = useState<File | null>(null);
  const [editingHasImage, setEditingHasImage] = useState(false);
  const [category, setCategory] = useState("");
  // فئة صنف جديدة من نفس الشاشة: POST /retail/categories/ كان بلا مدخل.
  const [newCategory, setNewCategory] = useState("");
  const [savingCategory, setSavingCategory] = useState(false);
  const [salePrice, setSalePrice] = useState("");
  const [purchasePrice, setPurchasePrice] = useState("");
  const [taxRate, setTaxRate] = useState("0");
  // الكود الضريبي مصدر النسبة: النسبة تُقرأ منه ولا تُكتب يدويًا.
  const [taxCode, setTaxCode] = useState("");
  const taxCodes = useLoad<{ id: number; code: string; name: string; rate: string | number }[]>(
    () => apiGet(`/tax/tax-codes/?company=${companyId}`),
    [companyId],
  );
  // تتبع المخزون (الحزمة ب): بدون تتبع / تشغيلة / سيريال.
  const [trackingMode, setTrackingMode] = useState("NONE");
  // طريقة تقييم المخزون: فارغة = طريقة الشركة الافتراضية. بدونها كل صنف
  // جديد يُقيَّم بالطريقة الافتراضية مهما كان نوعه.
  const [costMethod, setCostMethod] = useState("");
  const [standardCost, setStandardCost] = useState("");
  const [reorderLevel, setReorderLevel] = useState("");
  // المنتج الجاري تعديله (null = إضافة جديدة).
  const [editingId, setEditingId] = useState<number | null>(null);
  const [deletingId, setDeletingId] = useState<number | null>(null);

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    return `/retail/products/?${q.toString()}`;
  };
  const products = useLoad<Product[]>(
    () => apiGet<Product[]>(listUrl()),
    [companyId, debouncedSearch],
  );
  const categories = useLoad<Category[]>(
    () => apiGet<Category[]>(`/retail/categories/?company=${companyId}`),
    [companyId],
  );
  // وحدات القياس المعرَّفة للشركة — منها الوحدة الأساسية والوحدات البديلة.
  const units = useLoad<UnitOfMeasure[]>(
    () => apiGet<UnitOfMeasure[]>(`/retail/units/?company=${companyId}`),
    [companyId],
  );

  const refresh = async () => {
    products.setData(await apiGet<Product[]>(listUrl()));
  };

  const resetForm = () => {
    setName("");
    setSku("");
    setUnit("قطعة");
    setBaseUnit("");
    setAltUnits([]);
    setIsService(false);
    setBarcode("");
    setCategory("");
    setSalePrice("");
    setPurchasePrice("");
    setTaxRate("0");
    setTrackingMode("NONE");
    setImageFile(null);
    setEditingHasImage(false);
    setEditingId(null);
  };

  const startEdit = (p: Product) => {
    setEditingId(p.id);
    setName(p.name);
    setBaseUnit(p.base_unit ? String(p.base_unit) : "");
    setAltUnits([]);
    void apiGet<ProductUnit[]>(`/retail/product-units/?product=${p.id}`)
      .then((rows) =>
        setAltUnits(
          rows.map((row) => ({
            id: row.id,
            unit: String(row.unit),
            factor: String(row.factor),
            purchase_price: row.purchase_price == null ? "" : String(row.purchase_price),
            sale_price: row.sale_price == null ? "" : String(row.sale_price),
          })),
        ),
      )
      .catch(() => setAltUnits([]));
    setSku(p.sku ?? "");
    setScheduleGoodsType(String(p.schedule_goods_type ?? 0));
    setUnit(p.unit || "قطعة");
    setIsService(Boolean(p.is_service));
    setBarcode(p.barcode ?? "");
    setCategory(p.category ? String(p.category) : "");
    setSalePrice(String(p.sale_price));
    setPurchasePrice(p.purchase_price != null ? String(p.purchase_price) : "");
    setTaxRate(p.tax_rate != null ? String(p.tax_rate) : "0");
    setTaxCode(p.tax_code != null ? String(p.tax_code) : "");
    setTrackingMode(p.tracking_mode ?? "NONE");
    setImageFile(null);
    setEditingHasImage(Boolean(p.has_image));
    setFormError(null);
    // النموذج لا يظهر إلا في مسار /new: بلا هذا الانتقال كان الزر لا يفعل
    // شيئًا ظاهرًا، ثم يفتح «+ منتج جديد» النموذج ببيانات القديم فيعدّله.
    navigate("/retail/products/new");
  };

  const removeProduct = async (p: Product) => {
    if (!window.confirm(`حذف المنتج «${p.name}» نهائيًا؟ لا يمكن حذف منتج له حركات مخزون أو فواتير.`)) return;
    setDeletingId(p.id);
    setFormError(null);
    try {
      await apiDelete(`/retail/products/${p.id}/?company=${companyId}`);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف المنتج");
    } finally {
      setDeletingId(null);
    }
  };

  // إضافة فئة صنف من نفس الشاشة (كان الـ API بلا مدخل في الواجهة).
  const addCategory = async () => {
    const name = newCategory.trim();
    if (!name) return;
    setFormError(null);
    setSavingCategory(true);
    try {
      const created = await apiPost<Category>("/retail/categories/", { name });
      categories.setData([...(categories.data ?? []), created]);
      setCategory(String(created.id));
      setNewCategory("");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر إضافة الفئة");
    } finally {
      setSavingCategory(false);
    }
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    setFormError(null);
    setSaving(true);
    try {
      const baseUnitName = (units.data ?? []).find((u) => String(u.id) === baseUnit)?.name;
      const payload = {
        company: companyId,
        name,
        sku: sku.trim(),
        unit: (baseUnitName || unit).trim() || "قطعة",
        base_unit: baseUnit ? Number(baseUnit) : null,
        is_service: isService,
        schedule_goods_type: Number(scheduleGoodsType) || 0,
        barcode: barcode || null,
        category: category ? Number(category) : null,
        sale_price: Number(salePrice),
        purchase_price: purchasePrice ? Number(purchasePrice) : 0,
        tax_rate: taxRate ? Number(taxRate) : 0,
        tax_code: taxCode ? Number(taxCode) : null,
        // منتج الخدمة لا مخزون له فلا وضع تتبع.
        tracking_mode: isService ? "NONE" : trackingMode,
        cost_method: costMethod || null,
        // التكلفة المعيارية تُستخدم مع طريقة STD فقط.
        standard_cost: costMethod === "STD" && standardCost ? Number(standardCost) : 0,
        reorder_level: reorderLevel ? Number(reorderLevel) : 0,
      };
      let saved: Product;
      if (editingId) {
        saved = await apiPut<Product>(`/retail/products/${editingId}/?company=${companyId}`, payload);
      } else {
        saved = await apiPost<Product>("/retail/products/", payload);
      }
      if (imageFile) {
        const form = new FormData();
        form.append("file", imageFile);
        await apiUploadForm(`/retail/products/${saved.id}/image/?company=${companyId}`, form);
      }
      // الوحدات البديلة تُحفظ على الصنف نفسه بعد إنشائه/تحديثه.
      for (const row of altUnits) {
        if (!row.unit || !row.factor) continue;
        const body = {
          product: saved.id,
          unit: Number(row.unit),
          factor: row.factor,
          purchase_price: row.purchase_price === "" ? null : row.purchase_price,
          sale_price: row.sale_price === "" ? null : row.sale_price,
        };
        if (row.id) {
          await apiPut<ProductUnit>(`/retail/product-units/${row.id}/?company=${companyId}`, body);
        } else {
          await apiPost<ProductUnit>("/retail/product-units/", body);
        }
      }
      resetForm();
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/retail/products");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ المنتج");
    } finally {
      setSaving(false);
    }
  };

  // عمود «التتبع» يُعرض فقط إذا كان لمنتج واحد على الأقل وضع تتبع فعلي،
  // وإلا كان عمودًا كله شرطات.
  // عمود «الباركود» يظهر فقط إذا كان لصنف واحد على الأقل باركود فعلي.
  const hasBarcode = (products.data ?? []).some((p) => Boolean(p.barcode && String(p.barcode).trim()));
  const hasTracking = (products.data ?? []).some(
    (p) => p.tracking_mode === "BATCH" || p.tracking_mode === "SERIAL",
  );

  return (
    <div>
      <PageHeader
        title={isNew ? "إضافة منتج" : "المنتجات"}
        subtitle={
          isNew
            ? canCreate
              ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
              : undefined
            : "إدارة منتجات البيع بالتجزئة"
        }
      />
      {isNew && canCreate && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/retail/products">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && !canCreate && (
        <CreatePermissionNotice
          subject="منتج"
          permission="retail:create"
          returnTo="/retail/products"
        />
      )}
      {isNew && canCreate && (
        <Card title={editingId ? `تعديل المنتج #${editingId}` : "بيانات المنتج"}>
        <form className="form-grid" onSubmit={submit}>
          <label className="field">
            <span>اسم المنتج *</span>
            <input value={name} onChange={(e) => setName(e.target.value)} required />
          </label>
          <label className="field">
            <span>كود الصنف *</span>
            <input value={sku} onChange={(e) => setSku(e.target.value)} required />
          </label>
          <label className="field">
            <span>الوحدة الأساسية</span>
            <select
              value={baseUnit}
              onChange={(e) => {
                setBaseUnit(e.target.value);
                const picked = (units.data ?? []).find((u) => String(u.id) === e.target.value);
                if (picked) setUnit(picked.name);
              }}
            >
              <option value="">— بدون (تُستخدم الوحدة النصية) —</option>
              {(units.data ?? [])
                .filter((u) => u.is_active !== false)
                .map((u) => (
                  <option key={u.id} value={String(u.id)}>
                    {u.name}
                  </option>
                ))}
            </select>
            <small className="muted">
              كل أرصدة المخزون وطبقات التكلفة تُحسب بالوحدة الأساسية. الوحدات البديلة (كرتونة…)
              تُعرَّف بالأسفل بمعامل تحويل وسعر لكل وحدة.
            </small>
          </label>
          {/* نوع الصنف يفضل ظاهر (بيغيّر سلوك المخزون)، والباقي ثانوي. */}
          <label className="field">
            <span>نوع الصنف</span>
            <span>
              <input
                type="checkbox"
                checked={isService}
                onChange={(e) => setIsService(e.target.checked)}
              />{" "}
              منتج خدمة (بلا مخزون)
            </span>
          </label>
          {/* خيارات إضافية (قرار ٢ يناير): اسم الوحدة في المستندات والباركود
              ونوع سلع الجدول والفئة — مش مؤثرة في الأرصدة ولا الأسعار. */}
          <ExtraOptions label="خيارات إضافية (وحدة المستندات · باركود · فئة)">
          <label className="field">
            <span>اسم الوحدة في المستندات</span>
            <input value={unit} onChange={(e) => setUnit(e.target.value)} placeholder="قطعة" />
          </label>
          <label className="field">
            <span>الباركود</span>
            <input value={barcode} onChange={(e) => setBarcode(e.target.value)} />
          </label>
          <label className="field">
            <span>نوع سلع الجدول (إقرار الضريبة)</span>
            <select value={scheduleGoodsType} onChange={(e) => setScheduleGoodsType(e.target.value)}>
              <option value="0">لا يوجد</option>
              <option value="1">جدول أول</option>
              <option value="2">جدول ثاني</option>
            </select>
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
          {canCreate && (
            <div className="field">
              <span>فئة جديدة</span>
              <div style={{ display: "flex", gap: "0.5rem" }}>
                <input
                  style={{ flex: "1 1 auto", minWidth: 0 }}
                  value={newCategory}
                  onChange={(e) => setNewCategory(e.target.value)}
                  placeholder="اسم الفئة"
                />
                <Button
                  variant="outline-secondary"
                  type="button"
                  style={{ whiteSpace: "nowrap" }}
                  disabled={savingCategory || !newCategory.trim()}
                  onClick={() => void addCategory()}
                >
                  {savingCategory ? "جارٍ…" : "+ إضافة فئة"}
                </Button>
              </div>
            </div>
          )}

          </ExtraOptions>
          <label className="field">
            <span>سعر البيع *</span>
            <input type="number" step="0.01" min="0" value={salePrice} onChange={(e) => setSalePrice(e.target.value)} required />
          </label>
          <label className="field">
            <span>سعر الشراء</span>
            <input type="number" step="0.01" min="0" value={purchasePrice} onChange={(e) => setPurchasePrice(e.target.value)} />
          </label>
          <label className="field">
            <span>الكود الضريبي</span>
            <select
              value={taxCode}
              onChange={(e) => {
                const next = e.target.value;
                setTaxCode(next);
                const code = (taxCodes.data ?? []).find((c) => String(c.id) === next);
                setTaxRate(code ? String(code.rate) : "0");
              }}
            >
              <option value="">— بدون كود ضريبي —</option>
              {(taxCodes.data ?? []).map((c) => (
                <option key={c.id} value={String(c.id)}>
                  {c.code} — {c.name} ({c.rate}%)
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>نسبة الضريبة % (من الكود)</span>
            <input value={taxRate} readOnly title="تُملأ من الكود الضريبي المختار" />
          </label>
          <label className="field">
            <span>تتبع المخزون</span>
            <select
              value={isService ? "NONE" : trackingMode}
              disabled={isService}
              onChange={(e) => setTrackingMode(e.target.value)}
            >
              <option value="NONE">بدون تتبع</option>
              <option value="BATCH">تشغيلة (رقم + صلاحية)</option>
              <option value="SERIAL">سيريال (وحدة بوحدة)</option>
            </select>
          </label>
          <label className="field">
            <span>طريقة تقييم المخزون</span>
            <select
              value={costMethod}
              disabled={isService}
              onChange={(e) => setCostMethod(e.target.value)}
            >
              <option value="">— طريقة الشركة الافتراضية —</option>
              <option value="FIFO">الوارد أولًا يُصرف أولًا (FIFO)</option>
              <option value="AVG">المتوسط المرجح المتحرك</option>
              <option value="STD">التكلفة المعيارية</option>
            </select>
          </label>
          {costMethod === "STD" && (
            <label className="field">
              <span>التكلفة المعيارية</span>
              <input
                type="number"
                step="0.01"
                min="0"
                value={standardCost}
                onChange={(e) => setStandardCost(e.target.value)}
                placeholder="صفر = سعر الشراء"
              />
            </label>
          )}
          <label className="field">
            <span>حد إعادة الطلب</span>
            <input
              type="number"
              step="0.001"
              min="0"
              value={reorderLevel}
              onChange={(e) => setReorderLevel(e.target.value)}
              disabled={isService}
              placeholder="صفر = بلا حد"
            />
          </label>
          <div className="field" style={{ gridColumn: "1 / -1" }}>
            <span>الوحدات البديلة (كرتونة، دستة…) — معامل التحويل إلى الوحدة الأساسية</span>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>الوحدة</th>
                    <th className="num">المعامل</th>
                    <th className="num">سعر الشراء</th>
                    <th className="num">سعر البيع</th>
                    <th>حذف</th>
                  </tr>
                </thead>
                <tbody>
                  {altUnits.length === 0 ? (
                    <tr>
                      <td colSpan={5} className="muted">
                        لا وحدات بديلة — الصنف يُشرى ويُباع بالوحدة الأساسية فقط.
                      </td>
                    </tr>
                  ) : (
                    altUnits.map((row, index) => (
                      <tr key={row.id ?? `new-${index}`}>
                        <td>
                          <select
                            value={row.unit}
                            onChange={(e) =>
                              setAltUnits((prev) =>
                                prev.map((item, i) => (i === index ? { ...item, unit: e.target.value } : item)),
                              )
                            }
                          >
                            <option value="">— اختر الوحدة —</option>
                            {(units.data ?? [])
                              .filter((u) => String(u.id) !== baseUnit && u.is_active !== false)
                              .map((u) => (
                                <option key={u.id} value={String(u.id)}>
                                  {u.name}
                                </option>
                              ))}
                          </select>
                        </td>
                        <td className="num">
                          <input
                            className="erp-table-numeric"
                            type="number"
                            min="0.000001"
                            step="0.000001"
                            aria-label="المعامل"
                            value={row.factor}
                            onChange={(e) =>
                              setAltUnits((prev) =>
                                prev.map((item, i) => (i === index ? { ...item, factor: e.target.value } : item)),
                              )
                            }
                          />
                        </td>
                        <td className="num">
                          <input
                            className="erp-table-numeric"
                            type="number"
                            min="0"
                            step="0.01"
                            aria-label="سعر الشراء للوحدة"
                            placeholder="سعر الأساس × المعامل"
                            value={row.purchase_price}
                            onChange={(e) =>
                              setAltUnits((prev) =>
                                prev.map((item, i) =>
                                  i === index ? { ...item, purchase_price: e.target.value } : item,
                                ),
                              )
                            }
                          />
                        </td>
                        <td className="num">
                          <input
                            className="erp-table-numeric"
                            type="number"
                            min="0"
                            step="0.01"
                            aria-label="سعر البيع للوحدة"
                            placeholder="سعر الأساس × المعامل"
                            value={row.sale_price}
                            onChange={(e) =>
                              setAltUnits((prev) =>
                                prev.map((item, i) => (i === index ? { ...item, sale_price: e.target.value } : item)),
                              )
                            }
                          />
                        </td>
                        <td>
                          <Button
                            variant="outline-secondary"
                            type="button"
                            onClick={() => {
                              const rowId = altUnits[index]?.id;
                              setAltUnits((prev) => prev.filter((_, i) => i !== index));
                              if (rowId) {
                                void apiDelete(`/retail/product-units/${rowId}/?company=${companyId}`).catch(() =>
                                  setFormError("تعذّر حذف الوحدة البديلة"),
                                );
                              }
                            }}
                          >
                            حذف
                          </Button>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
            <Button
              variant="outline-secondary"
              type="button"
              onClick={() =>
                setAltUnits((prev) => [...prev, { unit: "", factor: "", purchase_price: "", sale_price: "" }])
              }
            >
              + وحدة بديلة
            </Button>
          </div>
          <label className="field">
            <span>صورة الصنف (PNG أو JPG أو WEBP — حتى 2 ميجابايت)</span>
            <span style={{ display: "flex", gap: "0.6rem", alignItems: "center" }}>
              {editingId && (
                <ProductThumb productId={editingId} name={name} hasImage={editingHasImage} />
              )}
              <input
                type="file"
                accept="image/png,image/jpeg,image/webp"
                onChange={(e) => setImageFile(e.target.files?.[0] ?? null)}
              />
              {editingId && editingHasImage && (
                <Button
                  variant="outline-danger"
                  type="button"
                  onClick={() => {
                    void apiDelete(`/retail/products/${editingId}/image/?company=${companyId}`)
                      .then(() => setEditingHasImage(false))
                      .catch(() => setFormError("تعذّر حذف صورة الصنف"));
                  }}
                >
                  حذف الصورة
                </Button>
              )}
            </span>
            <small className="muted">تظهر في سطر فاتورة البيع وكارت الصنف.</small>
          </label>
          <div className="form-actions">
            <Button variant="primary" type="submit" disabled={saving}>
              {saving ? "جارٍ الحفظ…" : editingId ? "حفظ التعديل" : "حفظ المنتج"}
            </Button>
            {editingId && (
              <Button variant="outline-secondary" type="button" onClick={resetForm}>
                إلغاء التعديل
              </Button>
            )}
          </div>
        </form>
        <ErrorBox message={formError} />
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="التصنيفات وحساباتها">
        {/* الربط على مستوى التصنيف: الصنف يرث حسابات تصنيفه ويستطيع مخالفتها. */}
        <ProductCategoryAccounts companyId={companyId} canEdit={canEdit} />
      </Card>
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/retail/products/new" onClick={resetForm}>+ منتج جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث باسم المنتج أو الباركود…"
          count={(products.data ?? []).length}
          onClear={() => setSearch("")}
        />
        {products.loading ? (
          <Loading />
        ) : products.error ? (
          <ErrorBox message={products.error} />
        ) : (products.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد منتجات بعد." />
        ) : (
          <DataTable<Product>
            rows={products.data ?? []}
            rowKey={(p) => p.id}
            searchable={false}
            columns={[
              {
                key: "name",
                header: "الاسم",
                emphasis: "name",
                render: (p) => (
                  <span style={{ display: "inline-flex", gap: "0.5rem", alignItems: "center" }}>
                    <ProductThumb productId={p.id} name={p.name} hasImage={p.has_image} />
                    <ProductCardLink productId={p.id} name={p.name} />
                    {p.is_service ? <span className="badge">خدمة</span> : null}
                  </span>
                ),
              },
              {
                key: "sku",
                header: "كود الصنف",
                className: "col-code",
                render: (p) => p.sku || "—",
              },
              ...(hasBarcode
                ? [{ key: "barcode", header: "الباركود", render: (p: Product) => p.barcode || "—" }]
                : []),
              {
                key: "sale_price",
                header: "سعر البيع",
                numeric: true,
                render: (p) => fmtMoney(p.sale_price),
              },
              {
                key: "purchase_price",
                header: "سعر الشراء",
                numeric: true,
                render: (p) => fmtMoney(p.purchase_price ?? 0),
              },
              {
                key: "tax_rate",
                header: "الضريبة %",
                numeric: true,
                render: (p) => p.tax_rate ?? 0,
              },
              ...(hasTracking
                ? [
                    {
                      key: "tracking",
                      header: "التتبع",
                      render: (p: Product) =>
                        p.tracking_mode === "BATCH"
                          ? "تشغيلة"
                          : p.tracking_mode === "SERIAL"
                            ? "سيريال"
                            : "—",
                    },
                  ]
                : []),
              ...((canEdit || canDelete)
                ? [
                    {
                      key: "actions",
                      header: "إجراءات",
                      render: (p: Product) => (
                        <>
                          {canEdit && (
                            <Button
                              variant="outline-secondary"
                              size="sm"
                              type="button"
                              onClick={() => startEdit(p)}
                            >
                              تعديل
                            </Button>
                          )}
                          {canDelete && (
                            <Button
                              variant="outline-danger"
                              size="sm"
                              type="button"
                              disabled={deletingId === p.id}
                              onClick={() => void removeProduct(p)}
                            >
                              {deletingId === p.id ? "جارٍ…" : "حذف"}
                            </Button>
                          )}
                        </>
                      ),
                    },
                  ]
                : []),
            ]}
          />
        )}
      </Card>
        </>
      )}
    </div>
  );
}
