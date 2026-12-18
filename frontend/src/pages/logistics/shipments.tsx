import { useMemo, useState, type FormEvent } from "react";
import { ListFilters } from "../../components/ListFilters";
import { apiDelete, apiGet, apiPatch, apiPost, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { Button } from "../../components/Button";
import { DateInput } from "../../components/DateInput";
import { usePermissions } from "../../permissions";
import { fmtDateDMY, todayISO } from "../../dates";

type Row = Record<string, any>;
const money = (v: unknown) => fmtMoney(v as number | string | null | undefined);
const PAGE_SIZE = 20;

const STATUS_OPTIONS = [
  { value: "PENDING", label: "قيد الانتظار" },
  { value: "IN_TRANSIT", label: "في الطريق" },
  { value: "DELIVERED", label: "تم التسليم" },
  { value: "CANCELLED", label: "ملغاة" },
];
const statusLabel = (value: string) => STATUS_OPTIONS.find((s) => s.value === value)?.label ?? value;

function Field({ label, value, onChange, type = "text", required }: { label: string; value: string; onChange: (v: string) => void; type?: string; required?: boolean }) {
  return <label>{label}<input required={required} type={type} value={value} onChange={(e) => onChange(e.target.value)} /></label>;
}

function Select({ label, value, onChange, options, required }: { label: string; value: string; onChange: (v: string) => void; options: { id: number | string; name: string }[]; required?: boolean }) {
  return (
    <label>
      {label}
      <select required={required} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">اختر…</option>
        {options.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
      </select>
    </label>
  );
}

type Options = {
  cities: { id: number | string; name: string }[];
  products: { id: number | string; name: string; tax_rate?: string }[];
  customers: { id: number | string; name: string }[];
};

/** حقول الشحنة — نفس الحقول في تبويب الإضافة وفي تعديل الصف داخل الجدول. */
function ShipmentFields({ form, setForm, options }: { form: Row; setForm: (next: Row) => void; options: Options }) {
  return (
    <>
      <Select label="الشركة المشحون لها" required value={form.customer} onChange={(v) => setForm({ ...form, customer: v })} options={options.customers} />
      <Select label="من (بلد)" required value={form.from_city} onChange={(v) => setForm({ ...form, from_city: v })} options={options.cities} />
      <Select label="إلى (بلد)" required value={form.to_city} onChange={(v) => setForm({ ...form, to_city: v })} options={options.cities} />
      <Field label="السعر" required type="number" value={form.price} onChange={(v) => setForm({ ...form, price: v })} />
      <Select label="المنتج (صنف مسجل)" value={form.product} onChange={(v) => setForm({ ...form, product: v, product_name: "" })} options={options.products} />
      {!form.product && <Field label="أو اسم المنتج" value={form.product_name} onChange={(v) => setForm({ ...form, product_name: v })} />}
      <Field label="الوزن (كجم)" type="number" value={form.weight} onChange={(v) => setForm({ ...form, weight: v })} />
      <label>تاريخ الشحنة<DateInput value={form.shipment_date} onChange={(v) => setForm({ ...form, shipment_date: v })} /></label>
      <label>
        الحالة
        <select value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value })}>
          {STATUS_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        </select>
      </label>
    </>
  );
}

const EMPTY: Row = {
  customer: "",
  from_city: "",
  to_city: "",
  price: "",
  product: "",
  product_name: "",
  weight: "",
  shipment_date: todayISO(),
  status: "PENDING",
};

/** الحالة الضريبية من كود ضريبة الصنف: بلا صنف أو بلا نسبة = معفى. */
const taxStatusOf = (row: Row, products: { id: number | string; name: string; tax_rate?: string }[]) => {
  if (!row.product) return "معفى (بلا صنف مسجل)";
  const product = products.find((p) => String(p.id) === String(row.product));
  const rate = Number(product?.tax_rate ?? 0);
  return rate > 0 ? `خاضع للضريبة ${rate}%` : "معفى";
};

