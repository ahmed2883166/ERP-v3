import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiDelete,
  apiDownloadFrom,
  apiGet,
  apiPatch,
  apiPost,
  apiUploadForm,
  companyIdOf,
  fmtMoney,
  type Branch,
  type Employee,
  type Partner,
  type TreasuryAccount,
} from "../../api";
import { useAuth } from "../../auth";
import { fmtDateDMY } from "../../dates";
import { docNumber } from "../../labels";
import { DocumentChatter } from "../../components/DocumentChatter";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { AttachmentsCard } from "../../components/Attachments";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import { SearchSelect } from "../../components/SearchSelect";
import { Card, CreatePermissionNotice, ErrorBox, Loading, PageHeader, StatusBadge, useLoad, type BadgeTone, CreateLink } from "../../components/ui";
import { Button } from "../../components/Button";
import { SectionTabPanel, SectionTabs } from "../../components/SectionTabs";
import { usePermissions } from "../../permissions";
import { todayISO } from "../../dates";
import { PrintDocumentButton } from "../../components/PrintDocumentButton";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { TableEmpty } from "../../components/TableEmpty";
import { resolveDefaultBranch } from "../../hooks/useDefaultBranch";
import { TablePrintPreview } from "../../components/TablePrint";

type Row = Record<string, any>;
const today = () => todayISO();
// حالات المركبة كما في Vehicle.Status بالخادم — تُعرض بالعربي لا بالكود.
const VEHICLE_STATUS_LABELS: Record<string, string> = { ACTIVE: "نشطة", MAINTENANCE: "في الصيانة", INACTIVE: "متوقفة" };
const money = (v: unknown) => fmtMoney(v as number | string | null | undefined);
const asList = (v: unknown): Employee[] => (Array.isArray(v) ? (v as Employee[]) : ((v as { results: Employee[] }).results ?? []));
const tone = (status: string): BadgeTone =>
  status === "SETTLED" || status === "DELIVERED" || status === "APPROVED" ? "green" :
  status === "INVOICED" || status === "IN_TRANSIT" || status === "POSTED" ? "blue" :
  status === "CANCELLED" || status === "REJECTED" ? "red" :
  status === "CONFIRMED" || status === "PARTIAL" ? "amber" : "grey";
// المطالبة تُعكس بعد الاعتماد فقط: المسودة والمرفوضة والمعكوسة بلا قيد لعكسه.
const CLAIM_REVERSIBLE = ["APPROVED", "PARTIAL", "SETTLED"];

/** زر العكس: يُعطّل برسالة توضيحية عندما يكون المستند مخصومًا في تسوية (لا يُعكس إلا بعد عكسها). */
function ReverseButton({ disabledReason, onClick }: { disabledReason?: string; onClick: () => void }) {
  return <Button plain type="button" className="btn btn-sm btn-outline-danger" disabled={Boolean(disabledReason)} title={disabledReason} onClick={onClick}>عكس</Button>;
}

/** نافذة تأكيد العكس — بنفس تنسيق erp-modal المستخدم في اعتماد الجرد وطباعة المستندات. */
function ReverseDialog({ id, title, summary, effects, confirmLabel, busy, error, onConfirm, onCancel }: {
  id: string; title: string; summary: string; effects: string[]; confirmLabel: string;
  busy: boolean; error: string | null; onConfirm: () => void; onCancel: () => void;
}) {
  return <div className="erp-modal-backdrop" onClick={() => !busy && onCancel()}>
    <div className="erp-modal" role="dialog" aria-modal="true" aria-labelledby={id} onClick={(e) => e.stopPropagation()}>
      <div className="erp-modal-head"><div><h2 id={id}>{title}</h2><p className="muted small">{summary}</p></div></div>
      <div className="form-col">
        <p className="small"><strong>ما سيترتب على العكس:</strong></p>
        <ul className="muted small">{effects.map((line) => <li key={line}>{line}</li>)}</ul>
        <ErrorBox message={error} />
        <div className="erp-modal-actions">
          <Button plain className="btn btn-danger" type="button" disabled={busy} onClick={onConfirm}>{busy ? "جارٍ العكس…" : confirmLabel}</Button>
          <Button plain className="btn" type="button" disabled={busy} onClick={onCancel}>إلغاء</Button>
        </div>
      </div>
    </div>
  </div>;
}

function useCommon() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const customers = useLoad<Partner[]>(() => apiGet(`/partners/customers/?company=${companyId ?? 0}`), [companyId]);
  const suppliers = useLoad<Partner[]>(() => apiGet(`/partners/suppliers/?company=${companyId ?? 0}`), [companyId]);
  const branches = useLoad<Branch[]>(() => apiGet(`/core/branches/?company=${companyId ?? 0}`), [companyId]);
  const employees = useLoad<Employee[]>(() => apiGet(`/hr/employees/?company=${companyId ?? 0}`).then(asList), [companyId]);
  const treasury = useLoad<TreasuryAccount[]>(() => apiGet(`/treasury/accounts/?company=${companyId ?? 0}`), [companyId]);
  const vehicles = useLoad<Row[]>(() => apiGet(`/logistics/vehicles/?company=${companyId ?? 0}`), [companyId]);
  const drivers = useLoad<Row[]>(() => apiGet(`/logistics/drivers/?company=${companyId ?? 0}`), [companyId]);
  // أسماء البلاد: مصدر «من/إلى» في أسعار الخطوط (وفي الشحنة الجديدة).
  const cities = useLoad<Row[]>(() => apiGet(`/logistics/cities/?company=${companyId ?? 0}`), [companyId]);
  return { companyId, customers, suppliers, branches, employees, treasury, vehicles, drivers, cities };
}

