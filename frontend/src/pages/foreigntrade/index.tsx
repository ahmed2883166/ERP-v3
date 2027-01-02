// شاشات نشاط «استيراد وتصدير»: الشحنات، الاعتمادات المستندية، البيانات
// الجمركية، وربحية الشحنة.
//
// المسارات (تُسجّل في App.tsx وnav.ts من المنسّق — لا تُلمس هنا):
//   /foreigntrade/shipments              قائمة الشحنات
//   /foreigntrade/shipments/new          شحنة جديدة
//   /foreigntrade/shipments/:id          تفاصيل الشحنة (بنود + تكاليف + إجراءات)
//   /foreigntrade/shipments/:id/edit     تعديل الشحنة
//   /foreigntrade/lcs                    الاعتمادات المستندية
//   /foreigntrade/lcs/new                اعتماد جديد
//   /foreigntrade/lcs/:id/edit           تعديل اعتماد
//   /foreigntrade/customs                البيانات الجمركية
//   /foreigntrade/profitability          ربحية الشحنة
//
// الجداول على معيار docs/ui-table-standard-ar.md: ثمانية أعمدة كحد أقصى،
// مبالغ بـfmtMoney داخل خلية .num، تواريخ dd/mm/yyyy بـfmtDateDMY، وحقول
// التاريخ كلها DateInput.
import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate, useParams, useSearchParams } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  apiPostNoBody,
  companyIdOf,
  fmtMoney,
  type Partner,
  type Product,
} from "../../api";
import { useAuth } from "../../auth";
import { Button } from "../../components/Button";
import { DateInput } from "../../components/DateInput";
import { ListFilters } from "../../components/ListFilters";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { SectionTabPanel, SectionTabs } from "../../components/SectionTabs";
import {
  Card,
  CreateLink,
  DataTable,
  ErrorBox,
  LoadError,
  Loading,
  PageHeader,
  StatusBadge,
  useLoad,
  type BadgeTone,
  type DataTableColumn,
} from "../../components/ui";
import { fmtDateDMY } from "../../dates";
import { usePermissions } from "../../permissions";
import { SearchSelect } from "../../components/SearchSelect";
import { ExtraOptions } from "../../components/ExtraOptions";

interface TradeShipment {
  id: number;
  branch: number | null;
  branch_name: string | null;
  number: string;
  display_number: string;
  direction: string;
  direction_display: string;
  supplier: number | null;
  supplier_name: string | null;
  reference: string;
  origin_country: string;
  arrival_port: string;
  bill_of_lading_no: string;
  shipping_date: string | null;
  arrival_date: string | null;
  exchange_rate: string;
  allocation_method: string;
  allocation_method_display: string;
  warehouse: number | null;
  warehouse_name: string | null;
  status: string;
  status_display: string;
  notes: string;
  /** قيد استلام الشحنة وقيد تسليم التصدير — يفتحان كارت القيد. */
  journal_entry?: number | null;
  delivery_journal_entry?: number | null;
  goods_value: string;
  costs_total: string;
  customs_duty: string;
  landed_total: string;
  total_quantity: string;
  lines_count: number;
  goods_in_transit_recognized?: boolean;
  supplier_advance_supported?: boolean;
  accounting_recognition_ar?: string;
  received_at: string | null;
}

interface TradeLine {
  id: number;
  shipment: number;
  product: number;
  product_name: string | null;
  description: string;
  quantity: string;
  unit_price: string;
  line_total_fc: string;
  line_total_egp: string;
  allocated_cost: string;
  landed_unit_cost: string;
  landed_total: string;
  sold_quantity: string;
  remaining_quantity: string;
  // بيانات التشغيلة: تُدخل للأصناف المتتبعة بالتشغيلة، ويُنشأ منها رصيد التشغيلة عند الاستلام.
  batch_number: string;
  production_date: string | null;
  expiry_date: string | null;
}

interface TradeCost {
  id: number;
  shipment: number;
  kind: string;
  kind_display: string;
  amount: string;
  reference: string;
  note: string;
}

interface LetterOfCredit {
  id: number;
  number: string;
  bank_name: string;
  supplier: number | null;
  supplier_name: string | null;
  shipment: number | null;
  shipment_number: string | null;
  amount: string;
  open_date: string | null;
  expiry_date: string | null;
  status: string;
  status_display: string;
  notes: string;
}

interface CustomsDeclaration {
  id: number;
  shipment: number;
  shipment_number: string | null;
  declaration_no: string;
  customs_office: string;
  declaration_date: string | null;
  declared_value: string;
  duty_amount: string;
  vat_amount: string;
  paid_duty: string;
  paid_vat: string;
  treasury_account?: number | null;
  duty_difference: string;
  status: string;
  status_display: string;
}

interface TreasuryAccountOption {
  id: number;
  name: string;
  kind?: string;
}

interface Profitability {
  shipment: number;
  number: string;
  status: string;
  goods_value: string;
  costs_total: string;
  customs_duty: string;
  landed_total: string;
  revenue: string;
  cogs: string;
  gross_profit: string;
  posted_invoices: number;
  draft_invoices: number;
  sold_quantity: string;
  remaining_quantity: string;
  customs_difference: string;
  as_of?: string | null;
  cogs_snapshot_difference?: string;
  cost_basis_ar?: string;
}

interface WarehouseOption {
  id: number;
  name: string;
}

const SHIPMENT_STATUS_BADGE: Record<string, { label: string; tone: BadgeTone }> = {
  DRAFT: { label: "مسودة", tone: "grey" },
  IN_TRANSIT: { label: "في الطريق", tone: "blue" },
  ARRIVED: { label: "وصلت", tone: "amber" },
  CLEARED: { label: "خلصت جمارك", tone: "green" },
  CLOSED: { label: "مقفولة", tone: "grey" },
  CANCELLED: { label: "ملغاة", tone: "red" },
};

const LC_STATUS_BADGE: Record<string, { label: string; tone: BadgeTone }> = {
  DRAFT: { label: "مسودة", tone: "grey" },
  OPEN: { label: "مفتوح", tone: "green" },
  AMENDED: { label: "معدّل", tone: "amber" },
  SETTLED: { label: "مسدّد", tone: "blue" },
  CANCELLED: { label: "ملغي", tone: "red" },
};

const CUSTOMS_STATUS_BADGE: Record<string, { label: string; tone: BadgeTone }> = {
  DRAFT: { label: "مسودة", tone: "grey" },
  POSTED: { label: "مرحّل", tone: "green" },
};

const SHIPMENT_STATUS_OPTIONS = [
  { value: "DRAFT", label: "مسودة" },
  { value: "IN_TRANSIT", label: "في الطريق" },
  { value: "ARRIVED", label: "وصلت" },
  { value: "CLEARED", label: "خلصت جمارك" },
  { value: "CLOSED", label: "مقفولة" },
  { value: "CANCELLED", label: "ملغاة" },
];

const COST_KINDS = [
  { value: "FREIGHT", label: "شحن دولي" },
  { value: "INSURANCE", label: "تأمين" },
  { value: "CUSTOMS", label: "رسوم جمركية" },
  { value: "PORT", label: "رسوم ميناء" },
  { value: "INLAND", label: "نقل داخلي" },
  { value: "OTHER", label: "أخرى" },
];

const ALLOCATION_METHODS = [
  { value: "VALUE", label: "بنسبة قيمة البند" },
  { value: "QUANTITY", label: "بالكمية" },
];

