import { useState } from "react";
import { Link } from "react-router-dom";
import { apiGet, apiPost, companyIdOf, type Branch, type Product } from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, DataTable, ErrorBox, PageHeader, useLoad } from "../components/ui";
import { todayISO } from "../dates";
import { DateInput } from "../components/DateInput";
import { Button } from "../components/Button";
import { resolveDefaultBranch } from "../hooks/useDefaultBranch";
import { SearchSelect } from "../components/SearchSelect";

// رصيد المخزون الافتتاحي — شاشة مستقلة (كانت ملتصقة أسفل شاشة الأرصدة).
type OpeningStockRow = {
  id: number;
  product_name: string;
  branch: number;
  branch_name?: string;
  warehouse_name?: string | null;
  quantity: string;
  unit_cost: string;
  value: string;
  opening_date: string;
  status: string;
  reversal_reason?: string;
};

export default function OpeningStockPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  // نفس صلاحيات الخادم: إنشاء الرصيد retail:create، وعكسه retail:edit.
  const canCreateOpening = hasPerm("retail:create");
  const canReverseOpening = hasPerm("retail:edit");

  const branches = useLoad<Branch[]>(
    () => apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  const warehouses = useLoad<{ id: number; name: string; code: string; branch: number }[]>(
    () => apiGet<{ id: number; name: string; code: string; branch: number }[]>(
      `/warehouses/warehouses/?company=${companyId}`,
    ),
    [companyId],
  );
  const products = useLoad<Product[]>(
    () => apiGet<Product[]>(`/retail/products/?company=${companyId}`),
    [companyId],
  );
  const openings = useLoad<OpeningStockRow[]>(
    () => apiGet<OpeningStockRow[]>(`/retail/opening-stock/?company=${companyId}`),
    [companyId],
  );
  const [opForm, setOpForm] = useState({
    // شاشة إنشاء: تبدأ بفرع الترويسة بدل حقل فارغ (بند ٩٩).
    branch: resolveDefaultBranch(user?.branch),
    warehouse: "",
    product: "",
    quantity: "",
    unit_cost: "",
    opening_date: todayISO(),
    notes: "",
    batch_number: "",
    expiry_date: "",
    serial_numbers: "",
  });
  const [opError, setOpError] = useState<string | null>(null);
  // حارس إرسال: ضغطتان سريعتان كانتا تُنشئان رصيدين وقيدين (كل واحدة
  // بتأكيدها). الزر يتعطّل أثناء الإرسال ويُصفَّر النموذج بعد النجاح.
  const [savingOpening, setSavingOpening] = useState(false);
  // المنتج المختار يحدد أثر التتبع المطلوب: تشغيلة أو سيريالات. الخادم يرفض
  // رصيدًا افتتاحيًا لمنتج متتبع بلا أثره (يبقى الرصيد عالقًا لا يُباع).
  const selectedProduct = (products.data ?? []).find((p) => String(p.id) === opForm.product);
  const trackingMode = selectedProduct?.tracking_mode ?? "NONE";

  const reload = async () => {
    openings.setData(
      await apiGet<OpeningStockRow[]>(`/retail/opening-stock/?company=${companyId}`),
    );
  };

  const submitOpening = async () => {
    if (savingOpening) return;
    setOpError(null);
    const qty = Number(opForm.quantity);
    const cost = Number(opForm.unit_cost);
    if (!opForm.branch || !opForm.product) return setOpError("اختر الفرع والمنتج.");
    if (!Number.isFinite(qty) || qty <= 0) return setOpError("الكمية يجب أن تكون أكبر من صفر.");
    if (opForm.unit_cost.trim() === "" || !Number.isFinite(cost) || cost < 0) {
      return setOpError("تكلفة الوحدة مطلوبة ولا تكون سالبة.");
    }
    const serials = opForm.serial_numbers
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    if (trackingMode === "BATCH" && !opForm.batch_number.trim()) {
      return setOpError("المنتج متتبع بالتشغيلة — أدخل رقم التشغيلة الافتتاحية.");
    }
    if (trackingMode === "SERIAL") {
      if (!serials.length) return setOpError("المنتج متتبع بالسيريال — أدخل أرقام سيريال الرصيد الافتتاحي.");
      if (serials.length !== qty) return setOpError("عدد أرقام السيريال يجب أن يساوي كمية الرصيد الافتتاحي.");
    }
    if (
      !window.confirm(
        `فتح رصيد افتتاحي: ${qty} × ${cost}؟ سيُرحَّل قيد مقابل حساب الأرصدة الافتتاحية.`,
      )
    )
      return;
    setSavingOpening(true);
    try {
      await apiPost("/retail/opening-stock/", {
        branch: Number(opForm.branch),
        warehouse: opForm.warehouse ? Number(opForm.warehouse) : null,
        product: Number(opForm.product),
        quantity: opForm.quantity,
        unit_cost: opForm.unit_cost,
        opening_date: opForm.opening_date,
        notes: opForm.notes,
        batch_number: opForm.batch_number.trim(),
        expiry_date: opForm.expiry_date || null,
        serial_numbers: serials,
      });
      await reload();
      // تصفير النموذج بعد النجاح: بقاء الكمية كان يسمح بإرسالها مرة ثانية.
      setOpForm((prev) => ({
        ...prev,
        product: "",
        quantity: "",
        unit_cost: "",
        notes: "",
        batch_number: "",
        expiry_date: "",
        serial_numbers: "",
      }));
    } catch (e) {
      setOpError(e instanceof Error ? e.message : "تعذر إنشاء الرصيد الافتتاحي");
    } finally {
      setSavingOpening(false);
    }
  };

  const reverseOpening = async (id: number) => {
    const reason = window.prompt("سبب عكس الرصيد الافتتاحي؟");
    if (!reason) return;
    setOpError(null);
    try {
      await apiPost(`/retail/opening-stock/${id}/reverse/`, { reason });
      await reload();
    } catch (e) {
      setOpError(e instanceof Error ? e.message : "تعذر العكس");
    }
  };

  return (
    <div>
      <PageHeader title="رصيد المخزون الافتتاحي" subtitle="أرصدة أول المدة بكمية وتكلفة وقيد مقابل حساب 3100" />
      <div style={{ marginBottom: "0.75rem" }}>
        {/* شاشة المخزون اتشالت (٢٧/١٢) وكل أرصدتها في تقرير المخزون. */}
        <Link className="btn btn-outline-secondary" to="/reports/stock">
          ← رجوع إلى الأرصدة
        </Link>
      </div>
      <Card title="رصيد مخزون افتتاحي">
        <p className="muted">
          يُنشأ الرصيد والحركة وطبقة التكلفة والقيد مقابل حساب الأرصدة الافتتاحية 3100 في معاملة
          واحدة. لا تعديل أو حذف مباشر — الإلغاء بالعكس الموثق.
        </p>
        {opError ? <ErrorBox message={opError} /> : null}
        {canCreateOpening && (
          <>
            <div className="form-grid">
              <label className="field">
                <span>الفرع</span>
                <select
                  value={opForm.branch}
                  onChange={(e) => setOpForm({ ...opForm, branch: e.target.value, warehouse: "" })}
                >
                  <option value="">— اختر —</option>
                  {(branches.data ?? []).map((b) => (
                    <option key={b.id} value={String(b.id)}>
                      {b.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>المخزن (اختياري)</span>
                <select
                  value={opForm.warehouse}
                  onChange={(e) => setOpForm({ ...opForm, warehouse: e.target.value })}
                >
                  <option value="">— الافتراضي —</option>
                  {(warehouses.data ?? [])
                    .filter((w) => !opForm.branch || String(w.branch) === opForm.branch)
                    .map((w) => (
                      <option key={w.id} value={String(w.id)}>
                        {w.code} — {w.name}
                      </option>
                    ))}
                </select>
              </label>
              <label className="field">
                <span>المنتج</span>
                <SearchSelect
                  bare
                  ariaLabel="المنتج"
                  value={opForm.product}
                  onChange={(v) => setOpForm({ ...opForm, product: v })}
                  emptyLabel="— اختر —"
                  placeholder="اسم الصنف أو كوده"
                  options={(products.data ?? []).map((p) => ({
                    value: String(p.id),
                    label: p.name,
                    code: p.sku,
                  }))}
                />
              </label>
              <label className="field">
                <span>الكمية</span>
                <input
                  type="number"
                  min="0"
                  step="any"
                  value={opForm.quantity}
                  onChange={(e) => setOpForm({ ...opForm, quantity: e.target.value })}
                />
              </label>
              <label className="field">
                <span>تكلفة الوحدة</span>
                <input
                  type="number"
                  min="0"
                  step="any"
                  value={opForm.unit_cost}
                  onChange={(e) => setOpForm({ ...opForm, unit_cost: e.target.value })}
                />
              </label>
              <label className="field">
                <span>التاريخ</span>
                <DateInput
                  value={opForm.opening_date}
                  onChange={(v) => setOpForm({ ...opForm, opening_date: v })}
                />
              </label>
              {trackingMode === "BATCH" && (
                <>
                  <label className="field">
                    <span>رقم التشغيلة الافتتاحية</span>
                    <input
                      value={opForm.batch_number}
                      onChange={(e) => setOpForm({ ...opForm, batch_number: e.target.value })}
                    />
                  </label>
                  <label className="field">
                    <span>تاريخ صلاحية التشغيلة (اختياري)</span>
                    <DateInput
                      value={opForm.expiry_date}
                      onChange={(v) => setOpForm({ ...opForm, expiry_date: v })}
                    />
                  </label>
                </>
              )}
              {trackingMode === "SERIAL" && (
                <label className="field">
                  <span>أرقام السيريال (مفصولة بفاصلة — بعدد الكمية)</span>
                  <input
                    value={opForm.serial_numbers}
                    onChange={(e) => setOpForm({ ...opForm, serial_numbers: e.target.value })}
                  />
                </label>
              )}
              <label className="field">
                <span>ملاحظات</span>
                <input
                  value={opForm.notes}
                  onChange={(e) => setOpForm({ ...opForm, notes: e.target.value })}
                />
              </label>
            </div>
            <Button
              variant="primary"
              type="button"
              disabled={savingOpening}
              onClick={submitOpening}
            >
              {savingOpening ? "جارٍ الحفظ…" : "إنشاء الرصيد الافتتاحي"}
            </Button>
          </>
        )}
        {(openings.data ?? []).length ? (
          <DataTable<OpeningStockRow>
            rows={openings.data ?? []}
            rowKey={(o) => o.id}
            columns={[
              { key: "product_name", header: "المنتج", emphasis: "name", render: (o) => o.product_name },
              {
                key: "place",
                header: "الفرع/المخزن",
                render: (o) => `${o.branch_name ?? ""}${o.warehouse_name ? ` / ${o.warehouse_name}` : ""}`,
              },
              {
                key: "quantity",
                header: "الكمية × التكلفة",
                numeric: true,
                // سطران بدل سطر: «123456.789 × 1234567890.12» كان يخرج الجدول
                // ٢٠px عن الحاوية على 1024.
                render: (o) => (
                  <span className="d-inline-flex flex-column">
                    <span>{o.quantity}</span>
                    <span className="text-muted">× {o.unit_cost}</span>
                  </span>
                ),
              },
              { key: "value", header: "القيمة", numeric: true, render: (o) => o.value },
              {
                key: "status",
                header: "الحالة",
                render: (o) =>
                  o.status === "REVERSED" ? `معكوس: ${o.reversal_reason ?? ""}` : "مرحّل",
              },
              {
                key: "actions",
                // عمود الإجراءات بعنوان زي باقي الشاشات: كان رأسًا فاضيًا
                // وخلية فاضية في الصفوف اللي مش قابلة للعكس، فالصف يبان
                // فيه خانة زيادة بلا معنى.
                header: "إجراءات",
                render: (o) =>
                  o.status !== "REVERSED" ? (
                    <Button variant="primary" type="button" onClick={() => reverseOpening(o.id)} disabled={!canReverseOpening}>
                      عكس
                    </Button>
                  ) : (
                    <span className="text-muted">—</span>
                  ),
              },
            ]}
          />
        ) : null}
      </Card>
    </div>
  );
}