function Select({ label, value, onChange, options, required }: { label: string; value: string; onChange: (v: string) => void; options: { id: number | string; name: string }[]; required?: boolean }) {
  return <label>{label}<select required={required} value={value} onChange={(e) => onChange(e.target.value)}><option value="">اختر…</option>{options.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></label>;
}
function Field({ label, value, onChange, type = "text", required, step, min }: { label: string; value: string; onChange: (v: string) => void; type?: string; required?: boolean; step?: string; min?: string }) {
  return <label>{label}<input required={required} type={type} step={step} min={min} value={value} onChange={(e) => onChange(e.target.value)} /></label>;
}
function DateField({ label, value, onChange, required }: { label: string; value: string; onChange: (v: string) => void; required?: boolean }) {
  return <label>{label}<DateInput value={value} onChange={onChange} required={required} /></label>;
}

// بنود إضافات/خصومات فاتورة النقل لكل شركة مشحون لها
const asRows = (v: unknown): Row[] => (Array.isArray(v) ? (v as Row[]) : (((v as { results?: Row[] } | null)?.results) ?? []));
const bySortOrder = (rows: Row[]) => [...rows].sort((a, b) => (Number(a.sort_order ?? 0) - Number(b.sort_order ?? 0)) || (Number(a.id) - Number(b.id)));
const adjKindLabel = (kind: string) => (kind === "DEDUCTION" ? "خصم" : "إضافة");
const adjValueLabel = (item: Row) => (item.calc_type === "PERCENT" ? `نسبة ${money(item.value)}%` : `مبلغ ثابت ${money(item.value)}`);

const EMPTY_ROWS: Row[] = [];
/** customer: "" = كل الشركات، null = لا تحميل (لا شركة مختارة بعد). */
function useAdjustmentItems(companyId: number | null, customer: string | number | null) {
  const [items, setItems] = useState<Row[]>(EMPTY_ROWS);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [nonce, setNonce] = useState(0);
  const skip = !companyId || customer === null;
  useEffect(() => {
    if (skip) return;
    let alive = true; setLoading(true);
    const q = `company=${companyId}${customer !== "" ? `&customer=${customer}` : ""}`;
    apiGet(`/logistics/invoice-adjustment-items/?${q}`)
      .then((v) => { if (alive) { setItems(bySortOrder(asRows(v))); setError(null); } })
      .catch((e: unknown) => { if (alive) setError(e instanceof Error ? e.message : "تعذّر تحميل بنود الإضافات والخصومات"); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [companyId, customer, nonce, skip]);
  return { items: skip ? EMPTY_ROWS : items, loading: !skip && loading, error: skip ? null : error, reload: () => setNonce((n) => n + 1) };
}

function InvoiceAdjustmentItemsCard({ companyId, customers }: { companyId: number | null; customers: Partner[] }) {
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("logistics:create");
  const canEdit = hasPerm("logistics:edit");
  const canDelete = hasPerm("logistics:delete");
  const [customerFilter, setCustomerFilter] = useState("");
  const adj = useAdjustmentItems(companyId, customerFilter);
  const accounts = useLoad<Row[]>(() => apiGet(`/accounting/accounts/?company=${companyId ?? 0}`).then(asRows), [companyId]);
  const blank: Row = { customer: "", name: "", kind: "ADDITION", calc_type: "FIXED", value: "", account: "", tax_rate: "0", apply_by_default: true, is_active: true, sort_order: "0" };
  const [form, setForm] = useState<Row>(blank);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const run = async (fn: () => Promise<unknown>, msg: string) => {
    setError(null); setNotice(null);
    try { await fn(); setNotice(msg); adj.reload(); }
    catch (e) { setError(e instanceof Error ? e.message : "تعذّر تنفيذ العملية"); }
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (editingId ? !canEdit : !canCreate) return;
    const payload = {
      company: companyId, customer: Number(form.customer), name: String(form.name).trim(),
      kind: form.kind, calc_type: form.calc_type, value: form.value,
      account: form.account ? Number(form.account) : null,
      tax_rate: form.tax_rate === "" ? "0" : form.tax_rate,
      apply_by_default: Boolean(form.apply_by_default), is_active: Boolean(form.is_active),
      sort_order: Number(form.sort_order || 0),
    };
    void run(async () => {
      if (editingId) await apiPatch(`/logistics/invoice-adjustment-items/${editingId}/`, payload);
      else await apiPost("/logistics/invoice-adjustment-items/", payload);
      setEditingId(null); setForm({ ...blank, customer: customerFilter });
    }, editingId ? "تم حفظ تعديل البند" : "تمت إضافة البند");
  };
  const startEdit = (item: Row) => {
    setEditingId(item.id); setError(null); setNotice(null);
    setForm({
      customer: String(item.customer ?? ""), name: item.name ?? "", kind: item.kind ?? "ADDITION",
      calc_type: item.calc_type ?? "FIXED", value: String(item.value ?? ""), account: item.account ? String(item.account) : "",
      tax_rate: String(item.tax_rate ?? "0"), apply_by_default: Boolean(item.apply_by_default),
      is_active: item.is_active !== false, sort_order: String(item.sort_order ?? "0"),
    });
  };
  return <Card title="بنود إضافات وخصومات فاتورة كل شركة">
    <p>بنود خاصة بكل شركة مشحون لها تظهر عند فوترة بوالصها (إضافة أو خصم، بمبلغ ثابت أو نسبة)، ولكل بند حسابه المقابل في دليل الحسابات. البند «الافتراضي» يُختار تلقائيًا عند الفوترة ويمكن إلغاء اختياره أو تعديل مبلغه قبل إنشاء الفاتورة.</p>
    <ErrorBox message={error ?? adj.error ?? accounts.error} />{notice && <div className="success-box">{notice}</div>}
    <div className="form-grid">
      <Select label="عرض بنود شركة" value={customerFilter} onChange={(v) => { setCustomerFilter(v); if (!editingId) setForm({ ...form, customer: v }); }} options={customers} />
    </div>
    {adj.loading ? <Loading /> : adj.items.length === 0
      ? <p>{customerFilter ? "لا بنود إضافات أو خصومات لهذه الشركة بعد — يمكن إضافتها من حساب لديه صلاحية الإنشاء." : "لا بنود بعد — اختر الشركة ويمكن إضافتها من حساب لديه صلاحية الإنشاء."}</p>
      : <div className="table-wrap"><table className="table"><thead><tr><th>الشركة</th><th>البند</th><th>النوع</th><th>الحساب</th><th>الحساب المقابل</th><th>ضريبة %</th><th>افتراضي؟</th><th>الترتيب</th><th>الحالة</th>{(canEdit || canDelete) && <th>إجراءات</th>}</tr></thead><tbody>
        {adj.items.map((item) => <tr key={item.id}>
          <td><strong>{item.customer_name || "—"}</strong></td><td>{item.name}</td>
          <td><StatusBadge tone={item.kind === "DEDUCTION" ? "red" : "green"}>{adjKindLabel(item.kind)}</StatusBadge></td>
          <td>{adjValueLabel(item)}</td><td>{item.account_name || "—"}</td><td className="num">{money(item.tax_rate)}</td>
          <td>{item.apply_by_default ? "يُطبق تلقائيًا" : "اختياري"}</td><td>{item.sort_order ?? 0}</td>
          <td><StatusBadge tone={item.is_active !== false ? "green" : "grey"}>{item.is_active !== false ? "نشط" : "موقوف"}</StatusBadge></td>
          {(canEdit || canDelete) && <td style={{ whiteSpace: "nowrap" }}>
            {canEdit && <><Button plain type="button" className="btn btn-sm btn-outline-primary" onClick={() => startEdit(item)}>تعديل</Button>{" "}
            <Button plain type="button" className="btn btn-sm btn-outline-secondary" onClick={() => void run(() => apiPatch(`/logistics/invoice-adjustment-items/${item.id}/`, { is_active: item.is_active === false }), item.is_active === false ? "تم تفعيل البند" : "تم إيقاف البند")}>{item.is_active === false ? "تفعيل" : "إيقاف"}</Button></>}{" "}
            {canDelete && <Button plain type="button" className="btn btn-sm btn-outline-danger" onClick={() => { if (window.confirm(`حذف بند «${item.name}» نهائيًا؟`)) void run(() => apiDelete(`/logistics/invoice-adjustment-items/${item.id}/`), "تم حذف البند"); }}>حذف</Button>}
          </td>}</tr>)}
      </tbody></table></div>}
    {(editingId ? canEdit : canCreate) && <>
    <h3>{editingId ? "تعديل بند" : "بند جديد"}</h3>
    <form onSubmit={submit} className="form-grid">
      <Select label="الشركة المشحون لها" required value={form.customer} onChange={(v) => setForm({ ...form, customer: v })} options={customers} />
      <Field label="اسم البند" required value={form.name} onChange={(v) => setForm({ ...form, name: v })} />
      <label>النوع<select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}><option value="ADDITION">إضافة على الفاتورة</option><option value="DEDUCTION">خصم من الفاتورة</option></select></label>
      <label>طريقة الحساب<select value={form.calc_type} onChange={(e) => setForm({ ...form, calc_type: e.target.value })}><option value="FIXED">مبلغ ثابت</option><option value="PERCENT">نسبة %</option></select></label>
      <Field label={form.calc_type === "PERCENT" ? "النسبة %" : "المبلغ الثابت"} required type="number" step="any" min="0" value={form.value} onChange={(v) => setForm({ ...form, value: v })} />
      <Select label="الحساب المقابل" required value={form.account} onChange={(v) => setForm({ ...form, account: v })} options={(accounts.data ?? []).filter((a) => a.is_active !== false).map((a) => ({ id: a.id, name: a.code ? `${a.code} — ${a.name_ar ?? a.name ?? ""}` : (a.name_ar ?? a.name ?? "") }))} />
      <Field label="ضريبة البند %" type="number" step="any" min="0" value={form.tax_rate} onChange={(v) => setForm({ ...form, tax_rate: v })} />
      <Field label="ترتيب العرض" type="number" step="1" value={form.sort_order} onChange={(v) => setForm({ ...form, sort_order: v })} />
      <label><input type="checkbox" checked={Boolean(form.apply_by_default)} onChange={(e) => setForm({ ...form, apply_by_default: e.target.checked })} /> يُطبق تلقائيًا عند فوترة بوالص هذه الشركة</label>
      <label><input type="checkbox" checked={Boolean(form.is_active)} onChange={(e) => setForm({ ...form, is_active: e.target.checked })} /> نشط</label>
      <Button plain type="submit" className="btn btn-primary">{editingId ? "حفظ التعديل" : "إضافة البند"}</Button>
      {editingId && <Button plain type="button" className="btn btn-outline-secondary" onClick={() => { setEditingId(null); setForm({ ...blank, customer: customerFilter }); }}>إلغاء التعديل</Button>}
    </form></>}
  </Card>;
}

/** حقول البوليصة — مشتركة بين الإنشاء وتعديل المسودة. */
function WaybillFields({ form, setForm, common }: { form: Row; setForm: (next: Row) => void; common: ReturnType<typeof useCommon> }) {
  return <>
    <Select label="الشركة المشحون لها" required value={form.shipper} onChange={(v)=>setForm({...form,shipper:v})} options={common.customers.data ?? []} />
    <SearchSelect label="صاحب العربية" required value={form.owner} onChange={(v)=>setForm({...form,owner:v,vehicle:"",driver:""})} options={(common.suppliers.data ?? []).map((o)=>({value:String(o.id),label:o.name,extra:String(o.phone ?? "")}))} emptyLabel={null} placeholder="اكتب اسم صاحب العربية أو تليفونه" />
    <Select label="الفرع" value={form.branch} onChange={(v)=>setForm({...form,branch:v})} options={common.branches.data ?? []} />
    <SearchSelect label="رقم اللوحة" value={form.vehicle} onChange={(v)=>{const veh=(common.vehicles.data ?? []).find((x)=>String(x.id)===v); setForm({...form,vehicle:v,owner:veh?String(veh.owner):form.owner,driver:""});}} options={(common.vehicles.data ?? []).filter((v)=>!form.owner || String(v.owner)===form.owner).map((v)=>({value:String(v.id),label:`${v.plate_number} — ${v.owner_name ?? ""}${v.vehicle_type ? " · " + v.vehicle_type : ""}`,extra:`${v.owner_name ?? ""} ${v.model ?? ""}`}))} emptyLabel={null} placeholder="اكتب رقم اللوحة" />
    <Select label="السائق" value={form.driver} onChange={(v)=>setForm({...form,driver:v})} options={(common.drivers.data ?? []).filter((d)=>!form.owner || String(d.owner)===form.owner).map((d)=>({id:d.id,name:d.name}))} />
    <Field label="من" required value={form.origin} onChange={(v)=>setForm({...form,origin:v})} />
    <Field label="إلى" required value={form.destination} onChange={(v)=>setForm({...form,destination:v})} />
    <DateField label="تاريخ التحميل" value={form.pickup_date} onChange={(v)=>setForm({...form,pickup_date:v})} />
    <Field label="وصف الحمولة" value={form.cargo_description} onChange={(v)=>setForm({...form,cargo_description:v})} />
    <Field label="عدد الطرود" type="number" value={form.pieces} onChange={(v)=>setForm({...form,pieces:v})} />
    <Field label="الوزن" type="number" value={form.weight} onChange={(v)=>setForm({...form,weight:v})} />
    <Field label="الحجم" type="number" value={form.volume} onChange={(v)=>setForm({...form,volume:v})} />
    <Field label="سعر الشركة (اتركه فارغًا لسعر الخط)" type="number" value={form.client_price} onChange={(v)=>setForm({...form,client_price:v})} />
    <Field label="سعر صاحب العربية" required type="number" value={form.owner_price} onChange={(v)=>setForm({...form,owner_price:v})} />
    <label>طريقة الربح<select value={form.pricing_mode} onChange={(e)=>setForm({...form,pricing_mode:e.target.value})}><option value="SPREAD">فرق سعر</option><option value="COMMISSION">عمولة %</option></select></label>
    <Field label="نسبة العمولة %" type="number" value={form.commission_rate} onChange={(v)=>setForm({...form,commission_rate:v})} />
    <Field label="ضريبة الفاتورة %" type="number" value={form.tax_rate} onChange={(v)=>setForm({...form,tax_rate:v})} />
  </>;
}

export function WaybillsPage() {
  const common = useCommon();
  const { hasPerm } = usePermissions();
  // شاشتان: /logistics/waybills القائمة، /logistics/waybills/new الفورم.
  const canPost = hasPerm("logistics:post");
  const canCreate = hasPerm("logistics:create");
  const canEdit = hasPerm("logistics:edit");
  const canDelete = hasPerm("logistics:delete");
  const isNew = Boolean(useMatch("/logistics/waybills/new"));
  const navigate = useNavigate();
  const [search, setSearch] = useState(""); const debounced = useDebouncedValue(search);
  const [status, setStatus] = useState(""); const [dateFrom, setDateFrom] = useState(""); const [dateTo, setDateTo] = useState("");
  const [shipperFilter, setShipperFilter] = useState(""); const [delegateFilter, setDelegateFilter] = useState(""); const [ownerFilter, setOwnerFilter] = useState("");
  const [selected, setSelected] = useState<Row | null>(null);
  // إضافة بوليصة مفتوحة لقائمة مرفقاتها (logistics.waybillextracharge).
  const [attachAddition, setAttachAddition] = useState<Row | null>(null);
  const [editWaybill, setEditWaybill] = useState(false);
  // أقسام البوليصة بالشكل الموحّد (بند التابات): رئيسية · إضافات · سجل.
  const [waybillTab, setWaybillTab] = useState<"main" | "extras" | "log">("main");
  const [deliverTreasury, setDeliverTreasury] = useState("");
  const [invoiceIds, setInvoiceIds] = useState<number[]>([]);
  const [invoiceAdjState, setInvoiceAdjState] = useState<{ src: Row[]; map: Record<number, { checked: boolean; amount: string }> }>({ src: EMPTY_ROWS, map: {} });
  const [error, setError] = useState<string | null>(null); const [notice, setNotice] = useState<string | null>(null);
  const [form, setForm] = useState<Row>({ branch: resolveDefaultBranch(), shipper: "", owner: "", vehicle: "", driver: "", origin: "", destination: "", pickup_date: today(), cargo_description: "", pieces: "", weight: "", volume: "", client_price: "", owner_price: "", pricing_mode: "SPREAD", commission_rate: "0", tax_rate: "0", notes: "" });
  const [addition, setAddition] = useState<Row>({ kind: "ROAD_SCALE", description: "ميزان طريق", amount: "", bearer: "CLIENT", charge_date: today(), paid_by: "DRIVER", reimburse_to: "OWNER_DRIVER", notes: "" });
  const [receipt, setReceipt] = useState<File | null>(null);
  const query = useMemo(() => {
    const q = new URLSearchParams({ company: String(common.companyId ?? 0) });
    if (debounced) q.set("search", debounced); if (status) q.set("status", status);
    if (dateFrom) q.set("date_from", dateFrom); if (dateTo) q.set("date_to", dateTo);
    if (shipperFilter) q.set("shipper", shipperFilter); if (delegateFilter) q.set("delegate", delegateFilter); if (ownerFilter) q.set("owner", ownerFilter);
    return q.toString();
  }, [common.companyId, debounced, status, dateFrom, dateTo, shipperFilter, delegateFilter, ownerFilter]);
  const list = useLoad<Row[]>(() => apiGet(`/logistics/waybills/?${query}`), [query]);
  // بنود إضافات/خصومات شركة البوالص المختارة للفوترة
  const selectedWaybills = (list.data ?? []).filter((w) => invoiceIds.includes(w.id));
  const invoiceShipperIds = [...new Set(selectedWaybills.map((w) => w.shipper).filter(Boolean))];
  const invoiceShipper = invoiceShipperIds.length === 1 ? invoiceShipperIds[0] : null;
  const allSelectedVisible = selectedWaybills.length === invoiceIds.length;
  const adj = useAdjustmentItems(common.companyId, invoiceShipper);
  const adjItems = adj.items.filter((i) => i.is_active !== false);
  // عند تغيّر بنود الشركة تُعاد الاختيارات للافتراضية (apply_by_default) بمبالغ فارغة = تلقائي
  if (invoiceAdjState.src !== adj.items) {
    setInvoiceAdjState({ src: adj.items, map: Object.fromEntries(adjItems.map((i) => [i.id, { checked: Boolean(i.apply_by_default), amount: "" }])) });
  }
  const invoiceAdj = invoiceAdjState.map;
  const setInvoiceAdj = (map: Record<number, { checked: boolean; amount: string }>) => setInvoiceAdjState({ src: adj.items, map });
  const reload = async (id?: number) => {
    const rows = await apiGet<Row[]>(`/logistics/waybills/?${query}`); list.setData(rows);
    if (id) setSelected(rows.find((r) => r.id === id) ?? null);
  };
  const act = async (fn: () => Promise<unknown>, msg: string, id?: number) => {
    setError(null); setNotice(null);
    try { await fn(); setNotice(msg); await reload(id); }
    catch (e) { setError(e instanceof Error ? e.message : "تعذّر تنفيذ العملية"); }
  };
  const buildWaybillPayload = (source: Row) => {
    // الحقول الرقمية الفارغة تُرسل null لا "": ترك الطرود/الوزن/الحجم فارغًا
    // كان يرسل "" لحقل Decimal فيرفضه الخادم ولا تُنشأ البوليصة إطلاقًا.
    const num = (v: unknown) => (String(v ?? "").trim() === "" ? null : Number(v));
    return {
      ...source,
      branch: source.branch ? Number(source.branch) : null,
      shipper: Number(source.shipper),
      owner: Number(source.owner),
      vehicle: source.vehicle ? Number(source.vehicle) : null,
      driver: source.driver ? Number(source.driver) : null,
      pickup_date: source.pickup_date || null,
      cargo_description: source.cargo_description || "",
      notes: source.notes || "",
      pieces: num(source.pieces),
      weight: num(source.weight),
      volume: num(source.volume),
      client_price: num(source.client_price),
      owner_price: num(source.owner_price),
      commission_rate: num(source.commission_rate) ?? 0,
      tax_rate: num(source.tax_rate) ?? 0,
    };
  };
  const create = (e: FormEvent) => { e.preventDefault(); if (!canCreate) return; void act(async () => {
    const created = await apiPost<Row>("/logistics/waybills/", buildWaybillPayload(form)); setSelected(created);
    navigate("/logistics/waybills");
  }, "تم إنشاء البوليصة"); };
  // تعديل بوليصة مسودة: كان الطريق الوحيد للإصلاح هو الإلغاء وإعادة الإنشاء.
  const startWaybillEdit = () => {
    if (!selected) return;
    setForm({
      branch: selected.branch ? String(selected.branch) : "",
      shipper: String(selected.shipper ?? ""),
      owner: String(selected.owner ?? ""),
      vehicle: selected.vehicle ? String(selected.vehicle) : "",
      driver: selected.driver ? String(selected.driver) : "",
      origin: selected.origin ?? "",
      destination: selected.destination ?? "",
      pickup_date: selected.pickup_date ?? today(),
      cargo_description: selected.cargo_description ?? "",
      pieces: selected.pieces ?? "",
      weight: selected.weight ?? "",
      volume: selected.volume ?? "",
      client_price: selected.client_price ?? "",
      owner_price: selected.owner_price ?? "",
      pricing_mode: selected.pricing_mode ?? "SPREAD",
      commission_rate: selected.commission_rate ?? "0",
      tax_rate: selected.tax_rate ?? "0",
      notes: selected.notes ?? "",
    });
    setEditWaybill(true);
  };
  const saveWaybillEdit = (e: FormEvent) => {
    e.preventDefault();
    if (!selected || !canEdit) return;
    void act(async () => {
      await apiPatch(`/logistics/waybills/${selected.id}/`, buildWaybillPayload(form));
      setEditWaybill(false);
    }, "تم حفظ تعديل البوليصة", selected.id);
  };
  const addAddition = (e: FormEvent) => { e.preventDefault(); if (!selected || !canCreate) return; void act(async () => {
    const payload = { ...addition, waybill: selected.id, reimburse_to: addition.bearer === "OWNER" ? "NONE" : "OWNER_DRIVER" };
    if (receipt) {
      const data = new FormData(); Object.entries(payload).forEach(([k, v]) => data.append(k, String(v ?? ""))); data.append("receipt", receipt);
      await apiUploadForm("/logistics/waybill-additions/", data);
    } else await apiPost("/logistics/waybill-additions/", payload);
    setReceipt(null);
  }, "تمت إضافة البند إلى «إضافات» وجمعه في الإجمالي", selected.id); };
  const createInvoice = () => {
    if (!canPost) return;
    // مبلغ معدّل فارغ = يُحسب تلقائيًا؛ قائمة فارغة = بلا أي بنود (لا الافتراضية)
    const adjustments = adjItems
      .filter((i) => invoiceAdj[i.id]?.checked)
      .map((i) => {
        const amount = (invoiceAdj[i.id]?.amount ?? "").trim();
        return amount ? { item: i.id, amount } : { item: i.id };
      });
    if (adjustments.some((a) => "amount" in a && (Number.isNaN(Number(a.amount)) || Number(a.amount) < 0))) {
      setError("مبلغ البند المعدّل يجب أن يكون رقمًا موجبًا، أو اتركه فارغًا ليُحسب تلقائيًا"); return;
    }
    if (!window.confirm(`إنشاء فاتورة مسودة من ${invoiceIds.length} بوليصة؟`)) return;
    void act(async () => {
      // إن تعذّر عرض بنود الشركة (بوالص خارج القائمة الحالية) لا نرسل adjustments فتُطبق الافتراضية
      const payload: Row = { waybill_ids: invoiceIds, invoice_date: today() };
      if (invoiceShipper && allSelectedVisible) payload.adjustments = adjustments;
      const invoice = await apiPost<Row>("/logistics/waybills/create-invoice/", payload);
      setNotice(`تم إنشاء فاتورة مسودة ${invoice.number ?? ""} بإجمالي ${money(invoice.total)}`); setInvoiceIds([]); setInvoiceAdj({});
    }, "تم إنشاء فاتورة الشركة");
  };
  // مصروفات دفعتها الشركة عن صاحب العربية: التسليم يخرجها من الخزينة فعلًا،
  // فيلزم اختيار الخزينة بدل فتح التزام لا يُقفل بعد التسوية (LG-04).
  const ownerExtrasPaidByUs = ((selected?.additions ?? selected?.extra_charges ?? []) as Row[]).filter(
    (a) => a.bearer === "OWNER" && a.paid_by === "USER",
  );
  const statuses = [["DRAFT","مسودة"],["CONFIRMED","مؤكدة"],["IN_TRANSIT","في الطريق"],["DELIVERED","مسلمة"],["INVOICED","مفوترة"],["SETTLED","مسوّاة"],["CANCELLED","ملغاة"]].map(([value,label])=>({value,label}));
  return <div>
    <PageHeader title={isNew ? "بوليصة جديدة" : "البوالص"} subtitle={
      isNew
        ? canCreate
          ? "املأ البيانات وأنشئ البوليصة — ترجع للقائمة تلقائيًا"
          : undefined
        : "اسم الشركة المشحون لها ظاهر بوضوح في كل بوليصة حتى لا تختلط بوالص الشركات."
    } />
    {isNew && canCreate && <div style={{marginBottom:"0.75rem"}}><Link className="btn btn-outline-secondary" to="/logistics/waybills">← رجوع للقائمة</Link></div>}
    <ErrorBox message={error} />{notice && <div className="success-box">{notice}</div>}
    {isNew && !canCreate && <CreatePermissionNotice subject="بوليصة" permission="logistics:create" returnTo="/logistics/waybills" />}
    {isNew && canCreate && <Card title="بيانات البوليصة">
      <form onSubmit={create} className="form-grid">
        <WaybillFields form={form} setForm={setForm} common={common} />
        <Button plain type="submit" className="btn btn-primary" disabled={!canCreate}>إنشاء بوليصة</Button>
        <Link className="btn btn-outline-secondary" to="/logistics/waybills">رجوع للقائمة</Link>
      </form>
    </Card>}
    {!isNew && <>
    <Card title="قائمة البوالص">
      <div style={{marginBottom:"0.75rem"}}><CreateLink className="btn btn-primary" to="/logistics/waybills/new">+ بوليصة جديدة</CreateLink></div>
      <ListFilters search={search} onSearchChange={setSearch} searchPlaceholder="ابحث برقم البوليصة أو الشركة أو الخط…" statusOptions={statuses} status={status} onStatusChange={setStatus} showDates dateFrom={dateFrom} dateTo={dateTo} onDateFromChange={setDateFrom} onDateToChange={setDateTo} count={list.data?.length ?? null} onClear={()=>{setSearch("");setStatus("");setDateFrom("");setDateTo("");setShipperFilter("");setDelegateFilter("");setOwnerFilter("");}} />
      <div className="form-grid">
        <Select label="فلتر الشركة" value={shipperFilter} onChange={setShipperFilter} options={common.customers.data ?? []} />
        <Select label="فلتر المندوب" value={delegateFilter} onChange={setDelegateFilter} options={(common.employees.data ?? []).map((e)=>({id:e.id,name:e.full_name_ar}))} />
        <Select label="فلتر صاحب العربية" value={ownerFilter} onChange={setOwnerFilter} options={common.suppliers.data ?? []} />
      </div>
      {invoiceIds.length > 0 && <div>
        <h3>فوترة {invoiceIds.length} بوليصة{selectedWaybills[0]?.shipper_name ? ` — ${selectedWaybills[0].shipper_name}` : ""}</h3>
        {invoiceShipperIds.length > 1
          ? <div className="error-box">البوالص المختارة لأكثر من شركة — لا تخلط بوالص الشركات في فاتورة واحدة؛ اختر بوالص شركة واحدة فقط.</div>
          : !allSelectedVisible
            ? <p>بعض البوالص المختارة خارج القائمة المعروضة حاليًا، فستُطبق بنود الإضافات والخصومات الافتراضية لشركتها تلقائيًا.</p>
            : adj.loading ? <Loading />
            : adj.error ? <div><ErrorBox message={adj.error} /><Button plain type="button" className="btn btn-sm btn-outline-primary" onClick={adj.reload}>إعادة تحميل البنود</Button></div>
            : adjItems.length === 0
              ? <p>لا بنود إضافات أو خصومات معرّفة لهذه الشركة (تُعرّف من صفحة أسعار خطوط السير وبيانات الشركات).</p>
              : <>
                <p>بنود إضافات وخصومات هذه الشركة: اختر ما يُطبق على الفاتورة، واترك مبلغ البند فارغًا ليُحسب تلقائيًا أو اكتب مبلغًا معدّلًا. إلغاء اختيار الكل يعني فاتورة بلا أي بنود.</p>
                <div className="table-wrap"><table className="table"><thead><tr><th>يُطبق؟</th><th>البند</th><th>النوع</th><th>الحساب</th><th>الحساب المقابل</th><th>ضريبة %</th><th>المبلغ المعدّل (فارغ = تلقائي)</th></tr></thead><tbody>
              {adjItems.length === 0 && (
                <TableEmpty colSpan={7} text="لا توجد بيانات بعد." />
              )}
                  {adjItems.map((item) => {
                    const sel = invoiceAdj[item.id] ?? { checked: false, amount: "" };
                    return <tr key={item.id}>
                      <td><input type="checkbox" checked={sel.checked} onChange={(e) => setInvoiceAdj({ ...invoiceAdj, [item.id]: { ...sel, checked: e.target.checked } })} /></td>
                      <td>{item.name}{item.apply_by_default ? " (افتراضي)" : ""}</td>
                      <td><StatusBadge tone={item.kind === "DEDUCTION" ? "red" : "green"}>{adjKindLabel(item.kind)}</StatusBadge></td>
                      <td>{adjValueLabel(item)}</td><td>{item.account_name || "—"}</td><td className="num">{money(item.tax_rate)}</td>
                      <td><input type="number" step="any" min="0" disabled={!sel.checked} placeholder={item.calc_type === "PERCENT" ? "تلقائي (نسبة)" : `تلقائي (${money(item.value)})`} value={sel.amount} onChange={(e) => setInvoiceAdj({ ...invoiceAdj, [item.id]: { ...sel, amount: e.target.value } })} /></td>
                    </tr>;
                  })}
                </tbody></table></div>
              </>}
        <Button plain type="button" className="btn btn-primary" disabled={!canPost || invoiceShipperIds.length > 1 || (allSelectedVisible && (adj.loading || Boolean(adj.error)))} onClick={createInvoice}>فوترة البوالص المختارة لشركة واحدة ({invoiceIds.length})</Button>
      </div>}
      {list.loading ? <Loading /> : <div className="table-wrap"><table className="table"><thead><tr>{canPost && <th>فوترة</th>}<th>البوليصة</th><th>الشركة المشحون لها</th><th>الخط</th><th className="num">الإجمالي</th><th>الحالة</th><th>إجراءات</th></tr></thead><tbody>
              {(list.data ?? []).length === 0 && (
                <TableEmpty colSpan={canPost ? 7 : 6} text="لا توجد بيانات بعد." />
              )}
        {(list.data ?? []).map((w)=><tr key={w.id}>
          {canPost && <td>{!w.sales_invoice && ["DELIVERED","SETTLED"].includes(w.status) && <input type="checkbox" checked={invoiceIds.includes(w.id)} onChange={(e)=>setInvoiceIds(e.target.checked?[...invoiceIds,w.id]:invoiceIds.filter((id)=>id!==w.id))} />}</td>}
          <td>{docNumber(w)}</td><td>{w.shipper_name}</td><td>{w.origin} ← {w.destination}</td>
          <td className="num"><strong>{money(w.grand_total)}</strong></td>
          <td><StatusBadge tone={tone(w.status)}>{w.status_display}</StatusBadge></td>
          <td><PrintDocumentButton docType="waybill" id={w.id} /> <Button plain type="button" className="btn btn-sm btn-outline-primary" onClick={()=>setSelected(w)}>فتح</Button></td></tr>)}
      </tbody></table></div>}
    </Card>
    {selected && <Card title={`بوليصة ${docNumber(selected)} — ${selected.shipper_name}`}>
      <SectionTabs
        tabs={[
          { key: "main", label: "رئيسية" },
          { key: "extras", label: "إضافات" },
          { key: "log", label: "سجل" },
        ]}
        active={waybillTab}
        onChange={setWaybillTab}
        idPrefix="waybill"
        ariaLabel="أقسام البوليصة"
      />
      <SectionTabPanel tab="main" active={waybillTab === "main"} idPrefix="waybill">
      <p><strong>الشركة:</strong> {selected.shipper_name} · <strong>المندوب:</strong> {selected.delegate_name || "—"} · <strong>صاحب العربية:</strong> {selected.owner_name} · <strong>الخط:</strong> {selected.origin} ← {selected.destination} · <strong>سعر الشركة:</strong> {money(selected.client_price)}{selected.price_overridden ? " (معدّل يدويًا)" : ""} · <strong>مجموع الإضافات:</strong> {money(selected.additions_subtotal)} · <strong>الربح:</strong> {money(selected.profit_amount)}</p>
      <p>سعر الشركة {money(selected.client_price)} · سعر صاحب العربية {money(selected.owner_price)} · {selected.pricing_mode_display} · العمولة {money(selected.commission_amount)} · الربح {money(selected.profit_amount)} · مستحق صاحب العربية قبل الخصومات {money(selected.owner_gross)}</p>
      <div style={{display:"flex",gap:".5rem",flexWrap:"wrap"}}>
        {canEdit && selected.status==="DRAFT" && <Button plain type="button" className="btn btn-sm btn-outline-primary" onClick={startWaybillEdit}>تعديل</Button>}
        {canEdit && selected.status==="DRAFT" && <Button plain type="button" className="btn btn-sm btn-primary" onClick={()=>{if(!window.confirm(`تأكيد البوليصة ${docNumber(selected)}؟ التأكيد يُغلقها ويجعلها قابلة للتحميل والتسليم.`))return;void act(()=>apiPost(`/logistics/waybills/${selected.id}/confirm/`,{}),"تم التأكيد",selected.id);}}>تأكيد</Button>}
        {canEdit && selected.status==="CONFIRMED" && <Button plain type="button" className="btn btn-sm btn-primary" onClick={()=>void act(()=>apiPost(`/logistics/waybills/${selected.id}/start-transit/`,{}),"البوليصة في الطريق",selected.id)}>بدء الرحلة</Button>}
        {canPost && selected.status==="IN_TRANSIT" && ownerExtrasPaidByUs.length>0 && <Select label="خزينة دفع المصروفات المدفوعة عن صاحب العربية" value={deliverTreasury} onChange={setDeliverTreasury} options={(common.treasury.data??[]).map((t)=>({id:t.id,name:t.name}))}/>}
        {canPost && selected.status==="IN_TRANSIT" && <Button plain type="button" className="btn btn-sm btn-success" onClick={()=>{if(ownerExtrasPaidByUs.length>0&&!deliverTreasury){setError("البوليصة فيها مصروفات دفعتها الشركة عن صاحب العربية — اختر خزينة الصرف قبل التسليم.");return;}if(!window.confirm(`تسليم البوليصة ${docNumber(selected)} بتاريخ ${fmtDateDMY(today())}؟ التسليم يُثبت مستحق صاحب العربية ويفتح البوليصة للفوترة.`))return;void act(()=>apiPost(`/logistics/waybills/${selected.id}/deliver/`,{delivery_date:today(),...(deliverTreasury?{treasury_account:Number(deliverTreasury)}:{})}),"تم التسليم وإثبات مستحق صاحب العربية",selected.id);}}>تسليم</Button>}
        {canEdit && ["DRAFT","CONFIRMED"].includes(selected.status) && <Button plain type="button" className="btn btn-sm btn-outline-danger" onClick={()=>{if(!window.confirm("إلغاء البوليصة؟ الملغاة لا تُفوتر ولا تدخل التسويات."))return;void act(()=>apiPost(`/logistics/waybills/${selected.id}/cancel/`,{}),"تم الإلغاء",selected.id);}}>إلغاء</Button>}
        {canPost && selected.sales_invoice && <Button plain type="button" className="btn btn-sm btn-outline-secondary" onClick={()=>void act(()=>apiPost(`/logistics/waybills/${selected.id}/release-invoice/`,{}),"تم فك ربط الفاتورة إن كانت محذوفة/معكوسة",selected.id)}>فك ربط فاتورة {selected.invoice_number}</Button>}
      </div>
      </SectionTabPanel>
      <SectionTabPanel tab="extras" active={waybillTab === "extras"} idPrefix="waybill">
      <h3>إضافات</h3>
      <div className="table-wrap"><table className="table"><thead><tr><th>النوع</th><th>البيان</th><th>التاريخ</th><th>المبلغ</th><th>يتحمله</th><th>دفعها</th><th>التعويض</th><th>إيصال</th><th>إجراءات</th></tr></thead><tbody>
        {(selected.additions ?? selected.extra_charges ?? []).map((a: Row)=><tr key={a.id}><td className="nowrap">{a.kind_display}</td><td>{a.description}</td><td>{fmtDateDMY(a.charge_date)}</td><td className="num">{money(a.amount)}</td><td>{a.bearer_display}</td><td>{a.paid_by_display}</td><td>{a.reimburse_to_display}</td><td>{a.receipt_download_url
            ? <Button plain type="button" className="btn btn-sm btn-outline-secondary" title={a.receipt_name ?? ""} onClick={()=>{void apiDownloadFrom(a.receipt_download_url, a.receipt_name || `إيصال-${a.id}`).catch((e: unknown)=>setError(e instanceof Error ? e.message : "تعذّر تنزيل الإيصال"));}}>عرض الإيصال</Button>
            : "—"}</td><td>{canDelete && !["DELIVERED","INVOICED","SETTLED","CANCELLED"].includes(selected.status) && <Button plain type="button" className="btn btn-sm btn-outline-danger" onClick={()=>void act(()=>apiDelete(`/logistics/waybill-additions/${a.id}/`),"تم حذف الإضافة",selected.id)}>حذف</Button>}
            {" "}<Button plain type="button" className="btn btn-sm btn-outline-secondary" onClick={()=>setAttachAddition(attachAddition?.id === a.id ? null : a)}>{attachAddition?.id === a.id ? "إخفاء المرفقات" : "مرفقات"}</Button></td></tr>)}
      </tbody></table></div>
      <p><strong>مجموع الإضافات: {money(selected.additions_subtotal)}</strong> · إضافات على الشركة {money(selected.extras_client)} · علينا {money(selected.extras_user)} · على صاحب العربية {money(selected.extras_owner)}</p>
      <p><strong>الإجمالي على الشركة شامل الإضافات: {money(selected.grand_total)}</strong></p>
      {canCreate && !["DELIVERED","INVOICED","SETTLED","CANCELLED"].includes(selected.status) && <form onSubmit={addAddition} className="form-grid">
        <label>نوع الإضافة<select value={addition.kind} onChange={(e)=>setAddition({...addition,kind:e.target.value,description:e.target.value==="ROAD_SCALE"?"ميزان طريق":e.target.value==="OVERNIGHT"?"مبيت":addition.description})}><option value="ROAD_SCALE">ميزان طريق</option><option value="OVERNIGHT">مبيت</option><option value="WAITING">انتظار</option><option value="LOADING">تحميل/تفريغ</option><option value="TOLLS">رسوم طريق</option><option value="EMPTY_RETURN">عودة فارغة</option><option value="OTHER">أخرى</option></select></label>
        <Field label="البيان" value={addition.description} onChange={(v)=>setAddition({...addition,description:v})} />
        <Field label="المبلغ" required type="number" value={addition.amount} onChange={(v)=>setAddition({...addition,amount:v})} />
        <DateField label="التاريخ" value={addition.charge_date} onChange={(v)=>setAddition({...addition,charge_date:v})} />
        <label>يتحمله<select value={addition.bearer} onChange={(e)=>setAddition({...addition,bearer:e.target.value})}><option value="CLIENT">الشركة — يظهر في فاتورتها ويعوّض في التسوية</option><option value="USER">نحن — يعوّض في التسوية وينقص الربح</option><option value="OWNER">صاحب العربية — خصم موثق بلا تعويض</option></select></label>
        <label>دفعها<select value={addition.paid_by} onChange={(e)=>setAddition({...addition,paid_by:e.target.value})}><option value="DRIVER">السائق</option><option value="OWNER">صاحب العربية</option><option value="USER">نحن</option><option value="CLIENT">الشركة</option></select></label>
        <label>إيصال/مرفق<input type="file" onChange={(e)=>setReceipt(e.target.files?.[0] ?? null)} /></label>
        <Button plain type="submit" className="btn btn-primary">إضافة إلى الإضافات</Button>
      </form>}
      </SectionTabPanel>
      <SectionTabPanel tab="log" active={waybillTab === "log"} idPrefix="waybill">
      <DocumentChatter endpoint={`/logistics/waybills/${selected.id}/history/`} title="سجل البوليصة" />
      <AttachmentsCard model="logistics.waybill" objectId={selected.id} title="مرفقات البوليصة" />
      {attachAddition && (
        <AttachmentsCard
          model="logistics.waybillextracharge"
          objectId={attachAddition.id}
          title={`مرفقات الإضافة «${attachAddition.description}»`}
        />
      )}
      </SectionTabPanel>
    </Card>}
    {canEdit && editWaybill && selected && <Card title={`تعديل البوليصة ${docNumber(selected)}`}>
      <form onSubmit={saveWaybillEdit} className="form-grid">
        <WaybillFields form={form} setForm={setForm} common={common} />
        <Button plain type="submit" className="btn btn-primary">حفظ التعديل</Button>
        <Button plain type="button" className="btn btn-outline-secondary" onClick={()=>setEditWaybill(false)}>إلغاء</Button>
      </form>
    </Card>}
    </>}
  </div>;
}

export function RoutePricesPage() {
  const common = useCommon();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("logistics:create");
  const canEdit = hasPerm("logistics:edit");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const prices = useLoad<Row[]>(() => apiGet(`/logistics/route-prices/?company=${common.companyId ?? 0}`), [common.companyId]);
  const profiles = useLoad<Row[]>(() => apiGet(`/logistics/shipper-profiles/?company=${common.companyId ?? 0}`), [common.companyId]);
  const agreements = useLoad<Row[]>(() => apiGet(`/logistics/owner-agreements/?company=${common.companyId ?? 0}`), [common.companyId]);
  const [price, setPrice] = useState<Row>({ branch: resolveDefaultBranch(), shipper: "", from_city: "", to_city: "", vehicle_type: "", price: "", effective_from: today(), effective_to: "", notes: "" });
  const [profile, setProfile] = useState<Row>({ customer: "", delegate: "", notes: "" });
  const [agreement, setAgreement] = useState<Row>({ owner: "", withholding_type: "INSURANCE", withholding_rate: "0", withholding_fixed: "0", release_month: "12", release_day: "31", notes: "" });
  // معرّف السجل الجاري تعديله لكل نموذج: null = إضافة جديدة.
  // كانت الشاشة إنشاءً فقط، فسعر خط أو مندوب أو اتفاق احتجاز لا يُصحَّح بعد حفظه.
  const [priceEdit, setPriceEdit] = useState<number | null>(null);
  const [profileEdit, setProfileEdit] = useState<number | null>(null);
  const [agreementEdit, setAgreementEdit] = useState<number | null>(null);
  const submit = async (
    e: FormEvent,
    url: string,
    payload: Row,
    msg: string,
    reload: () => Promise<unknown>,
    editId: number | null,
  ) => {
    e.preventDefault();
    if (editId === null ? !canCreate : !canEdit) return;
    setError(null);
    setNotice(null);
    try {
      if (editId === null) await apiPost(url, payload);
      else await apiPatch(`${url}${editId}/`, payload);
      setNotice(editId === null ? msg : `${msg} — بعد التعديل`);
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر الحفظ");
    }
  };
  const startPriceEdit = (p: Row) => {
    setPriceEdit(p.id);
    setPrice({
      branch: p.branch ? String(p.branch) : "",
      shipper: String(p.shipper ?? ""),
      from_city: p.from_city ? String(p.from_city) : "",
      to_city: p.to_city ? String(p.to_city) : "",
      vehicle_type: p.vehicle_type ?? "",
      price: String(p.price ?? ""),
      effective_from: p.effective_from ?? today(),
      effective_to: p.effective_to ?? "",
      notes: p.notes ?? "",
    });
  };
  const startProfileEdit = (p: Row) => {
    setProfileEdit(p.id);
    setProfile({ customer: String(p.customer ?? ""), delegate: p.delegate ? String(p.delegate) : "", notes: p.notes ?? "" });
  };
  const startAgreementEdit = (a: Row) => {
    setAgreementEdit(a.id);
    setAgreement({
      owner: String(a.owner ?? ""),
      withholding_type: a.withholding_type ?? "INSURANCE",
      withholding_rate: String(a.withholding_rate ?? "0"),
      withholding_fixed: String(a.withholding_fixed ?? "0"),
      release_month: String(a.release_month ?? "12"),
      release_day: String(a.release_day ?? "31"),
      notes: a.notes ?? "",
    });
  };
  return <div><PageHeader title="أسعار خطوط السير وبيانات الشركات" subtitle="لكل شركة أسعارها ومندوبها وبنود إضافات وخصومات فاتورتها؛ الأسعار القديمة تبقى محفوظة ولا تغيّر بوالص سابقة." /><ErrorBox message={error} />{notice && <div className="success-box">{notice}</div>}
    <Card title={priceEdit !== null ? "تعديل سعر خط" : "سعر خط جديد"}><form className="form-grid" onSubmit={(e) => void submit(e, "/logistics/route-prices/", { ...price, branch: price.branch ? Number(price.branch) : null, shipper: Number(price.shipper), from_city: price.from_city ? Number(price.from_city) : null, to_city: price.to_city ? Number(price.to_city) : null, effective_to: price.effective_to || null }, "تم حفظ سعر الخط", async () => prices.setData(await apiGet(`/logistics/route-prices/?company=${common.companyId ?? 0}`)), priceEdit)}>
      <Select label="الشركة" required value={price.shipper} onChange={(v) => setPrice({ ...price, shipper: v })} options={common.customers.data ?? []} /><Select label="الفرع" value={price.branch} onChange={(v) => setPrice({ ...price, branch: v })} options={common.branches.data ?? []} />
      <Select label="من (بلد)" required value={price.from_city} onChange={(v) => setPrice({ ...price, from_city: v })} options={(common.cities.data ?? []).map((c) => ({ id: c.id, name: c.name }))} /><Select label="إلى (بلد)" required value={price.to_city} onChange={(v) => setPrice({ ...price, to_city: v })} options={(common.cities.data ?? []).map((c) => ({ id: c.id, name: c.name }))} />
      <Field label="نوع العربية" value={price.vehicle_type} onChange={(v) => setPrice({ ...price, vehicle_type: v })} /><Field label="السعر" required type="number" value={price.price} onChange={(v) => setPrice({ ...price, price: v })} />
      <DateField label="ساري من" value={price.effective_from} onChange={(v) => setPrice({ ...price, effective_from: v })} /><DateField label="ساري إلى" value={price.effective_to} onChange={(v) => setPrice({ ...price, effective_to: v })} />
      <Button plain type="submit" className="btn btn-primary" disabled={priceEdit !== null ? !canEdit : !canCreate}>{priceEdit !== null ? "حفظ التعديل" : "حفظ السعر"}</Button>
      {priceEdit !== null && <Button plain type="button" className="btn btn-outline-secondary" onClick={() => { setPriceEdit(null); setPrice({ branch: resolveDefaultBranch(), shipper: "", from_city: "", to_city: "", vehicle_type: "", price: "", effective_from: today(), effective_to: "", notes: "" }); }}>إلغاء التعديل</Button>}
    </form></Card>
    <Card title="أسعار الخطوط"><div className="table-wrap"><table className="table"><thead><tr><th>الشركة</th><th>الخط</th><th>نوع العربية</th><th>السعر</th><th>من</th><th>إلى</th>{canEdit && <th>إجراءات</th>}</tr></thead><tbody>{(prices.data ?? []).map((p) => <tr key={p.id}><td className="nowrap"><strong>{p.shipper_name}</strong></td><td>{(p.from_city_name || p.origin) || "—"} ← {(p.to_city_name || p.destination) || "—"}</td><td>{p.vehicle_type || "الكل"}</td><td className="num">{money(p.price)}</td><td>{fmtDateDMY(p.effective_from)}</td><td>{p.effective_to ? fmtDateDMY(p.effective_to) : "مفتوح"}</td>{canEdit && <td><Button plain type="button" className="btn btn-sm btn-outline-primary" onClick={() => startPriceEdit(p)}>تعديل</Button></td>}</tr>)}</tbody></table></div></Card>
    <Card title={profileEdit !== null ? "تعديل مندوب الشركة" : "مندوب كل شركة"}><form className="form-grid" onSubmit={(e) => void submit(e, "/logistics/shipper-profiles/", { customer: Number(profile.customer), delegate: profile.delegate ? Number(profile.delegate) : null, notes: profile.notes }, "تم حفظ مندوب الشركة", async () => profiles.setData(await apiGet(`/logistics/shipper-profiles/?company=${common.companyId ?? 0}`)), profileEdit)}>
      <Select label="الشركة" required value={profile.customer} onChange={(v) => setProfile({ ...profile, customer: v })} options={common.customers.data ?? []} /><Select label="المندوب من طرفنا" value={profile.delegate} onChange={(v) => setProfile({ ...profile, delegate: v })} options={(common.employees.data ?? []).map((x) => ({ id: x.id, name: x.full_name_ar }))} /><Button plain type="submit" className="btn btn-primary" disabled={profileEdit !== null ? !canEdit : !canCreate}>{profileEdit !== null ? "حفظ التعديل" : "حفظ المندوب"}</Button>
      {profileEdit !== null && <Button plain type="button" className="btn btn-outline-secondary" onClick={() => { setProfileEdit(null); setProfile({ customer: "", delegate: "", notes: "" }); }}>إلغاء التعديل</Button>}
    </form>
      <ul>{(profiles.data ?? []).map((p) => <li key={p.id}><strong>{p.customer_name}</strong> — المندوب: {p.delegate_name || "—"}{" "}{canEdit && <Button plain type="button" className="btn btn-sm btn-outline-primary" onClick={() => startProfileEdit(p)}>تعديل</Button>}</li>)}</ul></Card>
    <Card title={agreementEdit !== null ? "تعديل اتفاق الاحتجاز" : "اتفاق تأمين/ادخار صاحب العربية"}><form className="form-grid" onSubmit={(e) => void submit(e, "/logistics/owner-agreements/", { ...agreement, owner: Number(agreement.owner), release_month: Number(agreement.release_month), release_day: Number(agreement.release_day) }, "تم حفظ اتفاق الاحتجاز", async () => agreements.setData(await apiGet(`/logistics/owner-agreements/?company=${common.companyId ?? 0}`)), agreementEdit)}>
      <Select label="صاحب العربية" required value={agreement.owner} onChange={(v) => setAgreement({ ...agreement, owner: v })} options={common.suppliers.data ?? []} />
      <label>النوع<select value={agreement.withholding_type} onChange={(e) => setAgreement({ ...agreement, withholding_type: e.target.value })}><option value="NONE">بدون احتجاز</option><option value="INSURANCE">تأمين/ضمان</option><option value="SAVINGS">ادخار</option></select></label>
      <Field label="النسبة %" type="number" value={agreement.withholding_rate} onChange={(v) => setAgreement({ ...agreement, withholding_rate: v })} /><Field label="أو مبلغ ثابت" type="number" value={agreement.withholding_fixed} onChange={(v) => setAgreement({ ...agreement, withholding_fixed: v })} />
      <Field label="شهر الصرف" type="number" value={agreement.release_month} onChange={(v) => setAgreement({ ...agreement, release_month: v })} /><Field label="يوم الصرف" type="number" value={agreement.release_day} onChange={(v) => setAgreement({ ...agreement, release_day: v })} />
      <Button plain type="submit" className="btn btn-primary" disabled={agreementEdit !== null ? !canEdit : !canCreate}>{agreementEdit !== null ? "حفظ التعديل" : "حفظ الاتفاق"}</Button>
      {agreementEdit !== null && <Button plain type="button" className="btn btn-outline-secondary" onClick={() => { setAgreementEdit(null); setAgreement({ owner: "", withholding_type: "INSURANCE", withholding_rate: "0", withholding_fixed: "0", release_month: "12", release_day: "31", notes: "" }); }}>إلغاء التعديل</Button>}
    </form>
      <ul>{(agreements.data ?? []).map((a) => <li key={a.id}>{a.owner_name}: {a.withholding_type_display} {a.withholding_rate}% / {money(a.withholding_fixed)} — الرصيد المحتجَز {money(a.insurance_balance)}{" "}{canEdit && <Button plain type="button" className="btn btn-sm btn-outline-primary" onClick={() => startAgreementEdit(a)}>تعديل</Button>}</li>)}</ul></Card>
    <InvoiceAdjustmentItemsCard companyId={common.companyId} customers={common.customers.data ?? []} />
  </div>;
}

export function OwnerSettlementsPage() {
  const common=useCommon(); const [owner,setOwner]=useState(""); const [treasury,setTreasury]=useState(""); const [branch,setBranch]=useState(() => resolveDefaultBranch());
  const [waybillIds,setWaybillIds]=useState<number[]>([]); const [claimIds,setClaimIds]=useState<number[]>([]); const [custodyIds,setCustodyIds]=useState<number[]>([]); const [advanceIds,setAdvanceIds]=useState<number[]>([]);
  const [error,setError]=useState<string|null>(null); const [notice,setNotice]=useState<string|null>(null);
  const { hasPerm } = usePermissions();
  const canPost = hasPerm("logistics:post");
  const canReverse = hasPerm("logistics:reverse");
  const [journalFor, setJournalFor] = useState<number | null>(null);
  const [reverseFor, setReverseFor] = useState<{ kind: "custody" | "advance"; row: Row } | null>(null);
  const [reversing, setReversing] = useState(false); const [reverseError, setReverseError] = useState<string | null>(null);
  const waybills=useLoad<Row[]>(()=>owner?apiGet(`/logistics/waybills/?company=${common.companyId ?? 0}&owner=${owner}&unsettled=1`):Promise.resolve([]),[common.companyId,owner]);
  const claims=useLoad<Row[]>(()=>owner?apiGet(`/logistics/claims/?company=${common.companyId ?? 0}&owner=${owner}&status=APPROVED`):Promise.resolve([]),[common.companyId,owner]);
  const custodies=useLoad<Row[]>(()=>owner?apiGet(`/logistics/driver-custodies/?company=${common.companyId ?? 0}&owner=${owner}`):Promise.resolve([]),[common.companyId,owner]);
  const advances=useLoad<Row[]>(()=>owner?apiGet(`/logistics/owner-advances/?company=${common.companyId ?? 0}&owner=${owner}`):Promise.resolve([]),[common.companyId,owner]);
  const settlements=useLoad<Row[]>(()=>apiGet(`/logistics/owner-settlements/?company=${common.companyId ?? 0}`),[common.companyId]);
  const releases=useLoad<Row[]>(()=>owner?apiGet(`/logistics/insurance-releases/?company=${common.companyId ?? 0}&owner=${owner}`):Promise.resolve([]),[common.companyId,owner]);
  const reports=useLoad<Row>(()=>apiGet(`/logistics/reports/?company=${common.companyId ?? 0}`),[common.companyId]);
  const [custody,setCustody]=useState<Row>({waybill:"",driver:"",amount:"",custody_date:today(),treasury_account:""});
  const [advance,setAdvance]=useState<Row>({amount:"",advance_date:today(),treasury_account:""});
  // T-07: صرف تأمين (2320) أو ادخار (2321) — كلٌّ من رصيده؛ والمسودة تُرحَّل لاحقًا.
  const [release,setRelease]=useState<Row>({amount:"",release_date:today(),treasury_account:"",kind:"INSURANCE",as_draft:false});
  const toggle=(ids:number[],set:(v:number[])=>void,id:number,checked:boolean)=>set(checked?[...ids,id]:ids.filter((x)=>x!==id));
  // مبلغ موجب قبل الصرف: الحقل الفارغ كان يُرسل صفرًا فيرفضه الخادم برسالة بعيدة.
  const requirePositive=(label:string,raw:unknown):number|null=>{const text=String(raw??"").trim();const n=text===""?NaN:Number(text);if(!Number.isFinite(n)||n<=0){setError(`${label}: أدخل مبلغًا أكبر من صفر.`);return null;}return n;};
  const run=async(fn:()=>Promise<unknown>,msg:string)=>{setError(null);setNotice(null);try{await fn();setNotice(msg);settlements.setData(await apiGet(`/logistics/owner-settlements/?company=${common.companyId ?? 0}`));reports.setData(await apiGet(`/logistics/reports/?company=${common.companyId ?? 0}`));}catch(e){setError(e instanceof Error?e.message:"تعذّرت العملية");}};
  // العكس يبقى داخل النافذة عند الرفض حتى تُقرأ رسالة النظام كما هي (اعكس التسوية أولًا).
  const reverseDoc=async()=>{
    if(!reverseFor) return;
    const {kind,row}=reverseFor; const base=`/logistics/${kind==="custody"?"driver-custodies":"owner-advances"}`;
    setReversing(true); setReverseError(null); setError(null); setNotice(null);
    try{
      await apiPost(`${base}/${row.id}/reverse/`,{});
      setReverseFor(null);
      setNotice(kind==="custody"?"تم عكس عهدة السائق":"تم عكس الدفعة المقدمة");
      const q=`?company=${common.companyId ?? 0}&owner=${owner}`;
      if(kind==="custody") custodies.setData(await apiGet(`/logistics/driver-custodies/${q}`));
      else advances.setData(await apiGet(`/logistics/owner-advances/${q}`));
      reports.setData(await apiGet(`/logistics/reports/?company=${common.companyId ?? 0}`));
    }catch(e){setReverseError(e instanceof Error?e.message:"تعذّر عكس المستند");}
    finally{setReversing(false);}
  };
  return <div><PageHeader title="تسويات أصحاب العربيات" subtitle="المستحق ناقص العمولة والتأمين/الادخار والعهد والمطالبات والدفعات المقدمة = صافي الصرف."/><ErrorBox message={error}/>{notice&&<div className="success-box">{notice}</div>}
    <Card title="تسوية جديدة"><div className="form-grid">
      <Select label="صاحب العربية" required value={owner} onChange={(v)=>{setOwner(v);setWaybillIds([]);setClaimIds([]);setCustodyIds([]);setAdvanceIds([]);}} options={common.suppliers.data??[]}/>
      <Select label="الفرع" value={branch} onChange={setBranch} options={common.branches.data??[]}/>
      <Select label="حساب الخزينة للصرف" value={treasury} onChange={setTreasury} options={(common.treasury.data??[]).map((t)=>({id:t.id,name:t.name}))}/>
    </div>
    <h3>بوالص مسلمة غير مسوّاة</h3><div className="table-wrap"><table className="table"><thead><tr><th>إجراءات</th><th>البوليصة</th><th>الشركة</th><th>الخط</th><th>مجموع الإضافات</th><th>مستحق صاحب العربية</th><th>تأمين/ادخار</th></tr></thead><tbody>{(waybills.data??[]).map((w)=><tr key={w.id}><td><input type="checkbox" checked={waybillIds.includes(w.id)} onChange={(e)=>toggle(waybillIds,setWaybillIds,w.id,e.target.checked)}/></td><td>{docNumber(w)}</td><td><strong>{w.shipper_name}</strong></td><td>{w.origin} ← {w.destination}</td><td className="num">{money(w.additions_subtotal)}</td><td className="num">{money(w.owner_gross)}</td><td className="num">{money(w.withholding_amount)}</td></tr>)}</tbody></table></div>
    <h3>خصومات موثقة تختارها بنفسك</h3>
    <p>مطالبات معتمدة: {(claims.data??[]).filter((c)=>Number(c.remaining)>0).map((c)=><label key={c.id} style={{marginInlineEnd:"1rem"}}><input type="checkbox" checked={claimIds.includes(c.id)} onChange={(e)=>toggle(claimIds,setClaimIds,c.id,e.target.checked)}/> {c.kind_display} {money(c.remaining)} ({c.waybill_number})</label>)}</p>
    <p>عهد سائقين: {(custodies.data??[]).filter((c)=>Number(c.remaining)>0).map((c)=><label key={c.id} style={{marginInlineEnd:"1rem"}}><input type="checkbox" checked={custodyIds.includes(c.id)} onChange={(e)=>toggle(custodyIds,setCustodyIds,c.id,e.target.checked)}/> {c.driver_name} {money(c.remaining)}</label>)}</p>
    <p>دفعات مقدمة: {(advances.data??[]).filter((a)=>Number(a.remaining)>0).map((a)=><label key={a.id} style={{marginInlineEnd:"1rem"}}><input type="checkbox" checked={advanceIds.includes(a.id)} onChange={(e)=>toggle(advanceIds,setAdvanceIds,a.id,e.target.checked)}/> {money(a.remaining)} بتاريخ {fmtDateDMY(a.advance_date)}</label>)}</p>
    <Button plain type="button" className="btn btn-primary" disabled={!canPost||!owner||waybillIds.length===0} onClick={()=>{if(!window.confirm(`تنفيذ تسوية لصاحب العربية على ${waybillIds.length} بوليصة وصرف الصافي من الخزينة؟`))return;void run(async()=>{const s=await apiPost<Row>("/logistics/owner-settlements/",{branch:branch?Number(branch):null,owner:Number(owner),waybill_ids:waybillIds,settlement_date:today(),treasury_account:treasury?Number(treasury):null,claims:claimIds,custodies:custodyIds,advances:advanceIds});setNotice(`تسوية ${s.number}: صافي الصرف ${money(s.net_paid)}`);setWaybillIds([]);},"تمت التسوية");}}>تنفيذ التسوية والصرف</Button></Card>
    <Card title="عهدة سائق / دفعة مقدمة / صرف تأمين"><div className="form-grid">
      <Select label="سائق العهدة" value={custody.driver} onChange={(v)=>setCustody({...custody,driver:v})} options={(common.drivers.data??[]).filter((d)=>!owner||String(d.owner)===owner).map((d)=>({id:d.id,name:d.name}))}/>
      <Field label="رقم بوليصة العهدة (اختياري)" type="number" value={custody.waybill} onChange={(v)=>setCustody({...custody,waybill:v})}/>
      <Field label="مبلغ العهدة" type="number" value={custody.amount} onChange={(v)=>setCustody({...custody,amount:v})}/>
      <Select label="خزينة العهدة" value={custody.treasury_account} onChange={(v)=>setCustody({...custody,treasury_account:v})} options={(common.treasury.data??[]).map((t)=>({id:t.id,name:t.name}))}/>
      <Button plain type="button" className="btn btn-outline-primary" disabled={!canPost} onClick={()=>{const amount=requirePositive("مبلغ العهدة",custody.amount);if(amount===null)return;if(!window.confirm(`صرف عهدة سائق بمبلغ ${money(amount)}؟ سيُرحَّل قيد خزينة.`))return;void run(()=>apiPost("/logistics/driver-custodies/",{owner:Number(owner),driver:Number(custody.driver),waybill:custody.waybill?Number(custody.waybill):null,amount:custody.amount,custody_date:custody.custody_date,treasury_account:Number(custody.treasury_account)}),"تم صرف عهدة السائق");}}>صرف عهدة</Button>
      <Field label="دفعة مقدمة لصاحب العربية" type="number" value={advance.amount} onChange={(v)=>setAdvance({...advance,amount:v})}/>
      <Select label="خزينة الدفعة" value={advance.treasury_account} onChange={(v)=>setAdvance({...advance,treasury_account:v})} options={(common.treasury.data??[]).map((t)=>({id:t.id,name:t.name}))}/>
      <Button plain type="button" className="btn btn-outline-primary" disabled={!canPost} onClick={()=>{const amount=requirePositive("مبلغ الدفعة المقدمة",advance.amount);if(amount===null)return;if(!window.confirm(`صرف دفعة مقدمة بمبلغ ${money(amount)}؟ سيُرحَّل قيد خزينة.`))return;void run(()=>apiPost("/logistics/owner-advances/",{owner:Number(owner),amount:advance.amount,advance_date:advance.advance_date,treasury_account:Number(advance.treasury_account)}),"تم صرف الدفعة المقدمة");}}>صرف دفعة مقدمة</Button>
      <Field label="صرف تأمين/ادخار محتجَز" type="number" value={release.amount} onChange={(v)=>setRelease({...release,amount:v})}/>
      <Select label="خزينة صرف التأمين" value={release.treasury_account} onChange={(v)=>setRelease({...release,treasury_account:v})} options={(common.treasury.data??[]).map((t)=>({id:t.id,name:t.name}))}/>
      <Select label="نوع الإفراج" value={release.kind} onChange={(v)=>setRelease({...release,kind:v})} options={[{id:"INSURANCE",name:"تأمين محتجَز (2320)"},{id:"SAVINGS",name:"ادخار (2321)"}]}/>
      <label className="field"><span>حفظ كمسودة</span><input type="checkbox" checked={Boolean(release.as_draft)} onChange={(e)=>setRelease({...release,as_draft:e.target.checked})}/></label>
      <Button plain type="button" className="btn btn-outline-success" disabled={!canPost} onClick={()=>{const amount=requirePositive("مبلغ إفراج التأمين",release.amount);if(amount===null)return;if(!window.confirm(`${release.as_draft?"حفظ مسودة صرف":"صرف"} ${release.kind==="SAVINGS"?"ادخار":"تأمين"} بمبلغ ${money(amount)}؟${release.as_draft?"":" سيُرحَّل قيد خزينة."}`))return;void run(()=>apiPost("/logistics/insurance-releases/",{owner:Number(owner),amount:release.amount,release_date:release.release_date,treasury_account:Number(release.treasury_account),kind:release.kind,as_draft:Boolean(release.as_draft)}),release.as_draft?"تم حفظ مسودة صرف التأمين/الادخار":"تم صرف التأمين/الادخار");}}>صرف التأمين</Button>
    </div></Card>
    <Card title="قائمة صرف التأمين/الادخار">
      <p className="muted small">الصرف المرحّل يُعكس من هنا: يردّ حركة الخزينة وقيدها ويعيد المستند «معكوسًا» فلا يُحسب في رصيد التأمين/الادخار.</p>
      {!owner?<p className="muted">اختر صاحب العربية لعرض صرف التأمين/الادخار.</p>:
        releases.loading?<Loading/>:(releases.data??[]).length===0?<p className="muted">لا صرف تأمين/ادخار لهذا الصاحب.</p>:
        <div className="table-wrap"><table className="table"><thead><tr><th>التاريخ</th><th>النوع</th><th>المبلغ</th><th>الحالة</th><th>إجراءات</th></tr></thead><tbody>
          {(releases.data??[]).map((r)=><tr key={r.id}><td>{fmtDateDMY(r.release_date)}</td><td>{r.kind==="SAVINGS"?"ادخار":"تأمين"}</td><td className="num">{money(r.amount)}</td><td><StatusBadge tone={tone(r.status)}>{r.status_display}</StatusBadge></td><td>{canReverse&&r.status==="POSTED"&&<ReverseButton onClick={()=>{if(!window.confirm(`عكس صرف التأمين بمبلغ ${money(r.amount)}؟ سيُعكس قيد الخزينة. لا يمكن التراجع.`))return;void run(async()=>{await apiPost(`/logistics/insurance-releases/${r.id}/reverse/`,{});releases.setData(await apiGet(`/logistics/insurance-releases/?company=${common.companyId ?? 0}&owner=${owner}`));},"تم عكس صرف التأمين");}}/>}</td></tr>)}
        </tbody></table></div>}
    </Card>
    <Card title="عكس عهدة سائق أو دفعة مقدمة">
      <p className="muted small">العكس يردّ حركة الخزينة وقيدها ويعيد المستند «معكوسًا» فلا يُحسب في التسويات. المستند المخصوم في تسوية لا يُعكس — اعكس التسوية أولًا.</p>
      {!owner?<p className="muted">اختر صاحب العربية لعرض عهده ودفعاته المقدمة.</p>:<>
        <h3>عهد السائقين</h3>
        {custodies.loading?<Loading/>:(custodies.data??[]).length===0?<p className="muted">لا عهد سائقين لهذا الصاحب.</p>
          :<div className="table-wrap"><table className="table"><thead><tr><th>السائق</th><th>البوليصة</th><th>التاريخ</th><th>المبلغ</th><th>المخصوم</th><th>الباقي</th><th>الحالة</th><th>إجراءات</th></tr></thead><tbody>
            {(custodies.data??[]).map((c)=><tr key={c.id}><td className="nowrap">{c.driver_name||"—"}</td><td>{c.waybill_number||"—"}</td><td>{fmtDateDMY(c.custody_date)}</td><td className="num">{money(c.amount)}</td><td className="num">{money(c.amount_recovered)}</td><td className="num">{money(c.remaining)}</td><td><StatusBadge tone={tone(c.status)}>{c.status_display}</StatusBadge></td><td>{canReverse&&c.status!=="REVERSED"&&<ReverseButton disabledReason={Number(c.amount_recovered)>0?"سبق خصم جزء منها في تسوية — اعكس التسوية أولًا":undefined} onClick={()=>{setReverseError(null);setReverseFor({kind:"custody",row:c});}}/>}</td></tr>)}
          </tbody></table></div>}
        <h3>الدفعات المقدمة</h3>
        {advances.loading?<Loading/>:(advances.data??[]).length===0?<p className="muted">لا دفعات مقدمة لهذا الصاحب.</p>
          :<div className="table-wrap"><table className="table"><thead><tr><th>التاريخ</th><th>المبلغ</th><th>المخصوم</th><th>الباقي</th><th>الحالة</th><th>إجراءات</th></tr></thead><tbody>
            {(advances.data??[]).map((a)=><tr key={a.id}><td className="nowrap">{fmtDateDMY(a.advance_date)}</td><td className="num">{money(a.amount)}</td><td className="num">{money(a.amount_recovered)}</td><td className="num">{money(a.remaining)}</td><td><StatusBadge tone={tone(a.status)}>{a.status_display}</StatusBadge></td><td>{canReverse&&a.status!=="REVERSED"&&<ReverseButton disabledReason={Number(a.amount_recovered)>0?"سبق خصم جزء منها في تسوية — اعكس التسوية أولًا":undefined} onClick={()=>{setReverseError(null);setReverseFor({kind:"advance",row:a});}}/>}</td></tr>)}
          </tbody></table></div>}
      </>}
    </Card>
    <Card title="أرصدة التأمين والادخار — على مستوى الشركة"><div className="table-wrap"><table className="table"><thead><tr><th>صاحب العربية</th><th>تأمين/ادخار محتجَز</th><th>مطالبات باقية</th><th>عهد باقية</th><th>دفعات باقية</th></tr></thead><tbody>{(reports.data?.owner_balances??[]).map((o:Row)=><tr key={o.id ?? o.owner_id}><td>{o.name}</td><td className="num">{money(o.insurance_balance)}</td><td className="num">{money(o.claims_remaining ?? o.open_claims)}</td><td className="num">{money(o.custody_remaining)}</td><td className="num">{money(o.advances_remaining)}</td></tr>)}</tbody></table></div></Card>
    <Card title="التسويات"><div className="table-wrap"><table className="table table-dense"><thead><tr><th>التسوية</th><th>صاحب العربية</th><th>المستحق</th><th>عمولة</th><th>تأمين</th><th>ادخار</th><th>عهد</th><th>مطالبات</th><th>دفعات</th><th>خصم منبع</th><th>صافي الصرف</th><th>الحالة</th><th>إجراءات</th></tr></thead><tbody>{(settlements.data??[]).map((s)=><tr key={s.id}><td>{s.number}</td><td>{s.owner_name}</td><td className="num">{money(s.gross_entitlement)}</td><td className="num">{money(s.commission_total)}</td><td className="num">{money(s.insurance_total)}</td><td className="num">{money(s.savings_total)}</td><td className="num">{money(s.custody_total)}</td><td className="num">{money(s.claims_total)}</td><td className="num">{money(s.advances_total)}</td><td className="num">{money(s.wht_amount)}</td><td><strong>{money(s.net_paid)}</strong></td><td><StatusBadge tone={tone(s.status)}>{s.status_display}</StatusBadge>{s.journal_entry&&<div><JournalInlineLink number={s.journal_number} onClick={()=>setJournalFor(Number(s.journal_entry))}/></div>}</td><td><PrintDocumentButton docType="owner_settlement" id={s.id} label="تصفية" /> {s.status==="POSTED"&&canReverse&&<Button plain type="button" className="btn btn-sm btn-outline-danger" onClick={()=>{if(!window.confirm(`عكس التسوية ${s.number}؟ سيُعكس قيد الخزينة ويعود أثر العهد والمطالبات والدفعات. لا يمكن التراجع.`))return;void run(()=>apiPost(`/logistics/owner-settlements/${s.id}/reverse/`,{}),"تم عكس التسوية");}}>عكس</Button>}</td></tr>)}</tbody></table></div></Card>
    {reverseFor&&<ReverseDialog
      id="reverse-custody-title"
      title={reverseFor.kind==="custody"?"عكس عهدة سائق":"عكس دفعة مقدمة"}
      summary={reverseFor.kind==="custody"
        ?`${reverseFor.row.driver_name||"سائق"} — ${money(reverseFor.row.amount)} — بتاريخ ${fmtDateDMY(reverseFor.row.custody_date)}${reverseFor.row.waybill_number?` — بوليصة ${reverseFor.row.waybill_number}`:""}`
        :`${money(reverseFor.row.amount)} — بتاريخ ${fmtDateDMY(reverseFor.row.advance_date)} — ${reverseFor.row.owner_name||""}`}
      effects={reverseFor.kind==="custody"?[
        "سيُعكس قيد حركة الخزينة الخاصة بالعهدة، ويعود رصيد الخزينة كما كان.",
        "ستصبح العهدة «معكوسة» ولن تُحسب ضمن عهد السائق في التسويات.",
        "إن سبق خصم جزء منها في تسوية فسيُرفض العكس — اعكس التسوية أولًا.",
      ]:[
        "سيُعكس قيد حركة الخزينة الخاصة بالدفعة، ويعود رصيد الخزينة كما كان.",
        "ستصبح الدفعة «معكوسة» ولن تُحسب ضمن الدفعات المقدمة في التسويات.",
        "إن سبق خصم جزء منها في تسوية فسيُرفض العكس — اعكس التسوية أولًا.",
      ]}
      confirmLabel={reverseFor.kind==="custody"?"تأكيد عكس العهدة":"تأكيد عكس الدفعة"}
      busy={reversing}
      error={reverseError}
      onConfirm={()=>void reverseDoc()}
      onCancel={()=>{if(!reversing){setReverseFor(null);setReverseError(null);}}}
    />}
    {journalFor&&<JournalEntryCard entryId={journalFor} title="قيد خصومات تسوية صاحب العربية" onClose={()=>setJournalFor(null)}/>}
  </div>;
}

export function ClaimsPage() {
  const common=useCommon(); const [search,setSearch]=useState(""); const debounced=useDebouncedValue(search); const [status,setStatus]=useState("");
  const { hasPerm }=usePermissions(); const canReverse=hasPerm("logistics:reverse");
  const canCreate=hasPerm("logistics:create");
  const canApprove=hasPerm("logistics:approve");
  const [reverseFor,setReverseFor]=useState<Row|null>(null); const [reversing,setReversing]=useState(false); const [reverseError,setReverseError]=useState<string|null>(null);
  const [error,setError]=useState<string|null>(null); const [notice,setNotice]=useState<string|null>(null); const [selected,setSelected]=useState<Row|null>(null);
  // سداد المطالبة للشركة المشحون له: ٢١٢٠ لا يُقفل إلا بعد خصمها من صاحب العربية.
  const [settleFor,setSettleFor]=useState<Row|null>(null);
  const [settle,setSettle]=useState<Row>({method:"TREASURY",amount:"",treasury_account:"",sales_invoice:"",write_off:false,settlement_date:today()});
  const [settling,setSettling]=useState(false); const [settleError,setSettleError]=useState<string|null>(null);
  const query=`company=${common.companyId ?? 0}${debounced?`&search=${encodeURIComponent(debounced)}`:""}${status?`&status=${status}`:""}`;
  const [journalFor,setJournalFor]=useState<number|null>(null);
  const list=useLoad<Row[]>(()=>apiGet(`/logistics/claims/?${query}`),[query]);
  const waybills=useLoad<Row[]>(()=>apiGet(`/logistics/waybills/?company=${common.companyId ?? 0}`),[common.companyId]);
  // فواتير النقل المرحّلة لنفس الشركة المشحون لها — خصم المطالبة عليها بدل الصرف النقدي.
  const claimShipper=settleFor?.shipper ?? null;
  const shipperInvoices=useLoad<Row[]>(
    ()=>settleFor&&claimShipper
      ? apiGet(`/retail/invoices/?company=${common.companyId ?? 0}&customer=${claimShipper}&status=POSTED`)
      : Promise.resolve([] as Row[]),
    [settleFor,claimShipper,common.companyId]);
  const [form,setForm]=useState<Row>({branch:resolveDefaultBranch(),waybill:"",owner:"",kind:"SHORTAGE",amount:"",reason:"",deduction_source:"SETTLEMENT",destination:"SHIPPER",claim_date:today()});
  const run=async(fn:()=>Promise<unknown>,msg:string)=>{setError(null);try{await fn();setNotice(msg);list.setData(await apiGet(`/logistics/claims/?${query}`));}catch(e){setError(e instanceof Error?e.message:"تعذّرت العملية");}};
  // رسالة الرفض (اعكس التسوية أو صرف التأمين أولًا) تُعرض كما وردت من الخلفية.
  const reverseClaim=async()=>{
    if(!reverseFor) return;
    setReversing(true); setReverseError(null); setError(null); setNotice(null);
    try{
      await apiPost(`/logistics/claims/${reverseFor.id}/reverse/`,{});
      setReverseFor(null); setNotice("تم عكس المطالبة");
      list.setData(await apiGet(`/logistics/claims/?${query}`));
    }catch(e){setReverseError(e instanceof Error?e.message:"تعذّرت العملية");}
    finally{setReversing(false);}
  };
  const shipperRemaining = (c: Row) => c.shipper_remaining ?? (c.shipper_settlement ? 0 : (c.amount_applied ?? 0));
  const shipperSettlements = (c: Row): Row[] => c.shipper_settlements ?? (c.shipper_settlement ? [c.shipper_settlement] : []);
  const openSettle=(c:Row)=>{
    setSettleError(null);
    setSettle({method:"TREASURY",amount:String(shipperRemaining(c)),treasury_account:"",sales_invoice:"",write_off:false,settlement_date:today()});
    setSettleFor(c);
  };
  const submitSettle=async()=>{
    if(!settleFor) return;
    if(!settle.amount){setSettleError("أدخل مبلغ السداد.");return;}
    if(settle.method==="TREASURY"&&!settle.treasury_account){setSettleError("اختر حساب الخزينة للصرف منه.");return;}
    if(settle.method==="DISCOUNT"&&!settle.sales_invoice){setSettleError("اختر فاتورة نقل مرحّلة للخصم عليها.");return;}
    setSettling(true); setSettleError(null); setError(null); setNotice(null);
    try{
      await apiPost(`/logistics/claims/${settleFor.id}/settle/`,{
        method:settle.method,
        amount:settle.amount,
        settlement_date:settle.settlement_date,
        write_off:!!settle.write_off,
        ...(settle.method==="TREASURY"?{treasury_account:Number(settle.treasury_account)}:{sales_invoice:Number(settle.sales_invoice)}),
      });
      setSettleFor(null); setNotice("تم تسجيل السداد للشركة المشحون لها");
      list.setData(await apiGet(`/logistics/claims/?${query}`));
    }catch(e){setSettleError(e instanceof Error?e.message:"تعذّر السداد");}
    finally{setSettling(false);}
  };
  const reverseSettlement=async(c:Row, settlement: Row)=>{
    setError(null); setNotice(null);
    try{
      await apiPost(`/logistics/claims/${c.id}/reverse-settlement/`,Array.isArray(c.shipper_settlements) ? { settlement: settlement.id } : {});
      setNotice("تم عكس سداد المطالبة — المطالبة مفتوحة للسداد من جديد");
      list.setData(await apiGet(`/logistics/claims/?${query}`));
    }catch(e){setError(e instanceof Error?e.message:"تعذّر عكس السداد");}
  };
  return <div><PageHeader title="المطالبات والخصومات" subtitle="عجز أو تلف أو حادث أو تأخير أو خصم شركة — بمستند واعتماد، ولا خصم صامت."/><ErrorBox message={error}/>{notice&&<div className="success-box">{notice}</div>}
    {canCreate && <Card title="مطالبة جديدة"><form className="form-grid" onSubmit={(e)=>{e.preventDefault();void run(()=>apiPost("/logistics/claims/",{...form,branch:form.branch?Number(form.branch):null,waybill:Number(form.waybill),owner:Number(form.owner)}),"تم إنشاء المطالبة كمسودة");}}>
      <Select label="البوليصة" required value={form.waybill} onChange={(v)=>{const w=(waybills.data??[]).find((x)=>String(x.id)===v);setForm({...form,waybill:v,owner:w?String(w.owner):form.owner});}} options={(waybills.data??[]).map((w)=>({id:w.id,name:`${w.number} — ${w.shipper_name} — ${w.owner_name}`}))}/>
    <SearchSelect label="صاحب العربية" required value={form.owner} onChange={(v)=>setForm({...form,owner:v,vehicle:"",driver:""})} options={(common.suppliers.data ?? []).map((o)=>({value:String(o.id),label:o.name,extra:String(o.phone ?? "")}))} emptyLabel={null} placeholder="اكتب اسم صاحب العربية أو تليفونه" />
      <label>النوع<select value={form.kind} onChange={(e)=>setForm({...form,kind:e.target.value})}><option value="SHORTAGE">عجز حمولة</option><option value="ACCIDENT">حادث</option><option value="DAMAGE">تلف</option><option value="DELAY">تأخير</option><option value="SHIPPER_DEDUCTION">خصم من الشركة</option><option value="OTHER">أخرى</option></select></label>
      <Field label="المبلغ" required type="number" value={form.amount} onChange={(v)=>setForm({...form,amount:v})}/><Field label="السبب والمستند" required value={form.reason} onChange={(v)=>setForm({...form,reason:v})}/>
      <label>يخصم من<select value={form.deduction_source} onChange={(e)=>setForm({...form,deduction_source:e.target.value})}><option value="SETTLEMENT">تسوية صاحب العربية</option><option value="INSURANCE">رصيد التأمين/الادخار</option></select></label>
      <label>لصالح<select value={form.destination} onChange={(e)=>setForm({...form,destination:e.target.value})}><option value="SHIPPER">الشركة المشحون لها</option><option value="USER">نحن (استرداد)</option></select></label>
      <DateField label="التاريخ" value={form.claim_date} onChange={(v)=>setForm({...form,claim_date:v})}/><Button plain type="submit" className="btn btn-primary">إنشاء مطالبة</Button></form></Card>}
    <Card title="المطالبات"><ListFilters search={search} onSearchChange={setSearch} status={status} onStatusChange={setStatus} statusOptions={[{value:"DRAFT",label:"مسودة"},{value:"APPROVED",label:"معتمدة"},{value:"PARTIAL",label:"مخصومة جزئيًا"},{value:"SETTLED",label:"مخصومة"},{value:"REJECTED",label:"مرفوضة"},{value:"REVERSED",label:"معكوسة"}]} count={list.data?.length??null}/>
    <div className="table-wrap"><table className="table"><thead><tr><th>البوليصة</th><th>الشركة</th><th>صاحب العربية</th><th>النوع</th><th>المبلغ</th><th>المخصوم</th><th>الباقي</th><th>الحالة</th><th>إجراءات</th></tr></thead><tbody>{(list.data??[]).map((c)=><tr key={c.id}><td>{c.waybill_number}</td><td><strong>{c.shipper_name}</strong></td><td>{c.owner_name}</td><td>{c.kind_display}</td><td className="num">{money(c.amount)}</td><td className="num">{money(c.amount_applied)}</td><td className="num">{money(c.remaining)}</td><td><StatusBadge tone={tone(c.status)}>{c.status_display}</StatusBadge>{c.journal_entry&&<div><JournalInlineLink number={c.journal_number} onClick={()=>setJournalFor(Number(c.journal_entry))}/></div>}{c.destination==="SHIPPER"&&<div className="muted small">المتاح للسداد للمشحون له: {money(shipperRemaining(c))}</div>}</td><td>
      <Button plain type="button" className="btn btn-sm btn-outline-primary" onClick={()=>setSelected(c)}>مرفقات</Button>{" "}
      {canApprove&&c.status==="DRAFT"&&<><Button plain type="button" className="btn btn-sm btn-success" onClick={()=>{if(!window.confirm("اعتماد المطالبة؟ سيُرحَّل قيد استحقاق على 2320 ويصبح خصمًا متاحًا في التسويات."))return;void run(()=>apiPost(`/logistics/claims/${c.id}/approve/`,{}),"تم اعتماد المطالبة");}}>اعتماد</Button>{" "}<Button plain type="button" className="btn btn-sm btn-outline-danger" onClick={()=>{if(!window.confirm(`رفض مطالبة بمبلغ ${money(c.amount)} على البوليصة ${c.waybill_number}؟ الرفض نهائي.`))return;void run(()=>apiPost(`/logistics/claims/${c.id}/reject/`,{}),"تم رفض المطالبة");}}>رفض</Button></>}{" "}
      {canReverse&&CLAIM_REVERSIBLE.includes(c.status)&&<ReverseButton disabledReason={c.deduction_source==="SETTLEMENT"&&Number(c.amount_applied)>0?"سبقت خصمها في تسوية — اعكس التسوية أولًا":undefined} onClick={()=>{setReverseError(null);setReverseFor(c);}}/>}
      {canApprove&&c.destination==="SHIPPER"&&Number(shipperRemaining(c))>0&&!["DRAFT","REJECTED","REVERSED"].includes(c.status)&&<>{" "}<Button plain type="button" className="btn btn-sm btn-outline-success nowrap" onClick={()=>openSettle(c)}>سداد للمشحون له</Button></>}
      {canReverse&&shipperSettlements(c).map((settlement: Row)=><div key={settlement.id} className="muted small">
        {fmtDateDMY(settlement.settlement_date)} · {money(settlement.amount)}{" "}
        {settlement.journal_entry&&<JournalInlineLink number={settlement.journal_number} onClick={()=>setJournalFor(Number(settlement.journal_entry))}/>}{" "}
        {settlement.write_off_journal_entry&&<>· شطب <JournalInlineLink number={settlement.write_off_journal_number} onClick={()=>setJournalFor(Number(settlement.write_off_journal_entry))}/></>}{" "}
        <Button plain type="button" className="btn btn-sm btn-outline-danger nowrap" onClick={()=>{
          if(!window.confirm(`عكس السداد بمبلغ ${money(settlement.amount)} للشركة المشحون لها؟ سيُرد القيد وحركة الخزينة.`))return;
          void reverseSettlement(c, settlement);
        }}>عكس السداد</Button>
      </div>)}
    </td></tr>)}</tbody></table></div></Card>
    {settleFor&&<Card title={`سداد المطالبة للشركة المشحون له — ${settleFor.shipper_name||""}`}>
      <p className="muted">المتاح للسداد بعد التسويات السابقة: <strong>{money(shipperRemaining(settleFor))}</strong></p>
      <form className="form-grid" onSubmit={(e)=>{e.preventDefault();void submitSettle();}}>
        <label>طريقة السداد<select value={settle.method} onChange={(e)=>setSettle({...settle,method:e.target.value,treasury_account:"",sales_invoice:""})}><option value="TREASURY">صرف من الخزينة</option><option value="DISCOUNT">خصم على فاتورة نقل</option></select></label>
        <Field label="المبلغ" required type="number" step="0.01" value={settle.amount} onChange={(v)=>setSettle({...settle,amount:v})}/>
        {settle.method==="TREASURY"
          ? <Select label="حساب الخزينة" required value={settle.treasury_account} onChange={(v)=>setSettle({...settle,treasury_account:v})} options={(common.treasury.data??[]).map((t)=>({id:t.id,name:t.name}))}/>
          : <Select label="فاتورة نقل مرحّلة" required value={settle.sales_invoice} onChange={(v)=>setSettle({...settle,sales_invoice:v})} options={(shipperInvoices.data??[]).map((i)=>({id:i.id,name:`${i.number||i.id} — ${money(i.total)}`}))}/>}
        <DateField label="تاريخ السداد" value={settle.settlement_date} onChange={(v)=>setSettle({...settle,settlement_date:v})}/>
        <div className="d-flex align-items-end">
          <div className="form-check">
            <input id="claim-settle-write-off" className="form-check-input" type="checkbox" checked={!!settle.write_off} onChange={(e)=>setSettle({...settle,write_off:e.target.checked})}/>
            <label className="form-check-label" htmlFor="claim-settle-write-off">ترحيل الفرق على الفروقات (٤٢٠٠)</label>
          </div>
        </div>
        <div className="form-actions">
          <Button plain type="submit" className="btn btn-primary" disabled={settling}>{settling?"جارٍ السداد…":"تأكيد السداد"}</Button>
          <Button plain type="button" className="btn btn-outline-secondary" disabled={settling} onClick={()=>{setSettleFor(null);setSettleError(null);}}>إلغاء</Button>
        </div>
      </form>
      <ErrorBox message={settleError}/>
    </Card>}
    {selected&&<AttachmentsCard model="logistics.ownerclaim" objectId={selected.id} title={`أدلة مطالبة ${selected.waybill_number}`}/>}
    {journalFor&&<JournalEntryCard entryId={journalFor} title="قيد المطالبة" onClose={()=>setJournalFor(null)}/>}
    {reverseFor&&<ReverseDialog
      id="reverse-claim-title"
      title="عكس المطالبة"
      summary={`${reverseFor.kind_display} — ${money(reverseFor.amount)} — بوليصة ${reverseFor.waybill_number} — ${reverseFor.owner_name}`}
      effects={reverseFor.deduction_source==="INSURANCE"?[
        "سيُعكس قيد اعتماد المطالبة من رصيد التأمين/الادخار، ويعود الرصيد كما كان قبل الاعتماد.",
        "ستصبح المطالبة «معكوسة» ولن تُحسب ضمن الباقي في تسويات صاحب العربية.",
        "إن صُرف التأمين نقدًا بعد تاريخ المطالبة فسيُرفض العكس — اعكس صرف التأمين أولًا.",
      ]:[
        "ستصبح المطالبة «معكوسة» ولن تُحسب ضمن الباقي في تسويات صاحب العربية.",
        "إن سبق خصمها في تسوية فسيُرفض العكس — اعكس التسوية أولًا.",
        "لا يمكن التراجع عن العكس.",
      ]}
      confirmLabel="تأكيد عكس المطالبة"
      busy={reversing}
      error={reverseError}
      onConfirm={()=>void reverseClaim()}
      onCancel={()=>{if(!reversing){setReverseFor(null);setReverseError(null);}}}
    />}
  </div>;
}

export function VehiclesDriversPage() {
  const common = useCommon();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("logistics:create");
  const canEdit = hasPerm("logistics:edit");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [vehicle, setVehicle] = useState<Row>({ owner: "", branch: resolveDefaultBranch(), plate_number: "", model: "", vehicle_type: "", capacity_kg: "", status: "ACTIVE", license_expiry: "", insurance_policy_no: "", insurance_expiry: "", odometer_km: "", maintenance_interval_km: "", last_maintenance_km: "" });
  const [driver, setDriver] = useState<Row>({ owner: "", vehicle: "", branch: resolveDefaultBranch(), name: "", phone: "", license_number: "", is_active: true });
  // تعديل عربية أو سائق قائم: كانت الشاشة إنشاءً فقط فلا تُصحَّح لوحة أو هاتف.
  const [vehicleEdit, setVehicleEdit] = useState<number | null>(null);
  // بحث في قايمة العربيات برقم اللوحة أو النوع أو الموديل أو صاحبها.
  const [vq, setVq] = useState("");
  const vNeedle = vq.trim().toLocaleLowerCase("ar");
  const shownVehicles = (common.vehicles.data ?? []).filter(
    (v) =>
      !vNeedle ||
      [v.plate_number, v.vehicle_type, v.model, v.owner_name].some((part) =>
        String(part ?? "").toLocaleLowerCase("ar").includes(vNeedle),
      ),
  );
  const [driverEdit, setDriverEdit] = useState<number | null>(null);
  const run = async (fn: () => Promise<unknown>, msg: string) => {
    setError(null);
    setNotice(null);
    try {
      await fn();
      setNotice(msg);
      common.vehicles.setData(await apiGet(`/logistics/vehicles/?company=${common.companyId ?? 0}`));
      common.drivers.setData(await apiGet(`/logistics/drivers/?company=${common.companyId ?? 0}`));
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر الحفظ");
    }
  };
  // الحمولة والعداد ودورية الصيانة أرقام في الموديل default=0 وnull=False:
  // إرسال null صريح للحقل الفارغ يردّه المسلسل 400 فيتعذّر حفظ العربية.
  // undefined يُسقط المفتاح من JSON فيطبق الخادم الافتراضي 0.
  const vehiclePayload = () => ({
    ...vehicle,
    owner: vehicle.owner ? Number(vehicle.owner) : null,
    branch: vehicle.branch ? Number(vehicle.branch) : null,
    capacity_kg: vehicle.capacity_kg || undefined,
    license_expiry: vehicle.license_expiry || null,
    insurance_expiry: vehicle.insurance_expiry || null,
    odometer_km: vehicle.odometer_km || undefined,
    maintenance_interval_km: vehicle.maintenance_interval_km || undefined,
    last_maintenance_km: vehicle.last_maintenance_km || undefined,
  });
  const driverPayload = () => ({
    ...driver,
    owner: driver.owner ? Number(driver.owner) : null,
    vehicle: driver.vehicle ? Number(driver.vehicle) : null,
    branch: driver.branch ? Number(driver.branch) : null,
  });
  const startVehicleEdit = (v: Row) => {
    setVehicleEdit(v.id);
    setVehicle({
      owner: v.owner ? String(v.owner) : "",
      branch: v.branch ? String(v.branch) : "",
      plate_number: v.plate_number ?? "",
      model: v.model ?? "",
      vehicle_type: v.vehicle_type ?? "",
      capacity_kg: v.capacity_kg == null ? "" : String(v.capacity_kg),
      status: v.status ?? "ACTIVE",
      license_expiry: v.license_expiry ?? "",
      insurance_policy_no: v.insurance_policy_no ?? "",
      insurance_expiry: v.insurance_expiry ?? "",
      odometer_km: v.odometer_km == null ? "" : String(v.odometer_km),
      maintenance_interval_km: v.maintenance_interval_km == null ? "" : String(v.maintenance_interval_km),
      last_maintenance_km: v.last_maintenance_km == null ? "" : String(v.last_maintenance_km),
    });
  };
  const startDriverEdit = (d: Row) => {
    setDriverEdit(d.id);
    setDriver({
      owner: d.owner ? String(d.owner) : "",
      vehicle: d.vehicle ? String(d.vehicle) : "",
      branch: d.branch ? String(d.branch) : "",
      name: d.name ?? "",
      phone: d.phone ?? "",
      license_number: d.license_number ?? "",
      is_active: d.is_active !== false,
    });
  };
  return <div><PageHeader title="العربيات والسائقون" subtitle="العربية والسائق تابعان لصاحب العربية الخارجي، والتسجيل للمتابعة لا للملكية." /><ErrorBox message={error} />{notice && <div className="success-box">{notice}</div>}
    <Card title={vehicleEdit !== null ? "تعديل عربية" : "عربية جديدة"}><form className="form-grid" onSubmit={(e) => { e.preventDefault(); if (vehicleEdit !== null ? !canEdit : !canCreate) return; void run(() => (vehicleEdit === null ? apiPost("/logistics/vehicles/", vehiclePayload()) : apiPatch(`/logistics/vehicles/${vehicleEdit}/`, vehiclePayload())), vehicleEdit === null ? "تم حفظ العربية" : "تم حفظ تعديل العربية"); }}>
      <Select label="صاحب العربية" value={vehicle.owner} onChange={(v) => setVehicle({ ...vehicle, owner: v })} options={common.suppliers.data ?? []} /><Select label="الفرع" value={vehicle.branch} onChange={(v) => setVehicle({ ...vehicle, branch: v })} options={common.branches.data ?? []} />
      <Field label="رقم اللوحة" required value={vehicle.plate_number} onChange={(v) => setVehicle({ ...vehicle, plate_number: v })} /><Field label="الموديل" value={vehicle.model} onChange={(v) => setVehicle({ ...vehicle, model: v })} />
      <Field label="نوع العربية" value={vehicle.vehicle_type} onChange={(v) => setVehicle({ ...vehicle, vehicle_type: v })} /><Field label="الحمولة كجم" type="number" value={vehicle.capacity_kg} onChange={(v) => setVehicle({ ...vehicle, capacity_kg: v })} />
      <DateField label="انتهاء رخصة المركبة" value={vehicle.license_expiry} onChange={(v) => setVehicle({ ...vehicle, license_expiry: v })} />
      <Field label="رقم بوليصة التأمين" value={vehicle.insurance_policy_no} onChange={(v) => setVehicle({ ...vehicle, insurance_policy_no: v })} />
      <DateField label="انتهاء التأمين" value={vehicle.insurance_expiry} onChange={(v) => setVehicle({ ...vehicle, insurance_expiry: v })} />
      <Field label="قراءة العداد (كم)" type="number" step="0.1" value={vehicle.odometer_km} onChange={(v) => setVehicle({ ...vehicle, odometer_km: v })} />
      <Field label="دورية الصيانة (كم)" type="number" step="0.1" value={vehicle.maintenance_interval_km} onChange={(v) => setVehicle({ ...vehicle, maintenance_interval_km: v })} />
      <Field label="عداد آخر صيانة (كم)" type="number" step="0.1" value={vehicle.last_maintenance_km} onChange={(v) => setVehicle({ ...vehicle, last_maintenance_km: v })} />
      <label>حالة العربية<select value={vehicle.status} onChange={(e) => setVehicle({ ...vehicle, status: e.target.value })}><option value="ACTIVE">نشطة</option><option value="MAINTENANCE">في الصيانة</option><option value="INACTIVE">متوقفة</option></select></label>
      <Button plain type="submit" className="btn btn-primary" disabled={vehicleEdit !== null ? !canEdit : !canCreate}>{vehicleEdit !== null ? "حفظ التعديل" : "حفظ العربية"}</Button>
      {vehicleEdit !== null && <Button plain type="button" className="btn btn-outline-secondary" onClick={() => { setVehicleEdit(null); setVehicle({ owner: "", branch: resolveDefaultBranch(), plate_number: "", model: "", vehicle_type: "", capacity_kg: "", status: "ACTIVE", license_expiry: "", insurance_policy_no: "", insurance_expiry: "", odometer_km: "", maintenance_interval_km: "", last_maintenance_km: "" }); }}>إلغاء التعديل</Button>}
    </form>
      <div className="form-grid"><label>بحث في العربيات<input type="search" value={vq} onChange={(e) => setVq(e.target.value)} placeholder="رقم اللوحة، النوع، الموديل، صاحب العربية" /></label></div>
      <div className="table-wrap"><table className="table"><thead><tr><th>اللوحة</th><th>صاحب العربية</th><th>النوع</th><th>الموديل</th><th>العداد (كم)</th><th>انتهاء الرخصة</th><th>انتهاء التأمين</th><th>الصيانة القادمة (كم)</th><th>الحالة</th>{canEdit && <th>إجراءات</th>}</tr></thead><tbody>{shownVehicles.map((v) => <tr key={v.id}><td className="nowrap">{v.plate_number}</td><td>{v.owner_name || "—"}</td><td>{v.vehicle_type || "—"}</td><td>{v.model || "—"}</td><td>{v.odometer_km ?? "—"}</td><td>{fmtDateDMY(v.license_expiry)}</td><td>{fmtDateDMY(v.insurance_expiry)}</td><td>{Number(v.maintenance_interval_km ?? 0) > 0 ? Number(v.last_maintenance_km ?? 0) + Number(v.maintenance_interval_km) : "—"}</td><td>{VEHICLE_STATUS_LABELS[String(v.status)] ?? v.status}</td>{canEdit && <td><Button plain type="button" className="btn btn-sm btn-outline-primary" onClick={() => startVehicleEdit(v)}>تعديل</Button></td>}</tr>)}</tbody></table></div></Card>
    <Card title={driverEdit !== null ? "تعديل سائق" : "سائق جديد"}><form className="form-grid" onSubmit={(e) => { e.preventDefault(); if (driverEdit !== null ? !canEdit : !canCreate) return; void run(() => (driverEdit === null ? apiPost("/logistics/drivers/", driverPayload()) : apiPatch(`/logistics/drivers/${driverEdit}/`, driverPayload())), driverEdit === null ? "تم حفظ السائق" : "تم حفظ تعديل السائق"); }}>
      <Select label="صاحب العربية" value={driver.owner} onChange={(v) => setDriver({ ...driver, owner: v, vehicle: "" })} options={common.suppliers.data ?? []} />
      <Select label="العربية" value={driver.vehicle} onChange={(v) => setDriver({ ...driver, vehicle: v })} options={(common.vehicles.data ?? []).filter((v) => !driver.owner || String(v.owner) === driver.owner).map((v) => ({ id: v.id, name: v.plate_number }))} />
      <Select label="الفرع" value={driver.branch} onChange={(v) => setDriver({ ...driver, branch: v })} options={common.branches.data ?? []} />
      <Field label="اسم السائق" required value={driver.name} onChange={(v) => setDriver({ ...driver, name: v })} /><Field label="الهاتف" value={driver.phone} onChange={(v) => setDriver({ ...driver, phone: v })} /><Field label="رقم الرخصة" value={driver.license_number} onChange={(v) => setDriver({ ...driver, license_number: v })} />
      <label><input type="checkbox" checked={Boolean(driver.is_active)} onChange={(e) => setDriver({ ...driver, is_active: e.target.checked })} /> نشط</label>
      <Button plain type="submit" className="btn btn-primary" disabled={driverEdit !== null ? !canEdit : !canCreate}>{driverEdit !== null ? "حفظ التعديل" : "حفظ السائق"}</Button>
      {driverEdit !== null && <Button plain type="button" className="btn btn-outline-secondary" onClick={() => { setDriverEdit(null); setDriver({ owner: "", vehicle: "", branch: resolveDefaultBranch(), name: "", phone: "", license_number: "", is_active: true }); }}>إلغاء التعديل</Button>}
    </form>
      <div className="table-wrap"><table className="table"><thead><tr><th>السائق</th><th>صاحب العربية</th><th>العربية</th><th>الهاتف</th><th>رصيد العهدة</th>{canEdit && <th>إجراءات</th>}</tr></thead><tbody>{(common.drivers.data ?? []).map((d) => <tr key={d.id}><td>{d.name}</td><td>{d.owner_name || "—"}</td><td>{d.vehicle_plate || "—"}</td><td>{d.phone || "—"}</td><td className="num">{money(d.custody_balance)}</td>{canEdit && <td><Button plain type="button" className="btn btn-sm btn-outline-primary" onClick={() => startDriverEdit(d)}>تعديل</Button></td>}</tr>)}</tbody></table></div></Card>
  </div>;
}

export function LogisticsReportsPage() {
  const { user }=useAuth(); const companyId=companyIdOf(user); const [dateFrom,setDateFrom]=useState(""); const [dateTo,setDateTo]=useState("");
  const [asOf,setAsOf]=useState(today());
  const unbilled=useLoad<Row>(()=>apiGet(`/logistics/reports/unbilled/?company=${companyId ?? 0}&as_of=${asOf}`),[companyId,asOf]);
  const query=`company=${companyId ?? 0}${dateFrom?`&date_from=${dateFrom}`:""}${dateTo?`&date_to=${dateTo}`:""}`;
  const report=useLoad<Row>(()=>apiGet(`/logistics/reports/?${query}`),[query]);
  // الأعمدة العددية (عدد البوالص) تُعرض عددًا صحيحًا، وباقي الأرقام مبالغ.
  const cell=(key:string,v:unknown)=> key==="waybills"
    ? Number(v ?? 0).toLocaleString("en-US",{maximumFractionDigits:0})
    : (/^\d{4}-\d{2}$/.test(String(v??"")) ? `${String(v).slice(5, 7)}/${String(v).slice(0, 4)}` : /^\d{4}-\d{2}-\d{2}$/.test(String(v??"")) ? fmtDateDMY(String(v)) : (typeof v==="number"||String(v??"").match(/^-?\d+\.\d+$/) ? money(v) : String(v??"—")));
  const table=(title:string,rows:Row[]|undefined,cols:[string,string][])=> <Card title={title}><div className="table-wrap"><table className="table"><thead><tr>{cols.map(([,label])=><th key={label}>{label}</th>)}</tr></thead><tbody>
              {cols.length === 0 && (
                <TableEmpty colSpan={1} text="لا توجد بيانات بعد." />
              )}{(rows??[]).map((r,i)=><tr key={i}>{cols.map(([key])=><td key={key}>{cell(key,r[key])}</td>)}</tr>)}</tbody></table></div></Card>;
  // حاوية الجداول المعروضة: ورقة الطباعة تنسخها كما هي ببنودها.
  const printRef = useRef<HTMLDivElement>(null);
  const [showPrint, setShowPrint] = useState(false);
  return <div ref={printRef}><PageHeader title="تقارير النقل" subtitle="بوالص وربح وتحصيل شركات وأرصدة أصحاب عربيات وعهد سائقين."/>
    <Card title="الفترة"><div className="form-grid"><DateField label="من" value={dateFrom} onChange={setDateFrom}/><DateField label="إلى" value={dateTo} onChange={setDateTo}/></div><ReportToolbar path="/logistics/reports/" query={query} disabled={!report.data} onPrint={() => setShowPrint(true)}/></Card>
    {report.loading?<Loading/>:<>
      {table("حسب الشركة المشحون لها",report.data?.by_shipper,[["name","الشركة"],["waybills","بوالص"],["client_total","صافي إيراد مفوتر"],["adjustments_total","إضافات/خصومات"],["returns_total","مرتجعات"],["in_transit_client_total","في الطريق"],["uninvoiced_client_total","مسلم غير مفوتر"],["deferred_cost","تكلفة مؤجلة"],["profit","الربح"]])}
      {table("حسب المندوب",report.data?.by_delegate,[["name","المندوب"],["waybills","بوالص"],["client_total","صافي إيراد مفوتر"],["returns_total","مرتجعات"],["in_transit_client_total","في الطريق"],["profit","الربح"]])}
      {table("حسب صاحب العربية",report.data?.by_owner,[["name","صاحب العربية"],["waybills","بوالص"],["owner_gross","تكلفة مثبتة"],["deferred_cost","تكلفة مؤجلة"],["in_transit_owner_gross","في الطريق"],["profit","الربح"]])}
      {table("حسب الخط",report.data?.by_route,[["name","الخط"],["waybills","بوالص"],["client_total","صافي إيراد مفوتر"],["returns_total","مرتجعات"],["in_transit_client_total","في الطريق"],["profit","الربح"]])}
      {table("حسب الحالة",report.data?.by_status,[["status_display","الحالة"],["waybills","بوالص"],["client_total","صافي إيراد مفوتر"],["in_transit_client_total","في الطريق"],["uninvoiced_client_total","مسلم غير مفوتر"],["deferred_cost","تكلفة مؤجلة"],["profit","الربح"]])}
      {table("ربح الفترة",report.data?.profit_by_period,[["period","الشهر"],["waybills","بوالص"],["client_total","صافي إيراد مفوتر"],["returns_total","مرتجعات"],["profit","الربح"]])}
      {table("بوالص مسلمة غير مفوترة",report.data?.uninvoiced_delivered,[["number","البوليصة"],["shipper_name","الشركة"],["owner_name","صاحب العربية"],["route","الخط"],["additions_subtotal","مجموع الإضافات"],["grand_total","الإجمالي"],["deferred_cost","تكلفة مؤجلة"]])}
      <Card title="الإيراد غير المفوتر والتكلفة المستحقة كما في تاريخ">
        <div className="form-grid"><DateField label="كما في" value={asOf} onChange={setAsOf}/></div>
        <ReportToolbar path="/logistics/reports/unbilled/" query={`company=${companyId ?? 0}&as_of=${asOf}`} disabled={!unbilled.data}/>
        {unbilled.loading?<Loading/>:unbilled.error?<ErrorBox message={unbilled.error}/>:<>
          {table("البوالص المسلمة غير المفوترة",unbilled.data?.rows,[["number","البوليصة"],["shipper_name","الشركة"],["owner_name","صاحب العربية"],["route","الخط"],["delivery_date","تاريخ التسليم"],["unbilled_revenue","إيراد غير مفوتر"],["accrued_cost","تكلفة مستحقة"],["profit","الربح"],["invoice_status","حالة الفاتورة"]])}
          <p className="muted">الإجمالي كما في {fmtDateDMY(asOf)}: إيراد غير مفوتر {money(unbilled.data?.totals?.unbilled_revenue)} — تكلفة مستحقة {money(unbilled.data?.totals?.accrued_cost)} — ربح {money(unbilled.data?.totals?.profit)}.</p>
          {unbilled.data?.gl?.available?<p className="muted">مطابقة الدفاتر: حساب {unbilled.data.gl.revenue_account.code} رصيده {money(unbilled.data.gl.revenue_account.balance)} وفرق المستندات {money(unbilled.data.gl.revenue_difference)}؛ حساب {unbilled.data.gl.receivable_account.code} رصيده {money(unbilled.data.gl.receivable_account.balance)} وفرق المستندات {money(unbilled.data.gl.receivable_difference)}.</p>:<p className="muted">{unbilled.data?.gl?.detail ?? "حسابا الاستحقاق غير مربوطين — اربطهما من دليل الحسابات."}</p>}
        </>}
      </Card>
      {table("تحصيل الشركات",report.data?.shipper_receivables,[["name","الشركة"],["invoiced","مفوتر"],["collected","محصّل"],["outstanding","متبقٍ"]])}
      {/* «أرصدة أصحاب العربيات» اتشالت من هنا (٢٧/١٢): المالك الوحيد
          لأرباح وأرصدة أصحاب العربيات هو «ربحية أصحاب العربيات»
          /reports/owner-profitability بفلتر صاحب عربية. */}
      {table("عهد السائقين",report.data?.driver_custody_balances,[["name","السائق"],["owner_name","صاحب العربية"],["balance","رصيد العهدة"]])}
    </>}
      {showPrint && (
        <TablePrintPreview
          source={printRef}
          docType="logistics_report"
          title="تقارير النقل"
          onClose={() => setShowPrint(false)}
        />
      )}
  </div>;
}