function shipmentBadge(status: string) {
  const badge = SHIPMENT_STATUS_BADGE[status] ?? { label: status, tone: "grey" as BadgeTone };
  return <StatusBadge tone={badge.tone}>{badge.label}</StatusBadge>;
}

function lcBadge(status: string) {
  const badge = LC_STATUS_BADGE[status] ?? { label: status, tone: "grey" as BadgeTone };
  return <StatusBadge tone={badge.tone}>{badge.label}</StatusBadge>;
}

function customsBadge(status: string) {
  const badge = CUSTOMS_STATUS_BADGE[status] ?? { label: status, tone: "grey" as BadgeTone };
  return <StatusBadge tone={badge.tone}>{badge.label}</StatusBadge>;
}

function dateCell(value: string | null) {
  return value ? fmtDateDMY(value) : "—";
}

function textCell(value: string | null | undefined) {
  return value && value.trim() ? value : "—";
}

/** أخطاء الحفظ تظهر نصًا عربيًا من الخادم بلا غلاف إنجليزي. */
function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "تعذّر تنفيذ العملية";
}

// ------------------------------------------------------------------ القائمة

export function TradeShipmentsPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [search, setSearch] = useState("");
  // كارت القيد المفتوح من رابط «قيد» تحت الحالة.
  const [journalFor, setJournalFor] = useState<number | null>(null);
  const [status, setStatus] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

  const query = [
    `company=${companyId ?? 0}`,
    search ? `search=${encodeURIComponent(search)}` : "",
    status ? `status=${status}` : "",
    dateFrom ? `date_from=${dateFrom}` : "",
    dateTo ? `date_to=${dateTo}` : "",
  ]
    .filter(Boolean)
    .join("&");
  const shipments = useLoad<TradeShipment[]>(
    () => apiGet<TradeShipment[]>(`/foreigntrade/shipments/?${query}`),
    [query],
  );

  const columns: DataTableColumn<TradeShipment>[] = [
    {
      key: "number",
      header: "رقم الشحنة",
      render: (row) => <Link to={`/foreigntrade/shipments/${row.id}`}>{row.display_number}</Link>,
    },
    { key: "supplier_name", header: "المورّد", render: (row) => textCell(row.supplier_name) },
    // بند ٥٨ (إعادة فحص ٢٤ ديسمبر): المرجع كان يُحفظ ولا يظهر في القائمة،
    // فمرجع مثل FT-UI يضيع أثره بعد الحفظ.
    { key: "reference", header: "المرجع", render: (row) => textCell(row.reference) },
    {
      key: "route",
      header: "من / إلى",
      render: (row) => textCell([row.origin_country, row.arrival_port].filter(Boolean).join(" → ")),
    },
    { key: "shipping_date", header: "تاريخ الشحن", render: (row) => dateCell(row.shipping_date) },
    { key: "arrival_date", header: "تاريخ الوصول", render: (row) => dateCell(row.arrival_date) },
    {
      key: "landed_total",
      header: "إجمالي التكلفة",
      numeric: true,
      render: (row) => fmtMoney(row.landed_total),
    },
    {
      key: "status",
      header: "الحالة",
      render: (row) => (
        <>
          {shipmentBadge(row.status)}
          {row.journal_entry ? (
            <div>
              <JournalInlineLink onClick={() => setJournalFor(row.journal_entry ?? null)} />
            </div>
          ) : null}
          {row.delivery_journal_entry ? (
            <div>
              <JournalInlineLink
                number="التسليم"
                onClick={() => setJournalFor(row.delivery_journal_entry ?? null)}
              />
            </div>
          ) : null}
        </>
      ),
    },
    {
      key: "actions",
      header: "إجراءات",
      render: (row) => (
        <Link className="btn btn-sm btn-outline-secondary" to={`/foreigntrade/shipments/${row.id}`}>
          تفاصيل
        </Link>
      ),
    },
  ];

  return (
    <div>
      <PageHeader
        title="الشحنات"
        subtitle="شحنات الاستيراد والتصدير: البوليصة والوصول وتجميع التكلفة الواقعة والاستلام"
      />
      <Card title="القائمة">
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="رقم الشحنة، البوليصة، المورّد…"
          statusOptions={SHIPMENT_STATUS_OPTIONS}
          status={status}
          onStatusChange={setStatus}
          showDates
          dateFrom={dateFrom}
          dateTo={dateTo}
          onDateFromChange={setDateFrom}
          onDateToChange={setDateTo}
          count={shipments.data?.length ?? null}
          extra={
            <CreateLink className="btn btn-primary btn-sm" to="/foreigntrade/shipments/new">
              + شحنة جديدة
            </CreateLink>
          }
        />
        <LoadError error={shipments.error} onRetry={shipments.retry} />
        {shipments.loading ? (
          <Loading />
        ) : (
          <DataTable
            columns={columns}
            rows={shipments.data ?? []}
            rowKey={(row) => row.id}
            emptyMessage="لا توجد شحنات بعد."
            tableClassName="table--mobile-cards"
          />
        )}
      </Card>
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد الشحنة" onClose={() => setJournalFor(null)} />
      )}
    </div>
  );
}

// ------------------------------------------------------------- إنشاء/تعديل

interface ShipmentFormState {
  direction: string;
  supplier: string;
  reference: string;
  origin_country: string;
  arrival_port: string;
  bill_of_lading_no: string;
  shipping_date: string;
  arrival_date: string;
  exchange_rate: string;
  allocation_method: string;
  warehouse: string;
  notes: string;
}

const EMPTY_SHIPMENT_FORM: ShipmentFormState = {
  direction: "IMPORT",
  supplier: "",
  reference: "",
  origin_country: "",
  arrival_port: "",
  bill_of_lading_no: "",
  shipping_date: "",
  arrival_date: "",
  exchange_rate: "1",
  allocation_method: "VALUE",
  warehouse: "",
  notes: "",
};