/** رسالة الخادم بلا اسم الحقل («to_city: …» ← «…»). */
const cleanError = (err: unknown, fallback: string) => {
  const raw = err instanceof Error ? err.message : fallback;
  return raw.replace(/^(to_city|from_city|product_name|name|detail|non_field_errors):\s*/, "");
};

/**
 * الشحنات: تبويب جدول (بحث وفلاتر وترقيم صفحات وتعديل داخل الصف) وتبويب «شحنة جديدة».
 *
 * - «من/إلى» بلد من قائمة أسماء البلاد، لا نص حر.
 * - المنتج صنف مسجل (وبيجيب كود ضريبتة) أو اسم نصي حر يُعدّ معفوًّا.
 * - نفس البلد في «من» و«إلى» مرفوض قبل الإرسال، والخادم يرفضه أيضًا.
 * - الحذف يمنعه الخادم لو الشحنة عليها بوليصة.
 */
export function ShipmentsPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("logistics:create");
  const canEdit = hasPerm("logistics:edit");
  const canDelete = hasPerm("logistics:delete");

  const [tab, setTab] = useState<"list" | "new">("list");
  const shipments = useLoad<Row[]>(() => apiGet(`/logistics/shipments/?company=${companyId ?? 0}`), [companyId]);
  const cities = useLoad<Row[]>(() => apiGet(`/logistics/cities/?company=${companyId ?? 0}`), [companyId]);
  const customers = useLoad<Row[]>(() => apiGet(`/partners/customers/?company=${companyId ?? 0}`), [companyId]);
  const products = useLoad<Row[]>(() => apiGet(`/retail/products/?company=${companyId ?? 0}`), [companyId]);

  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState<Row>(EMPTY);

  // تعديل داخل الصف: معرّف الشحنة الجاري تعديلها + مسودة حقولها.
  const [editingId, setEditingId] = useState<number | null>(null);
  const [draft, setDraft] = useState<Row>(EMPTY);

  // بحث وفلاتر وترقيم صفحات.
  const [search, setSearch] = useState("");
  const [shipperFilter, setShipperFilter] = useState("");
  const [cityFilter, setCityFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [page, setPage] = useState(0);

  const options: Options = {
    cities: (cities.data ?? []).map((c) => ({ id: c.id, name: c.name })),
    products: (products.data ?? []).map((p) => ({ id: p.id, name: p.name, tax_rate: p.tax_rate })),
    customers: (customers.data ?? []).map((c) => ({ id: c.id, name: c.name })),
  };

  const reload = async () => shipments.setData(await apiGet(`/logistics/shipments/?company=${companyId ?? 0}`));

  const filtered = useMemo(() => {
    const term = search.trim();
    return (shipments.data ?? []).filter((row) => {
      if (shipperFilter && String(row.customer ?? "") !== shipperFilter) return false;
      if (cityFilter && String(row.from_city ?? "") !== cityFilter && String(row.to_city ?? "") !== cityFilter) return false;
      if (statusFilter && String(row.status ?? "") !== statusFilter) return false;
      if (!term) return true;
      const haystack = [row.customer_name, row.from_city_name, row.to_city_name, row.product_name, row.origin, row.destination]
        .filter(Boolean)
        .join(" ");
      return haystack.includes(term);
    });
  }, [shipments.data, search, shipperFilter, cityFilter, statusFilter]);

  const pages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const current = Math.min(page, pages - 1);
  const visible = filtered.slice(current * PAGE_SIZE, current * PAGE_SIZE + PAGE_SIZE);

  const payloadOf = (row: Row) => ({
    customer: row.customer ? Number(row.customer) : null,
    from_city: row.from_city ? Number(row.from_city) : null,
    to_city: row.to_city ? Number(row.to_city) : null,
    product: row.product ? Number(row.product) : null,
    product_name: row.product_name || "",
    price: row.price || "0",
    weight: row.weight || "0",
    shipment_date: row.shipment_date || null,
    status: row.status,
  });

  const guardSameCity = (row: Row) => {
    if (row.from_city && row.from_city === row.to_city) {
      setError("«إلى» لازم تكون بلدًا مختلفًا عن «من» — اختر بلد وصول غير بلد الشحن.");
      return false;
    }
    return true;
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setNotice(null);
    if (!guardSameCity(form)) return;
    setBusy(true);
    try {
      await apiPost("/logistics/shipments/", payloadOf(form));
      setNotice("تم حفظ الشحنة");
      setForm(EMPTY);
      await reload();
      setTab("list");
    } catch (err) {
      setError(cleanError(err, "تعذّر حفظ الشحنة"));
    } finally {
      setBusy(false);
    }
  };

  const startEdit = (row: Row) => {
    setEditingId(row.id);
    setDraft({
      customer: row.customer ? String(row.customer) : "",
      from_city: row.from_city ? String(row.from_city) : "",
      to_city: row.to_city ? String(row.to_city) : "",
      price: String(row.price ?? ""),
      product: row.product ? String(row.product) : "",
      product_name: row.product_name ?? "",
      weight: String(row.weight ?? ""),
      shipment_date: row.shipment_date ?? "",
      status: row.status ?? "PENDING",
    });
    setError(null);
    setNotice(null);
  };

  const saveRow = async (row: Row) => {
    setError(null);
    setNotice(null);
    if (!guardSameCity(draft)) return;
    setBusy(true);
    try {
      await apiPatch(`/logistics/shipments/${row.id}/`, payloadOf(draft));
      setNotice("تم حفظ التعديل");
      setEditingId(null);
      await reload();
    } catch (err) {
      setError(cleanError(err, "تعذّر حفظ التعديل"));
    } finally {
      setBusy(false);
    }
  };

  const remove = async (row: Row) => {
    if (!window.confirm("حذف هذه الشحنة؟ لا يمكن التراجع.")) return;
    setError(null);
    setNotice(null);
    try {
      await apiDelete(`/logistics/shipments/${row.id}/`);
      setNotice("تم حذف الشحنة");
      if (editingId === row.id) setEditingId(null);
      await reload();
    } catch (err) {
      setError(cleanError(err, "تعذّر حذف الشحنة"));
    }
  };

  return (
    <div>
      <PageHeader
        title="الشحنات"
        subtitle="شحنة = شركة مشحون لها + بلد الشحن وبلد الوصول + السعر + المنتج. البلدان من قائمة أسماء البلاد، وحالة الضريبة من كود ضريبة المنتج."
      />
      <ErrorBox message={error} />
      {notice && <div className="success-box">{notice}</div>}
      <div className="tabs" role="tablist">
        <Button plain type="button" role="tab" aria-selected={tab === "list"} className={`btn btn-sm ${tab === "list" ? "btn-primary" : "btn-outline-secondary"}`} onClick={() => setTab("list")}>
          الشحنات
        </Button>
        <Button plain type="button" role="tab" aria-selected={tab === "new"} className={`btn btn-sm ${tab === "new" ? "btn-primary" : "btn-outline-secondary"}`} onClick={() => setTab("new")}>
          شحنة جديدة
        </Button>
      </div>

      {tab === "new" && (
        <Card title="شحنة جديدة">
          <form className="form-grid" onSubmit={(e) => void submit(e)}>
            <ShipmentFields form={form} setForm={setForm} options={options} />
            <p className="muted small">الحالة الضريبية: <strong>{taxStatusOf(form, options.products)}</strong></p>
            <Button plain type="submit" className="btn btn-primary" disabled={busy || !canCreate}>{busy ? "جارٍ الحفظ…" : "حفظ الشحنة"}</Button>
          </form>
        </Card>
      )}

      {tab === "list" && (
        <Card title="قائمة الشحنات">
          <ListFilters
            search={search}
            onSearchChange={(v) => { setSearch(v); setPage(0); }}
            searchPlaceholder="ابحث بالشركة أو البلد أو المنتج…"
            count={shipments.data?.length ?? null}
            onClear={() => { setSearch(""); setPage(0); }}
          />
          <div className="form-grid">
            <Select label="فلتر الشركة المشحون لها" value={shipperFilter} onChange={(v) => { setShipperFilter(v); setPage(0); }} options={options.customers} />
            <Select label="فلتر البلد" value={cityFilter} onChange={(v) => { setCityFilter(v); setPage(0); }} options={options.cities} />
            <label>
              فلتر الحالة
              <select value={statusFilter} onChange={(e) => { setStatusFilter(e.target.value); setPage(0); }}>
                <option value="">الكل</option>
                {STATUS_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>
            </label>
          </div>
          {shipments.loading ? (
            <Loading />
          ) : (
            <>
              <div className="table-wrap">
                {/* table-layout: fixed — أعمدة بعرض واحد وصفوف متساوية،
                    وخلية التعديل (colSpan) بتاخد عرض الجدول فلا تمدّه. */}
                <table className="table" style={{ tableLayout: "fixed", width: "100%" }}>
                  <colgroup>
                    <col style={{ width: "15%" }} />
                    <col style={{ width: "9%" }} />
                    <col style={{ width: "11%" }} />
                    <col style={{ width: "12%" }} />
                    <col style={{ width: "8%" }} />
                    <col style={{ width: "13%" }} />
                    <col style={{ width: "8%" }} />
                    <col style={{ width: "9%" }} />
                    <col style={{ width: "15%" }} />
                  </colgroup>
                  <thead>
                    <tr>
                      <th>الشركة المشحون لها</th>
                      <th>من ← إلى</th>
                      <th>السعر</th>
                      <th>المنتج</th>
                      <th>الضريبة</th>
                      <th>تاريخ الشحنة</th>
                      <th>الوزن</th>
                      <th>الحالة</th>
                      <th>إجراءات</th>
                    </tr>
                  </thead>
                  <tbody>
                    {visible.map((row) => {
                      const editing = editingId === row.id;
                      if (editing) {
                        // تعديل داخل الصف: كل خلية تحمل حقلها بعرض العمود نفسه،
                        // وعناوين الأعمدة فوق الجدول تكفي بدل تسمية مكرّرة في كل خلية.
                        const box = { width: "100%", minWidth: 0, boxSizing: "border-box" as const };
                        return (
                          <tr key={row.id} className="row-editing">
                            <td style={{ padding: "0.4rem" }}>
                              <select aria-label="الشركة المشحون لها" style={box} value={draft.customer} onChange={(e) => setDraft({ ...draft, customer: e.target.value })}>
                                <option value="">اختر…</option>
                                {options.customers.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
                              </select>
                            </td>
                            <td style={{ padding: "0.4rem" }}>
                              <select aria-label="من (بلد)" style={box} value={draft.from_city} onChange={(e) => setDraft({ ...draft, from_city: e.target.value })}>
                                <option value="">من…</option>
                                {options.cities.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
                              </select>
                              <select aria-label="إلى (بلد)" style={{ ...box, marginTop: "0.25rem" }} value={draft.to_city} onChange={(e) => setDraft({ ...draft, to_city: e.target.value })}>
                                <option value="">إلى…</option>
                                {options.cities.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
                              </select>
                            </td>
                            <td style={{ padding: "0.4rem" }}>
                              <input aria-label="السعر" type="number" style={box} value={draft.price} onChange={(e) => setDraft({ ...draft, price: e.target.value })} />
                            </td>
                            <td style={{ padding: "0.4rem" }}>
                              <select aria-label="المنتج (صنف مسجل)" style={box} value={draft.product} onChange={(e) => setDraft({ ...draft, product: e.target.value, product_name: "" })}>
                                <option value="">اختر…</option>
                                {options.products.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
                              </select>
                              {!draft.product && (
                                <input aria-label="أو اسم المنتج" style={{ ...box, marginTop: "0.25rem" }} value={draft.product_name} onChange={(e) => setDraft({ ...draft, product_name: e.target.value })} />
                              )}
                            </td>
                            <td className="muted small" style={{ padding: "0.4rem" }}>{taxStatusOf(draft, options.products)}</td>
                            <td style={{ padding: "0.4rem" }}>
                              <DateInput value={draft.shipment_date} onChange={(v) => setDraft({ ...draft, shipment_date: v })} />
                            </td>
                            <td style={{ padding: "0.4rem" }}>
                              <input aria-label="الوزن (كجم)" type="number" style={box} value={draft.weight} onChange={(e) => setDraft({ ...draft, weight: e.target.value })} />
                            </td>
                            <td style={{ padding: "0.4rem" }}>
                              <select aria-label="الحالة" style={box} value={draft.status} onChange={(e) => setDraft({ ...draft, status: e.target.value })}>
                                {STATUS_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                              </select>
                            </td>
                            <td style={{ padding: "0.4rem" }}>
                              <div style={{ display: "flex", flexDirection: "column", gap: "0.25rem" }}>
                                <Button plain type="button" className="btn btn-sm btn-primary" disabled={busy || !canEdit} onClick={() => void saveRow(row)}>حفظ التعديل</Button>
                                <Button plain type="button" className="btn btn-sm btn-outline-secondary" disabled={busy} onClick={() => setEditingId(null)}>إلغاء</Button>
                              </div>
                            </td>
                          </tr>
                        );
                      }
                      return (
                        <tr key={row.id}>
                          <td><strong>{row.customer_name || "—"}</strong></td>
                          <td>{(row.from_city_name || row.origin) || "—"} ← {(row.to_city_name || row.destination) || "—"}</td>
                          <td>{money(row.price)}</td>
                          <td>{row.product_name || "—"}</td>
                          <td>{row.tax_status_display ?? "معفى"}</td>
                          <td>{row.shipment_date ? fmtDateDMY(row.shipment_date) : "—"}</td>
                          <td>{money(row.weight)}</td>
                          <td>{statusLabel(String(row.status ?? ""))}</td>
                          <td className="nowrap">
                            {canEdit && <Button plain type="button" className="btn btn-sm btn-outline-primary" onClick={() => startEdit(row)}>تعديل</Button>}{" "}
                            {canDelete && <Button plain type="button" className="btn btn-sm btn-outline-danger" onClick={() => void remove(row)}>حذف</Button>}
                          </td>
                        </tr>
                      );
                    })}
                    {visible.length === 0 && (
                      <tr>
                        <td colSpan={9} className="muted">
                          {filtered.length === 0 && (shipments.data ?? []).length > 0
                            ? "لا توجد شحنة تطابق البحث/الفلاتر."
                            : "لا توجد شحنات بعد — أضف أول شحنة من تبويب «شحنة جديدة»."}
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
              <div className="pager">
                <Button plain type="button" className="btn btn-sm btn-outline-secondary" disabled={current === 0} onClick={() => setPage(current - 1)}>
                  السابق
                </Button>
                <span className="muted small">
                  {filtered.length === 0
                    ? "لا صفوف"
                    : `${current * PAGE_SIZE + 1}–${Math.min((current + 1) * PAGE_SIZE, filtered.length)} من ${filtered.length}`}
                  {" · "}
                  صفحة {current + 1} من {pages}
                </span>
                <Button plain type="button" className="btn btn-sm btn-outline-secondary" disabled={current >= pages - 1} onClick={() => setPage(current + 1)}>
                  التالي
                </Button>
              </div>
            </>
          )}
        </Card>
      )}
    </div>
  );
}