export function TradeShipmentFormPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const navigate = useNavigate();
  const params = useParams();
  const isNew = Boolean(useMatch("/foreigntrade/shipments/new"));
  const shipmentId = params.id ? Number(params.id) : null;

  const suppliers = useLoad<Partner[]>(
    () => apiGet<Partner[]>(`/partners/suppliers/?company=${companyId ?? 0}`),
    [companyId],
  );
  const warehouses = useLoad<WarehouseOption[]>(
    () => apiGet<WarehouseOption[]>(`/warehouses/warehouses/?company=${companyId ?? 0}`),
    [companyId],
  );
  const existing = useLoad<TradeShipment | null>(
    () =>
      shipmentId
        ? apiGet<TradeShipment>(`/foreigntrade/shipments/${shipmentId}/`)
        : Promise.resolve(null),
    [shipmentId],
  );

  const [form, setForm] = useState<ShipmentFormState | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const source = existing.data;
  const state: ShipmentFormState =
    form ??
    (source
      ? {
          direction: source.direction,
          supplier: source.supplier ? String(source.supplier) : "",
          reference: source.reference,
          origin_country: source.origin_country,
          arrival_port: source.arrival_port,
          bill_of_lading_no: source.bill_of_lading_no,
          shipping_date: source.shipping_date ?? "",
          arrival_date: source.arrival_date ?? "",
          exchange_rate: source.exchange_rate,
          allocation_method: source.allocation_method,
          warehouse: source.warehouse ? String(source.warehouse) : "",
          notes: source.notes,
        }
      : EMPTY_SHIPMENT_FORM);

  const set = (key: keyof ShipmentFormState, value: string) =>
    setForm({ ...state, [key]: value });

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const body: Record<string, unknown> = {
        direction: state.direction,
        supplier: state.supplier ? Number(state.supplier) : null,
        reference: state.reference,
        origin_country: state.origin_country,
        arrival_port: state.arrival_port,
        bill_of_lading_no: state.bill_of_lading_no,
        shipping_date: state.shipping_date || null,
        arrival_date: state.arrival_date || null,
        exchange_rate: state.exchange_rate || "1",
        allocation_method: state.allocation_method,
        warehouse: state.warehouse ? Number(state.warehouse) : null,
        notes: state.notes,
      };
      if (shipmentId) {
        const updated = await apiPatch<TradeShipment>(
          `/foreigntrade/shipments/${shipmentId}/`,
          body,
        );
        navigate(`/foreigntrade/shipments/${updated.id}`);
      } else {
        const created = await apiPost<TradeShipment>("/foreigntrade/shipments/", body);
        // بعد الحفظ نذهب للتفاصيل مباشرة: بنود الشحنة وتكاليفها تُضاف هناك.
        navigate(`/foreigntrade/shipments/${created.id}`);
      }
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  if (shipmentId && existing.loading) return <Loading />;

  return (
    <div>
      <PageHeader
        title={isNew ? "شحنة جديدة" : "تعديل الشحنة"}
        subtitle="بيانات الشحنة الأساسية — البنود وبنود التكلفة تُضاف من شاشة التفاصيل"
      />
      <ErrorBox message={error} />
      <Card title="بيانات الشحنة">
        <form className="form-grid" onSubmit={submit}>
          <label className="field">
            <span>الاتجاه *</span>
            <select value={state.direction} onChange={(e) => set("direction", e.target.value)}>
              <option value="IMPORT">استيراد</option>
              <option value="EXPORT">تصدير</option>
            </select>
          </label>
          <label className="field">
            <span>المورّد</span>
            <SearchSelect
              bare
              ariaLabel="المورّد"
              value={state.supplier}
              onChange={(v) => set("supplier", v)}
              emptyLabel="— اختر —"
              placeholder="اكتب الاسم أو الموبايل"
              options={(suppliers.data ?? []).map((supplier) => ({
                value: String(supplier.id),
                label: supplier.name,
                extra: [supplier.phone, supplier.tax_number].filter(Boolean).join(" "),
              }))}
            />
          </label>
          {/* خيارات إضافية (قرار ٢ يناير): مرجع الشحنة وبلد المنشأ والميناء
              والبوليصة وتواريخ الشحن/الوصول والملاحظات ثانوية — الاتجاه
              والمورّد وسعر الصرف وتوزيع التكلفة ومخزن الاستلام هي الأساسي. */}
          <label className="field">
            <span>سعر الصرف *</span>
            <input
              type="number"
              step="0.000001"
              min="0.000001"
              value={state.exchange_rate}
              onChange={(e) => set("exchange_rate", e.target.value)}
            />
          </label>
          <label className="field">
            <span>توزيع التكلفة</span>
            <select
              value={state.allocation_method}
              onChange={(e) => set("allocation_method", e.target.value)}
            >
              {ALLOCATION_METHODS.map((method) => (
                <option key={method.value} value={method.value}>
                  {method.label}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>مخزن الاستلام</span>
            <select value={state.warehouse} onChange={(e) => set("warehouse", e.target.value)}>
              <option value="">— المخزن الافتراضي للفرع —</option>
              {(warehouses.data ?? []).map((warehouse) => (
                <option key={warehouse.id} value={String(warehouse.id)}>
                  {warehouse.name}
                </option>
              ))}
            </select>
          </label>
          <ExtraOptions label="خيارات إضافية (بيانات الشحنة والمستندات)">
          <label className="field">
            <span>مرجع الشحنة</span>
            <input value={state.reference} onChange={(e) => set("reference", e.target.value)} />
          </label>
          <label className="field">
            <span>بلد المنشأ</span>
            <input
              value={state.origin_country}
              onChange={(e) => set("origin_country", e.target.value)}
            />
          </label>
          <label className="field">
            <span>ميناء الوصول</span>
            <input
              value={state.arrival_port}
              onChange={(e) => set("arrival_port", e.target.value)}
            />
          </label>
          <label className="field">
            <span>رقم البوليصة</span>
            <input
              value={state.bill_of_lading_no}
              onChange={(e) => set("bill_of_lading_no", e.target.value)}
            />
          </label>
          <label className="field">
            <span>تاريخ الشحن</span>
            <DateInput
              value={state.shipping_date}
              onChange={(value) => set("shipping_date", value)}
            />
          </label>
          <label className="field">
            <span>تاريخ الوصول</span>
            <DateInput value={state.arrival_date} onChange={(value) => set("arrival_date", value)} />
          </label>
          <label className="field">
            <span>ملاحظات</span>
            <textarea rows={3} value={state.notes} onChange={(e) => set("notes", e.target.value)} />
          </label>
          </ExtraOptions>
          <div className="form-actions">
            <Button type="submit" disabled={saving}>
              {saving ? "جارٍ الحفظ…" : "حفظ"}
            </Button>
            <Link className="btn btn-outline-secondary" to="/foreigntrade/shipments">
              رجوع للقائمة
            </Link>
          </div>
        </form>
      </Card>
    </div>
  );
}

// --------------------------------------------------------------- التفاصيل

/** أقسام شاشة الشحنة بالشكل الموحّد: رئيسية · بنود · قيود. */
const SHIPMENT_TABS = [
  { key: "main", label: "رئيسية" },
  { key: "lines", label: "بنود" },
  { key: "entries", label: "قيود" },
] as const;

type ShipmentTab = (typeof SHIPMENT_TABS)[number]["key"];

export function TradeShipmentDetailPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const params = useParams();
  const shipmentId = Number(params.id);
  const { hasPerm } = usePermissions();
  const [refreshKey, setRefreshKey] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [shipmentTab, setShipmentTab] = useState<ShipmentTab>("main");
  const [journalFor, setJournalFor] = useState<number | null>(null);

  const shipment = useLoad<TradeShipment>(
    () =>
      apiGet<TradeShipment>(`/foreigntrade/shipments/${shipmentId}/?company=${companyId ?? 0}`),
    [shipmentId, refreshKey],
  );
  const lines = useLoad<TradeLine[]>(
    () =>
      apiGet<TradeLine[]>(
        `/foreigntrade/shipment-lines/?company=${companyId ?? 0}&shipment=${shipmentId}`,
      ),
    [shipmentId, refreshKey],
  );
  const costs = useLoad<TradeCost[]>(
    () =>
      apiGet<TradeCost[]>(
        `/foreigntrade/shipment-costs/?company=${companyId ?? 0}&shipment=${shipmentId}`,
      ),
    [shipmentId, refreshKey],
  );
  const products = useLoad<Product[]>(
    () => apiGet<Product[]>(`/retail/products/?company=${companyId ?? 0}`),
    [companyId],
  );

  const [lineProduct, setLineProduct] = useState("");
  const [lineQuantity, setLineQuantity] = useState("");
  const [linePrice, setLinePrice] = useState("");
  const [lineBatchNumber, setLineBatchNumber] = useState("");
  const [lineProductionDate, setLineProductionDate] = useState("");
  const [lineExpiryDate, setLineExpiryDate] = useState("");
  const [costKind, setCostKind] = useState("FREIGHT");
  const [costAmount, setCostAmount] = useState("");
  const [costReference, setCostReference] = useState("");

  // الصنف المختار في نموذج البند: حقول التشغيلة تظهر له وحده.
  const selectedLineProduct = (products.data ?? []).find(
    (product) => String(product.id) === lineProduct,
  );

  const refresh = () => setRefreshKey((key) => key + 1);

  const runAction = async (name: string, request: () => Promise<unknown>) => {
    setBusy(name);
    setActionError(null);
    try {
      await request();
      refresh();
    } catch (err) {
      setActionError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  };

  const addLine = async (event: FormEvent) => {
    event.preventDefault();
    // حقول التشغيلة تُرسل للأصناف المتتبعة فقط — الخادم يرفضها على صنف غير متتبّع.
    const tracked = selectedLineProduct?.tracking_mode === "BATCH";
    await runAction("add-line", () =>
      apiPost("/foreigntrade/shipment-lines/", {
        shipment: shipmentId,
        product: Number(lineProduct),
        quantity: lineQuantity,
        unit_price: linePrice,
        batch_number: tracked ? lineBatchNumber : "",
        production_date: tracked ? lineProductionDate || null : null,
        expiry_date: tracked ? lineExpiryDate || null : null,
      }),
    );
    setLineProduct("");
    setLineQuantity("");
    setLinePrice("");
    setLineBatchNumber("");
    setLineProductionDate("");
    setLineExpiryDate("");
  };

  const addCost = async (event: FormEvent) => {
    event.preventDefault();
    await runAction("add-cost", () =>
      apiPost("/foreigntrade/shipment-costs/", {
        shipment: shipmentId,
        kind: costKind,
        amount: costAmount,
        reference: costReference,
      }),
    );
    setCostAmount("");
    setCostReference("");
  };

  const removeLine = (lineId: number) =>
    runAction(`line-${lineId}`, () => apiDelete(`/foreigntrade/shipment-lines/${lineId}/`));
  const removeCost = (costId: number) =>
    runAction(`cost-${costId}`, () => apiDelete(`/foreigntrade/shipment-costs/${costId}/`));

  if (shipment.loading) return <Loading />;
  if (!shipment.data) {
    return (
      <div>
        <LoadError error={shipment.error} onRetry={shipment.retry} />
        <Link className="btn btn-outline-secondary" to="/foreigntrade/shipments">
          رجوع للقائمة
        </Link>
      </div>
    );
  }

  const row = shipment.data;
  const isDraft = row.status === "DRAFT";
  const canEdit = hasPerm("foreigntrade:edit");
  const canPost = hasPerm("foreigntrade:post");
  // كل إجراء يظهر في حالته فقط: زر «شحن» على شحنة مستلمة يفتح باب خطأ
  // يرد عليه الخادم بالرفض، فلا داعي لعرضه أصلًا.
  const isReceived = Boolean(row.received_at);
  const isCancelled = row.status === "CANCELLED";
  const canEditData = canEdit && !isReceived && !isCancelled;
  const canDispatch = canPost && row.status === "DRAFT";
  const canArrive = canPost && (row.status === "DRAFT" || row.status === "IN_TRANSIT");
  const canReceive = canPost && !isReceived && (row.status === "ARRIVED" || row.status === "CLEARED");
  const canCancel = canEdit && !isReceived && !isCancelled;
  // ب7 (بند ١٩): العكس موجود في الخادم (`reverse-receipt`) ومحمي بحارس
  // استهلاك طبقات الشحنة، لكن الشاشة ما كان لها زر — فالخطأ في شحنة مستلمة
  // كان بلا مسار إلا من الـAPI. الزر هنا يعرض رسالة الحارس كما هي (رسالة
  // الخادم في ErrorBox) لأنها هي التي تشرح ما يجب عكسه أولًا.
  const canReverse = canPost && isReceived && !isCancelled;

  const lineColumns: DataTableColumn<TradeLine>[] = [
    {
      key: "product",
      header: "الصنف",
      // التشغيلة تظهر تحت اسم الصنف نفسه: الحقول الخاصة بالمتتبّع تبقى
      // في صفّه وحده، ولا تضيف عمودين فارغين لكل بند عادي.
      render: (item) =>
        item.batch_number || item.expiry_date ? (
          <div>
            <div>{textCell(item.product_name)}</div>
            <div className="muted">
              {[
                item.batch_number ? `تشغيلة ${item.batch_number}` : "",
                item.expiry_date ? `تنتهي ${fmtDateDMY(item.expiry_date)}` : "",
              ]
                .filter(Boolean)
                .join(" — ")}
            </div>
          </div>
        ) : (
          textCell(item.product_name)
        ),
    },
    { key: "quantity", header: "الكمية", numeric: true, render: (item) => fmtMoney(item.quantity) },
    {
      key: "unit_price",
      header: "سعر الوحدة",
      numeric: true,
      render: (item) => fmtMoney(item.unit_price),
    },
    {
      key: "line_total_egp",
      header: "قيمة البند (ج.م)",
      numeric: true,
      render: (item) => fmtMoney(item.line_total_egp),
    },
    {
      key: "allocated_cost",
      header: "تكلفة موزعة",
      numeric: true,
      render: (item) => fmtMoney(item.allocated_cost),
    },
    {
      key: "landed_unit_cost",
      header: "تكلفة الوحدة الواقعة",
      numeric: true,
      render: (item) => fmtMoney(item.landed_unit_cost),
    },
    {
      key: "remaining_quantity",
      header: "المتبقي للبيع",
      numeric: true,
      render: (item) => fmtMoney(item.remaining_quantity),
    },
    ...(isDraft && canEdit
      ? [
          {
            key: "actions",
            header: "إجراءات",
            render: (item: TradeLine) => (
              <Button
                size="sm"
                variant="outline-danger"
                disabled={busy === `line-${item.id}`}
                onClick={() => void removeLine(item.id)}
              >
                حذف
              </Button>
            ),
          },
        ]
      : []),
  ];

  const costColumns: DataTableColumn<TradeCost>[] = [
    { key: "kind", header: "نوع التكلفة", render: (item) => item.kind_display },
    {
      key: "amount",
      header: "المبلغ (ج.م)",
      numeric: true,
      render: (item) => fmtMoney(item.amount),
    },
    { key: "reference", header: "المرجع", render: (item) => textCell(item.reference) },
    ...(isDraft && canEdit
      ? [
          {
            key: "actions",
            header: "إجراءات",
            render: (item: TradeCost) => (
              <Button
                size="sm"
                variant="outline-danger"
                disabled={busy === `cost-${item.id}`}
                onClick={() => void removeCost(item.id)}
              >
                حذف
              </Button>
            ),
          },
        ]
      : []),
  ];

  return (
    <div>
      <PageHeader
        title={`شحنة ${row.display_number}`}
        subtitle={`${row.direction_display} — ${textCell(row.supplier_name)}`}
      />
      <ErrorBox message={actionError} />
      <SectionTabs
        tabs={SHIPMENT_TABS}
        active={shipmentTab}
        onChange={setShipmentTab}
        idPrefix="trade-shipment"
        ariaLabel="أقسام الشحنة"
      />
      <SectionTabPanel tab="main" active={shipmentTab === "main"} idPrefix="trade-shipment">
      <Card title="بيانات الشحنة">
        <div className="form-grid">
          <div>
            <span className="muted">الحالة</span>
            <div>{shipmentBadge(row.status)}</div>
          </div>
          <div>
            <span className="muted">بلد المنشأ</span>
            <div>{textCell(row.origin_country)}</div>
          </div>
          <div>
            <span className="muted">ميناء الوصول</span>
            <div>{textCell(row.arrival_port)}</div>
          </div>
          <div>
            <span className="muted">رقم البوليصة</span>
            <div>{textCell(row.bill_of_lading_no)}</div>
          </div>
          <div>
            <span className="muted">تاريخ الشحن</span>
            <div>{dateCell(row.shipping_date)}</div>
          </div>
          <div>
            <span className="muted">تاريخ الوصول</span>
            <div>{dateCell(row.arrival_date)}</div>
          </div>
          <div>
            <span className="muted">سعر الصرف</span>
            <div className="num">{fmtMoney(row.exchange_rate)}</div>
          </div>
          <div>
            <span className="muted">مخزن الاستلام</span>
            <div>{textCell(row.warehouse_name)}</div>
          </div>
          <div>
            <span className="muted">قيمة البضاعة</span>
            <div className="num">{fmtMoney(row.goods_value)}</div>
          </div>
          <div>
            <span className="muted">بنود التكلفة</span>
            <div className="num">{fmtMoney(row.costs_total)}</div>
          </div>
          <div>
            <span className="muted">الرسم الجمركي</span>
            <div className="num">{fmtMoney(row.customs_duty)}</div>
          </div>
          <div>
            <span className="muted">إجمالي التكلفة الواقعة</span>
            <div className="num">{fmtMoney(row.landed_total)}</div>
          </div>
        </div>
        {row.accounting_recognition_ar ? (
          <p className="muted" style={{ marginTop: "0.5rem" }}>
            {row.accounting_recognition_ar}
          </p>
        ) : null}
        <div className="form-actions">
          {canEditData && (
            <Link
              className="btn btn-outline-secondary"
              to={`/foreigntrade/shipments/${row.id}/edit`}
            >
              تعديل البيانات
            </Link>
          )}
          {canEditData && (
            <Button
              variant="outline-primary"
              disabled={busy === "allocate"}
              onClick={() =>
                void runAction("allocate", () =>
                  apiPost(`/foreigntrade/shipments/${row.id}/allocate/`, {}),
                )
              }
            >
              توزيع التكلفة
            </Button>
          )}
          {canDispatch && (
            <Button
              variant="outline-primary"
              disabled={busy === "dispatch"}
              onClick={() =>
                void runAction("dispatch", () =>
                  apiPost(`/foreigntrade/shipments/${row.id}/dispatch/`, {}),
                )
              }
            >
              شحن
            </Button>
          )}
          {canArrive && (
            <Button
              variant="outline-primary"
              disabled={busy === "arrive"}
              onClick={() =>
                void runAction("arrive", () =>
                  apiPost(`/foreigntrade/shipments/${row.id}/arrive/`, {}),
                )
              }
            >
              وصول
            </Button>
          )}
          {canReceive && (
            <Button
              disabled={busy === "receive"}
              onClick={() =>
                void runAction("receive", () =>
                  apiPost(`/foreigntrade/shipments/${row.id}/receive/`, {}),
                )
              }
            >
              {row.received_at ? "تم الاستلام" : "استلام المخزون"}
            </Button>
          )}
          {canReverse && (
            <Button
              variant="outline-danger"
              disabled={busy === "reverse"}
              onClick={() => {
                // نفس نمط باقي الشاشات (InvoiceDetail): إلغاء الطلب = لا طلب،
                // وسبب فاضي = رسالة ولا يُرسل شيء.
                const reason = window.prompt("سبب عكس الاستلام؟ يُسجَّل في سجل التدقيق.", "");
                if (reason === null) return;
                if (!reason.trim()) {
                  setActionError("اكتب سبب عكس الاستلام أولًا.");
                  return;
                }
                void runAction("reverse", () =>
                  apiPost(`/foreigntrade/shipments/${row.id}/reverse-receipt/`, {
                    reason: reason.trim(),
                  }),
                );
              }}
            >
              عكس الاستلام
            </Button>
          )}
          {canCancel && (
            <Button
              variant="outline-danger"
              disabled={busy === "cancel"}
              onClick={() =>
                void runAction("cancel", () =>
                  apiPost(`/foreigntrade/shipments/${row.id}/cancel/`, {}),
                )
              }
            >
              إلغاء الشحنة
            </Button>
          )}
          <Link
            className="btn btn-outline-secondary"
            to={`/foreigntrade/profitability?shipment=${row.id}`}
          >
            ربحية الشحنة
          </Link>
          <Link className="btn btn-outline-secondary" to="/foreigntrade/shipments">
            رجوع للقائمة
          </Link>
        </div>
      </Card>
      </SectionTabPanel>

      <SectionTabPanel tab="lines" active={shipmentTab === "lines"} idPrefix="trade-shipment">
      <Card title="بنود الشحنة">
        {lines.loading ? (
          <Loading />
        ) : (
          <DataTable
            columns={lineColumns}
            rows={lines.data ?? []}
            rowKey={(item) => item.id}
            emptyMessage="لا توجد بنود بعد."
            tableClassName="table--mobile-cards"
          />
        )}
        {isDraft && canEdit && (
          <form className="form-grid" onSubmit={addLine}>
            <label className="field">
              <span>الصنف *</span>
              <SearchSelect
                bare
                required
                ariaLabel="الصنف"
                value={lineProduct}
                onChange={setLineProduct}
                emptyLabel="— اختر —"
                placeholder="اسم الصنف أو كوده"
                options={(products.data ?? []).map((product) => ({
                  value: String(product.id),
                  label: product.name,
                  code: product.sku,
                }))}
              />
            </label>
            <label className="field">
              <span>الكمية *</span>
              <input
                type="number"
                step="0.001"
                min="0.001"
                value={lineQuantity}
                onChange={(e) => setLineQuantity(e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span>سعر الوحدة (عملة الشحنة) *</span>
              <input
                type="number"
                step="0.01"
                min="0"
                value={linePrice}
                onChange={(e) => setLinePrice(e.target.value)}
                required
              />
            </label>
            {selectedLineProduct?.tracking_mode === "BATCH" && (
              <>
                <label className="field">
                  <span>رقم التشغيلة *</span>
                  <input
                    value={lineBatchNumber}
                    onChange={(e) => setLineBatchNumber(e.target.value)}
                    required
                  />
                </label>
                <label className="field">
                  <span>تاريخ الإنتاج</span>
                  <DateInput value={lineProductionDate} onChange={setLineProductionDate} />
                </label>
                <label className="field">
                  <span>تاريخ الصلاحية *</span>
                  <DateInput value={lineExpiryDate} onChange={setLineExpiryDate} required />
                </label>
              </>
            )}
            <div className="form-actions">
              <Button type="submit" disabled={busy === "add-line"}>
                إضافة بند
              </Button>
            </div>
          </form>
        )}
      </Card>

      <Card title="بنود التكلفة">
        {costs.loading ? (
          <Loading />
        ) : (
          <DataTable
            columns={costColumns}
            rows={costs.data ?? []}
            rowKey={(item) => item.id}
            emptyMessage="لا توجد بنود تكلفة بعد."
            tableClassName="table--mobile-cards"
          />
        )}
        {isDraft && canEdit && (
          <form className="form-grid" onSubmit={addCost}>
            <label className="field">
              <span>النوع *</span>
              <select value={costKind} onChange={(e) => setCostKind(e.target.value)}>
                {COST_KINDS.map((kind) => (
                  <option key={kind.value} value={kind.value}>
                    {kind.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>المبلغ (ج.م) *</span>
              <input
                type="number"
                step="0.01"
                min="0"
                value={costAmount}
                onChange={(e) => setCostAmount(e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span>المرجع</span>
              <input value={costReference} onChange={(e) => setCostReference(e.target.value)} />
            </label>
            <div className="form-actions">
              <Button type="submit" disabled={busy === "add-cost"}>
                إضافة تكلفة
              </Button>
            </div>
          </form>
        )}
      </Card>
      </SectionTabPanel>

      <SectionTabPanel tab="entries" active={shipmentTab === "entries"} idPrefix="trade-shipment">
        <Card title="قيود الشحنة">
          <div className="d-flex flex-column gap-2">
            <div>
              <span className="muted">قيد الشحنة: </span>
              {row.journal_entry ? (
                <JournalInlineLink onClick={() => setJournalFor(row.journal_entry ?? null)} />
              ) : (
                <span className="muted">— لسه ما اتولدش —</span>
              )}
            </div>
            <div>
              <span className="muted">قيد التسليم: </span>
              {row.delivery_journal_entry ? (
                <JournalInlineLink onClick={() => setJournalFor(row.delivery_journal_entry ?? null)} />
              ) : (
                <span className="muted">— لسه ما اتولدش —</span>
              )}
            </div>
            <p className="muted small" style={{ margin: 0 }}>
              قيود التخليص الجمركي على مستند الإقرار نفسه (شاشة التخليص)، لا على الشحنة.
            </p>
          </div>
        </Card>
      </SectionTabPanel>
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد الشحنة" onClose={() => setJournalFor(null)} />
      )}
    </div>
  );
}

// ---------------------------------------------------- الاعتمادات المستندية

export function TradeLettersOfCreditPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const navigate = useNavigate();
  const params = useParams();
  const isNew = Boolean(useMatch("/foreigntrade/lcs/new"));
  const editingId = params.id ? Number(params.id) : null;
  const [refreshKey, setRefreshKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const letters = useLoad<LetterOfCredit[]>(
    () => apiGet<LetterOfCredit[]>(`/foreigntrade/letters-of-credit/?company=${companyId ?? 0}`),
    [companyId, refreshKey],
  );
  const suppliers = useLoad<Partner[]>(
    () => apiGet<Partner[]>(`/partners/suppliers/?company=${companyId ?? 0}`),
    [companyId],
  );
  const shipments = useLoad<TradeShipment[]>(
    () => apiGet<TradeShipment[]>(`/foreigntrade/shipments/?company=${companyId ?? 0}`),
    [companyId],
  );
  const existing = useLoad<LetterOfCredit | null>(
    () =>
      editingId
        ? apiGet<LetterOfCredit>(`/foreigntrade/letters-of-credit/${editingId}/`)
        : Promise.resolve(null),
    [editingId],
  );

  const [form, setForm] = useState<Record<string, string> | null>(null);
  const record = existing.data;
  const state: Record<string, string> = form ?? {
    number: record?.number ?? "",
    bank_name: record?.bank_name ?? "",
    supplier: record?.supplier ? String(record.supplier) : "",
    shipment: record?.shipment ? String(record.shipment) : "",
    amount: record?.amount ?? "",
    open_date: record?.open_date ?? "",
    expiry_date: record?.expiry_date ?? "",
    status: record?.status ?? "OPEN",
    notes: record?.notes ?? "",
  };
  const set = (key: string, value: string) => setForm({ ...state, [key]: value });

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const body: Record<string, unknown> = {
        number: state.number,
        bank_name: state.bank_name,
        supplier: state.supplier ? Number(state.supplier) : null,
        shipment: state.shipment ? Number(state.shipment) : null,
        amount: state.amount || "0",
        open_date: state.open_date || null,
        expiry_date: state.expiry_date || null,
        status: state.status,
        notes: state.notes,
      };
      if (editingId) {
        await apiPatch(`/foreigntrade/letters-of-credit/${editingId}/`, body);
      } else {
        await apiPost("/foreigntrade/letters-of-credit/", body);
      }
      setForm(null);
      navigate("/foreigntrade/lcs");
      setRefreshKey((key) => key + 1);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const columns: DataTableColumn<LetterOfCredit>[] = [
    { key: "number", header: "رقم الاعتماد" },
    { key: "bank_name", header: "البنك" },
    { key: "supplier_name", header: "المورّد", render: (row) => textCell(row.supplier_name) },
    { key: "amount", header: "المبلغ", numeric: true, render: (row) => fmtMoney(row.amount) },
    { key: "open_date", header: "تاريخ الفتح", render: (row) => dateCell(row.open_date) },
    { key: "expiry_date", header: "تاريخ الانتهاء", render: (row) => dateCell(row.expiry_date) },
    { key: "status", header: "الحالة", render: (row) => lcBadge(row.status) },
    {
      key: "actions",
      header: "إجراءات",
      render: (row) => (
        <Link className="btn btn-sm btn-outline-secondary" to={`/foreigntrade/lcs/${row.id}/edit`}>
          تعديل
        </Link>
      ),
    },
  ];

  return (
    <div>
      <PageHeader
        title="الاعتمادات المستندية"
        subtitle="متابعة الاعتمادات البنكية — أداة متابعة بلا قيود محاسبية، القيد وقت السداد"
      />
      {(isNew || editingId) && (
        <Card title={isNew ? "اعتماد جديد" : "تعديل الاعتماد"}>
          <ErrorBox message={error} />
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>رقم الاعتماد *</span>
              <input value={state.number} onChange={(e) => set("number", e.target.value)} required />
            </label>
            <label className="field">
              <span>البنك *</span>
              <input
                value={state.bank_name}
                onChange={(e) => set("bank_name", e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span>المورّد</span>
              <SearchSelect
                bare
                ariaLabel="المورّد"
                value={state.supplier}
                onChange={(v) => set("supplier", v)}
                emptyLabel="— اختر —"
                placeholder="اكتب الاسم أو الموبايل"
                options={(suppliers.data ?? []).map((supplier) => ({
                  value: String(supplier.id),
                  label: supplier.name,
                  extra: [supplier.phone, supplier.tax_number].filter(Boolean).join(" "),
                }))}
              />
            </label>
            <label className="field">
              <span>الشحنة</span>
              <select value={state.shipment} onChange={(e) => set("shipment", e.target.value)}>
                <option value="">— بلا شحنة —</option>
                {(shipments.data ?? []).map((shipment) => (
                  <option key={shipment.id} value={String(shipment.id)}>
                    {shipment.display_number}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>المبلغ *</span>
              <input
                type="number"
                step="0.01"
                min="0"
                value={state.amount}
                onChange={(e) => set("amount", e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span>تاريخ الفتح</span>
              <DateInput value={state.open_date} onChange={(value) => set("open_date", value)} />
            </label>
            <label className="field">
              <span>تاريخ الانتهاء</span>
              <DateInput
                value={state.expiry_date}
                onChange={(value) => set("expiry_date", value)}
              />
            </label>
            <label className="field">
              <span>الحالة</span>
              <select value={state.status} onChange={(e) => set("status", e.target.value)}>
                {Object.entries(LC_STATUS_BADGE).map(([value, badge]) => (
                  <option key={value} value={value}>
                    {badge.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>ملاحظات</span>
              <textarea
                rows={2}
                value={state.notes}
                onChange={(e) => set("notes", e.target.value)}
              />
            </label>
            <div className="form-actions">
              <Button type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/foreigntrade/lcs">
                رجوع للقائمة
              </Link>
            </div>
          </form>
        </Card>
      )}

      <Card title="القائمة">
        <CreateLink className="btn btn-primary btn-sm" to="/foreigntrade/lcs/new">
          + اعتماد جديد
        </CreateLink>
        <LoadError error={letters.error} onRetry={letters.retry} />
        {letters.loading ? (
          <Loading />
        ) : (
          <DataTable
            columns={columns}
            rows={letters.data ?? []}
            rowKey={(row) => row.id}
            emptyMessage="لا توجد اعتمادات بعد."
            tableClassName="table--mobile-cards"
          />
        )}
      </Card>
    </div>
  );
}

// ------------------------------------------------------- البيانات الجمركية

const EMPTY_CUSTOMS_FORM: Record<string, string> = {
  shipment: "",
  declaration_no: "",
  customs_office: "",
  declaration_date: "",
  declared_value: "",
  duty_amount: "",
  vat_amount: "",
  paid_duty: "",
  paid_vat: "",
  treasury_account: "",
};

export function TradeCustomsPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const { hasPerm } = usePermissions();
  const [refreshKey, setRefreshKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [form, setForm] = useState<Record<string, string>>(EMPTY_CUSTOMS_FORM);
  // خزائن الشركة (صندوق/بنك) لاختيار حساب سداد البيان — لا حساب مخمَّن.
  const treasuryAccounts = useLoad<TreasuryAccountOption[]>(
    () => apiGet<TreasuryAccountOption[]>(`/treasury/accounts/?company=${companyId ?? 0}`),
    [companyId],
  );

  const declarations = useLoad<CustomsDeclaration[]>(
    () => apiGet<CustomsDeclaration[]>(`/foreigntrade/customs/?company=${companyId ?? 0}`),
    [companyId, refreshKey],
  );
  const shipments = useLoad<TradeShipment[]>(
    () => apiGet<TradeShipment[]>(`/foreigntrade/shipments/?company=${companyId ?? 0}`),
    [companyId],
  );

  const set = (key: string, value: string) => setForm({ ...form, [key]: value });

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await apiPost("/foreigntrade/customs/", {
        shipment: Number(form.shipment),
        declaration_no: form.declaration_no,
        customs_office: form.customs_office,
        declaration_date: form.declaration_date || null,
        declared_value: form.declared_value || "0",
        duty_amount: form.duty_amount || "0",
        vat_amount: form.vat_amount || "0",
        paid_duty: form.paid_duty || "0",
        paid_vat: form.paid_vat || "0",
        // حساب السداد: المدفوع فعلًا يُقيَّد على هذه الخزينة/البنك تحديدًا.
        treasury_account: form.treasury_account ? Number(form.treasury_account) : null,
      });
      setForm(EMPTY_CUSTOMS_FORM);
      setRefreshKey((key) => key + 1);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const postDeclaration = async (id: number) => {
    setError(null);
    try {
      await apiPostNoBody(`/foreigntrade/customs/${id}/post/`);
      setRefreshKey((key) => key + 1);
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  const columns: DataTableColumn<CustomsDeclaration>[] = [
    {
      key: "shipment",
      header: "الشحنة",
      render: (row) => (
        <Link to={`/foreigntrade/shipments/${row.shipment}`}>
          {row.shipment_number ?? "فتح الشحنة"}
        </Link>
      ),
    },
    { key: "declaration_no", header: "رقم البيان", render: (row) => textCell(row.declaration_no) },
    { key: "declaration_date", header: "التاريخ", render: (row) => dateCell(row.declaration_date) },
    {
      key: "duty_amount",
      header: "الرسم المستحق",
      numeric: true,
      render: (row) => fmtMoney(row.duty_amount),
    },
    {
      key: "paid_duty",
      header: "الرسم المدفوع",
      numeric: true,
      render: (row) => fmtMoney(row.paid_duty),
    },
    {
      key: "duty_difference",
      header: "الفرق",
      numeric: true,
      render: (row) => fmtMoney(row.duty_difference),
    },
    {
      key: "vat_amount",
      header: "ضريبة الاستيراد",
      numeric: true,
      render: (row) => fmtMoney(row.vat_amount),
    },
    { key: "status", header: "الحالة", render: (row) => customsBadge(row.status) },
  ];

  const draftRows = (declarations.data ?? []).filter((row) => row.status === "DRAFT");

  return (
    <div>
      <PageHeader
        title="البيانات الجمركية"
        subtitle="الرسم المستحق يدخل تكلفة الشحنة، والمدفوع فعلًا (رسم وضريبة) يُقيَّد نقدًا من حساب السداد المختار، والباقي يبقى مستحقًا"
      />
      <ErrorBox message={error} />
      <Card title="بيان جديد">
        <form className="form-grid" onSubmit={submit}>
          <label className="field">
            <span>الشحنة *</span>
            <select value={form.shipment} onChange={(e) => set("shipment", e.target.value)} required>
              <option value="">— اختر —</option>
              {(shipments.data ?? [])
                .filter((shipment) => !shipment.received_at)
                .map((shipment) => (
                  <option key={shipment.id} value={String(shipment.id)}>
                    {shipment.display_number}
                  </option>
                ))}
            </select>
          </label>
          <label className="field">
            <span>رقم البيان</span>
            <input
              value={form.declaration_no}
              onChange={(e) => set("declaration_no", e.target.value)}
            />
          </label>
          <label className="field">
            <span>المكتب الجمركي</span>
            <input
              value={form.customs_office}
              onChange={(e) => set("customs_office", e.target.value)}
            />
          </label>
          <label className="field">
            <span>تاريخ البيان</span>
            <DateInput
              value={form.declaration_date}
              onChange={(value) => set("declaration_date", value)}
            />
          </label>
          <label className="field">
            <span>القيمة المصرّح بها</span>
            <input
              type="number"
              step="0.01"
              min="0"
              value={form.declared_value}
              onChange={(e) => set("declared_value", e.target.value)}
            />
          </label>
          <label className="field">
            <span>الرسم الجمركي المستحق *</span>
            <input
              type="number"
              step="0.01"
              min="0"
              value={form.duty_amount}
              onChange={(e) => set("duty_amount", e.target.value)}
              required
            />
          </label>
          <label className="field">
            <span>ضريبة القيمة المضافة *</span>
            <input
              type="number"
              step="0.01"
              min="0"
              value={form.vat_amount}
              onChange={(e) => set("vat_amount", e.target.value)}
              required
            />
          </label>
          <label className="field">
            <span>الرسم المدفوع</span>
            <input
              type="number"
              step="0.01"
              min="0"
              value={form.paid_duty}
              onChange={(e) => set("paid_duty", e.target.value)}
            />
          </label>
          <label className="field">
            <span>الضريبة المدفوعة</span>
            <input
              type="number"
              step="0.01"
              min="0"
              value={form.paid_vat}
              onChange={(e) => set("paid_vat", e.target.value)}
            />
          </label>
          <label className="field">
            <span>حساب السداد (خزينة/بنك)</span>
            <select
              value={form.treasury_account}
              onChange={(e) => set("treasury_account", e.target.value)}
            >
              <option value="">— بلا سداد —</option>
              {(treasuryAccounts.data ?? []).map((account) => (
                <option key={account.id} value={account.id}>
                  {account.name}
                </option>
              ))}
            </select>
            <small>مطلوب عند الترحيل لو فيه مبلغ مدفوع.</small>
          </label>
          <div className="form-actions">
            <Button type="submit" disabled={saving}>
              {saving ? "جارٍ الحفظ…" : "حفظ البيان"}
            </Button>
          </div>
        </form>
      </Card>

      <Card title="القائمة">
        <LoadError error={declarations.error} onRetry={declarations.retry} />
        {declarations.loading ? (
          <Loading />
        ) : (
          <DataTable
            columns={columns}
            rows={declarations.data ?? []}
            rowKey={(row) => row.id}
            emptyMessage="لا توجد بيانات جمركية بعد."
            tableClassName="table--mobile-cards"
          />
        )}
        {hasPerm("foreigntrade:post") && draftRows.length > 0 && (
          <div className="form-actions">
            {draftRows.map((row) => (
              <Button
                key={row.id}
                size="sm"
                variant="outline-primary"
                onClick={() => void postDeclaration(row.id)}
              >
                {row.declaration_no ? `ترحيل ${row.declaration_no}` : "ترحيل البيان"}
              </Button>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
}

// ---------------------------------------------------------- ربحية الشحنة

export function TradeProfitabilityPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [searchParams] = useSearchParams();
  // الشحنة تصل من رابط شاشة التفاصيل (?shipment=12)، والاختيار اليدوي يغلبها بعدها.
  const [shipmentId, setShipmentId] = useState(searchParams.get("shipment") ?? "");
  const [asOf, setAsOf] = useState("");

  const shipments = useLoad<TradeShipment[]>(
    () => apiGet<TradeShipment[]>(`/foreigntrade/shipments/?company=${companyId ?? 0}`),
    [companyId],
  );
  const report = useLoad<Profitability | null>(
    () =>
      shipmentId
        ? apiGet<Profitability>(
            `/foreigntrade/shipments/${shipmentId}/profitability/${asOf ? `?as_of=${asOf}` : ""}`,
          )
        : Promise.resolve(null),
    [shipmentId, asOf],
  );

  const data = report.data;

  return (
    <div>
      <PageHeader
        title="ربحية الشحنة"
        subtitle="إيراد الفواتير المرحّلة ناقص تكلفة الكمية المباعة بتكلفتها الواقعة"
      />
      <Card title="اختيار الشحنة">
        <label className="field">
          <span>الشحنة</span>
          <select
            value={shipmentId}
            onChange={(e) => setShipmentId(e.target.value)}
            disabled={shipments.loading}
          >
            <option value="">— اختر شحنة —</option>
            {(shipments.data ?? []).map((shipment) => (
              <option key={shipment.id} value={String(shipment.id)}>
                {shipment.display_number} — {textCell(shipment.supplier_name)}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>تاريخ قطع الربحية (اختياري)</span>
          <DateInput value={asOf} onChange={(v) => setAsOf(v)} />
        </label>
        {/* قائمة فاضية بلا تفسير كانت تُقرأ كعيب: تحميل فاشل أو لا شحنات —
            كل حالة لها نصها بدل خانة اختيار صامتة. */}
        <LoadError error={shipments.error} onRetry={shipments.retry} />
        {shipments.loading ? (
          <p className="muted">جارٍ تحميل الشحنات…</p>
        ) : (shipments.data?.length ?? 0) === 0 && !shipments.error ? (
          <p className="muted">لا توجد شحنات بعد — أنشئ شحنة أولًا لعرض ربحيتها.</p>
        ) : null}
      </Card>
      <LoadError error={report.error} onRetry={report.retry} />
      {report.loading && <Loading />}
      {data && (
        <Card title={`نتيجة الشحنة ${data.number}`}>
          <div className="form-grid">
            <div>
              <span className="muted">قيمة البضاعة</span>
              <div className="num">{fmtMoney(data.goods_value)}</div>
            </div>
            <div>
              <span className="muted">بنود التكلفة</span>
              <div className="num">{fmtMoney(data.costs_total)}</div>
            </div>
            <div>
              <span className="muted">الرسم الجمركي</span>
              <div className="num">{fmtMoney(data.customs_duty)}</div>
            </div>
            <div>
              <span className="muted">إجمالي التكلفة الواقعة</span>
              <div className="num">{fmtMoney(data.landed_total)}</div>
            </div>
            <div>
              <span className="muted">الإيراد (فواتير مرحّلة)</span>
              <div className="num">{fmtMoney(data.revenue)}</div>
            </div>
            <div>
              <span className="muted">تكلفة المبيعات</span>
              <div className="num">{fmtMoney(data.cogs)}</div>
            </div>
            <div>
              <span className="muted">مجمل الربح</span>
              <div className="num">{fmtMoney(data.gross_profit)}</div>
            </div>
            <div>
              <span className="muted">الفرق الجمركي</span>
              <div className="num">{fmtMoney(data.customs_difference)}</div>
            </div>
            <div>
              <span className="muted">الكمية المباعة</span>
              <div className="num">{fmtMoney(data.sold_quantity)}</div>
            </div>
            <div>
              <span className="muted">الكمية المتبقية</span>
              <div className="num">{fmtMoney(data.remaining_quantity)}</div>
            </div>
            <div>
              <span className="muted">فواتير البيع المرحّلة</span>
              <div className="num">{Number(data.posted_invoices).toLocaleString("en-US")}</div>
            </div>
            <div>
              <span className="muted">فواتير البيع المسودة</span>
              <div className="num">{Number(data.draft_invoices).toLocaleString("en-US")}</div>
            </div>
            <div>
              <span className="muted">فرق لقطة التكلفة عن الواقعة الحالية</span>
              <div className="num">{fmtMoney(data.cogs_snapshot_difference ?? "0")}</div>
            </div>
          </div>
          {data.cost_basis_ar ? <p className="muted">{data.cost_basis_ar}</p> : null}
          <div className="form-actions">
            <Link
              className="btn btn-outline-secondary"
              to={`/foreigntrade/shipments/${data.shipment}`}
            >
              فتح الشحنة
            </Link>
          </div>
        </Card>
      )}
    </div>
  );
}

/** الشاشات الست في خريطة واحدة — يستوردها المنسّق في App.tsx. */
export const foreigntradePages = {
  shipments: TradeShipmentsPage,
  shipmentForm: TradeShipmentFormPage,
  shipmentDetail: TradeShipmentDetailPage,
  lettersOfCredit: TradeLettersOfCreditPage,
  customs: TradeCustomsPage,
  profitability: TradeProfitabilityPage,
};

export type { TradeShipment, TradeLine, TradeCost, LetterOfCredit, CustomsDeclaration };
