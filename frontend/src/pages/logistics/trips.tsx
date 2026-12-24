// الرحلات ومصروفاتها + ربحية الرحلات وتكلفة الكيلومتر.
// المصروف يُرحَّل قيده في الخادم (خدمة post_trip_expense): من الخزينة أو على
// المصروفات المستحقة، والإيصال مرفق على المصروف نفسه. الإيراد رقم إداري على
// الرحلة (الفاتورة الضريبية تُصدر من المبيعات)، فالتقرير يقابل الإيراد
// المسجّل بالمصروفات المرحّلة فقط.
import { useEffect, useState, type FormEvent } from "react";
import { apiGet, apiPost, companyIdOf, fmtMoney, type Account, type TreasuryAccount } from "../../api";
import { fmtDateDMY, todayISO } from "../../dates";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { AttachmentsCard } from "../../components/Attachments";
import {
  Card,
  DataTable,
  ErrorBox,
  Loading,
  PageHeader,
  StatusBadge,
  useLoad,
  type BadgeTone,
  type DataTableColumn,
} from "../../components/ui";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";

type Row = Record<string, unknown>;
const asRows = (v: unknown): Row[] => (Array.isArray(v) ? (v as Row[]) : (((v as { results?: Row[] } | null)?.results) ?? []));
/** كل رقم في الشاشة عبر fmtMoney من api.ts — لا toFixed ولا toLocaleString. */
const money = (v: unknown) => (v === null || v === undefined || v === "" ? "—" : fmtMoney(Number(v)));
const pct = (v: unknown) => (v === null || v === undefined || v === "" ? "—" : `${fmtMoney(Number(v))}%`);
const text = (v: unknown) => (v === null || v === undefined || v === "" ? "—" : String(v));
const today = () => todayISO();

const KIND_LABELS: Record<string, string> = {
  FUEL: "وقود",
  MAINTENANCE: "صيانة",
  TIRES: "إطارات",
  TOLLS: "رسوم طريق",
  DRIVER: "سائق",
  OTHER: "أخرى",
};

/** ملخص مصروفات الرحلة: الأنواع غير الصفرية فقط، وإلا «بلا مصروفات». */
function kindSummary(kinds: Row): string {
  const parts = Object.entries(KIND_LABELS)
    .map(([key, label]) => ({ label, value: Number(kinds[key] ?? 0) }))
    .filter((item) => item.value > 0)
    .map((item) => `${item.label} ${fmtMoney(item.value)}`);
  return parts.length > 0 ? parts.join(" · ") : "بلا مصروفات";
}

const TRIP_TONES: Record<string, BadgeTone> = {
  COMPLETED: "green",
  IN_PROGRESS: "amber",
  PLANNED: "grey",
  CANCELLED: "red",
};

function Select({
  label,
  value,
  onChange,
  options,
  required,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: { id: number | string; name: string }[];
  required?: boolean;
}) {
  return (
    <label>
      {label}
      <select required={required} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">اختر…</option>
        {options.map((o) => (
          <option key={o.id} value={o.id}>
            {o.name}
          </option>
        ))}
      </select>
    </label>
  );
}

function Field({
  label,
  value,
  onChange,
  type = "text",
  required,
  step,
  min,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  type?: string;
  required?: boolean;
  step?: string;
  min?: string;
}) {
  return (
    <label>
      {label}
      <input
        required={required}
        type={type}
        step={step}
        min={min}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  );
}
function DateField({ label, value, onChange, required }: { label: string; value: string; onChange: (v: string) => void; required?: boolean }) {
  return <label>{label}<DateInput value={value} onChange={onChange} required={required} /></label>;
}

/** أدوات مشتركة: الشركة والمركبات والسائقون والخزائن والتنبيهات. */
function useTripData() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const q = `company=${companyId ?? 0}`;
  const vehicles = useLoad<Row[]>(() => apiGet(`/logistics/vehicles/?${q}`), [companyId]);
  const drivers = useLoad<Row[]>(() => apiGet(`/logistics/drivers/?${q}`), [companyId]);
  const customers = useLoad<Row[]>(() => apiGet(`/partners/customers/?${q}`), [companyId]);
  const treasury = useLoad<TreasuryAccount[]>(() => apiGet(`/treasury/accounts/?${q}`), [companyId]);
  const defaults = useLoad<Row>(() => apiGet(`/logistics/trip-expenses/defaults/?${q}`), [companyId]);
  const alerts = useLoad<Row>(() => apiGet(`/logistics/vehicle-alerts/?${q}`), [companyId]);
  const accounts = useLoad<Account[]>(() => apiGet(`/accounting/accounts/?${q}`), [companyId]);
  return { companyId, q, vehicles, drivers, customers, treasury, defaults, alerts, accounts };
}

/* ---- أعمدة الجداول (كل الأرقام عبر money/pct أي fmtMoney) ---- */
const TRIP_COLUMNS = (onSelect: (row: Row) => void): DataTableColumn<Row>[] => [
  { key: "trip_date", label: "التاريخ", render: (r) => fmtDateDMY(r.trip_date as string) },
  { key: "vehicle_plate", label: "المركبة" },
  {
    // «السائق» نزل سطرًا ثانويًا تحت الخط: عمودان كانا يخرجان الجدول عن
    // الحاوية عند 1024.
    key: "route",
    label: "الخط",
    emphasis: "name",
    render: (t) => `${text(t.origin)} → ${text(t.destination)}`,
    secondary: (t) => text(t.driver_display),
  },
  { key: "revenue", label: "الإيراد", num: true, render: (t) => money(t.revenue) },
  { key: "distance_km", label: "المسافة (كم)", num: true, render: (t) => money(t.distance_km) },
  {
    key: "status",
    label: "الحالة",
    render: (t) => (
      <StatusBadge tone={TRIP_TONES[String(t.status)] ?? "grey"}>{text(t.status_display)}</StatusBadge>
    ),
  },
  {
    key: "actions",
    label: "مصروفات الرحلة",
    render: (t) => (
      <Button variant="outline-primary" size="sm" type="button" onClick={() => onSelect(t)}>
        المصروفات
      </Button>
    ),
  },
];

const EXPENSE_COLUMNS = (
  canReverse: boolean,
  onReverse: (row: Row) => void,
): DataTableColumn<Row>[] => [
  { key: "expense_date", label: "التاريخ", render: (r) => fmtDateDMY(r.expense_date as string) },
  { key: "kind_display", label: "النوع", wrap: true },
  { key: "description", label: "البيان", wrap: true },
  { key: "amount", label: "المبلغ", num: true, render: (row) => money(row.amount) },
  {
    key: "account",
    label: "الحساب",
    wrap: true,
    render: (row) => `${text(row.account_code)} — ${text(row.account_name)}`,
  },
  { key: "payment_source_display", label: "الدفع", wrap: true },
  {
    key: "owner_name",
    label: "الصاحب (للربط فقط)",
    wrap: true,
    render: (row) => text(row.owner_name) || "—",
  },
  { key: "odometer_km", label: "العداد (كم)", num: true, render: (row) => money(row.odometer_km) },
  {
    key: "status",
    label: "الحالة",
    render: (row) => (
      <StatusBadge tone={row.status === "REVERSED" ? "red" : "green"}>{text(row.status_display)}</StatusBadge>
    ),
  },
  {
    key: "actions",
    label: "عكس",
    render: (row) =>
      canReverse && row.status === "POSTED" ? (
        <Button variant="outline-danger" size="sm" type="button" onClick={() => onReverse(row)}>
          عكس
        </Button>
      ) : null,
  },
];

const TOTAL_COLUMNS: DataTableColumn<Row>[] = [
  { key: "trips", label: "الرحلات", num: true, render: (r) => money(r.trips) },
  { key: "vehicles", label: "العربيات", num: true, render: (r) => money(r.vehicles) },
  { key: "revenue", label: "الإيراد المسجّل", num: true, render: (r) => money(r.revenue) },
  { key: "expenses_total", label: "المصروفات المرحّلة", num: true, render: (r) => money(r.expenses_total) },
  {
    key: "profit",
    label: "الربح / الخسارة",
    num: true,
    render: (r) => (
      <StatusBadge tone={Number(r.profit ?? 0) < 0 ? "red" : "green"}>{money(r.profit)}</StatusBadge>
    ),
  },
  { key: "margin_percent", label: "هامش الربح %", num: true, render: (r) => pct(r.margin_percent) },
  { key: "distance_km", label: "المسافة (كم)", num: true, render: (r) => money(r.distance_km) },
  { key: "cost_per_km", label: "تكلفة الكيلومتر", num: true, render: (r) => money(r.cost_per_km) },
];

const BY_TRIP_COLUMNS: DataTableColumn<Row>[] = [
  { key: "trip_date", label: "التاريخ", render: (r) => fmtDateDMY(r.trip_date as string) },
  {
    key: "vehicle_plate",
    label: "المركبة والخط",
    wrap: true,
    render: (r) => (
      <>
        <div>{text(r.vehicle_plate)}</div>
        <div className="muted" style={{ fontSize: "0.78rem" }}>
          {text(r.route)}
        </div>
      </>
    ),
  },
  { key: "revenue", label: "الإيراد", num: true, render: (r) => money(r.revenue) },
  {
    key: "expenses_total",
    label: "المصروفات (بالتفصيل)",
    num: true,
    wrap: true,
    render: (r) => (
      <div style={{ maxWidth: "9rem" }}>
        <div>{money(r.expenses_total)}</div>
        <div className="muted" style={{ fontSize: "0.78rem", fontWeight: 400, whiteSpace: "normal" }}>
          {kindSummary((r.expenses_by_kind ?? {}) as Row)}
        </div>
      </div>
    ),
  },
  {
    key: "profit",
    label: "الربح / الخسارة",
    num: true,
    render: (r) => <StatusBadge tone={Number(r.profit) < 0 ? "red" : "green"}>{money(r.profit)}</StatusBadge>,
  },
  { key: "margin_percent", label: "الهامش %", num: true, render: (r) => pct(r.margin_percent) },
  { key: "distance_km", label: "كم", num: true, render: (r) => money(r.distance_km) },
  { key: "cost_per_km", label: "تكلفة/كم", num: true, render: (r) => money(r.cost_per_km) },
];

const BY_VEHICLE_COLUMNS: DataTableColumn<Row>[] = [
  {
    key: "plate_number",
    label: "العربية",
    wrap: true,
    render: (r) => (
      <>
        <div>{text(r.plate_number)}</div>
        <div className="muted" style={{ fontSize: "0.78rem" }}>
          {text(r.model)}
        </div>
      </>
    ),
  },
  { key: "trips", label: "رحلات", num: true, render: (r) => money(r.trips) },
  { key: "revenue", label: "الإيراد", num: true, render: (r) => money(r.revenue) },
  { key: "expenses_total", label: "المصروفات", num: true, render: (r) => money(r.expenses_total) },
  {
    key: "profit",
    label: "الربح",
    num: true,
    render: (r) => <StatusBadge tone={Number(r.profit) < 0 ? "red" : "green"}>{money(r.profit)}</StatusBadge>,
  },
  { key: "distance_km", label: "كم", num: true, render: (r) => money(r.distance_km) },
  {
    key: "cost_per_km",
    label: "تكلفة الكيلومتر",
    num: true,
    render: (r) => (r.cost_per_km === null ? "بلا مسافة مسجّلة" : money(r.cost_per_km)),
  },
  { key: "fuel_cost_per_km", label: "وقود/كم", num: true, render: (r) => money(r.fuel_cost_per_km) },
];

export function TripsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const data = useTripData();
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const trips = useLoad<Row[]>(() => apiGet(`/logistics/trips/?company=${companyId ?? 0}`), [companyId]);
  const [tripForm, setTripForm] = useState({
    vehicle: "",
    driver: "",
    customer: "",
    origin: "",
    destination: "",
    trip_date: today(),
    status: "COMPLETED",
    revenue: "",
    distance_km: "",
  });
  const [selected, setSelected] = useState<Row | null>(null);
  const [expenseForm, setExpenseForm] = useState({
    kind: "FUEL",
    amount: "",
    expense_date: today(),
    description: "",
    payment_source: "TREASURY",
    treasury_account: "",
    account: "",
    odometer_km: "",
  });
  const expenseUrl = selected
    ? `/logistics/trip-expenses/?company=${companyId ?? 0}&trip=${selected.id}`
    : null;
  const expenses = useLoad<Row[]>(
    () => (expenseUrl ? apiGet(expenseUrl) : Promise.resolve([])),
    [expenseUrl],
  );
  // مرفقات الرحلة تخص مصروفًا بعينه: كانت مثبّتة على أول مصروف دائمًا
  // رغم أن النص يقول «اختر المصروف»، فصورة إيصال مصروف تُرفع على غيره.
  const [attachmentExpense, setAttachmentExpense] = useState("");
  useEffect(() => {
    const rows = asRows(expenses.data);
    setAttachmentExpense(rows.length ? String(rows[0].id) : "");
  }, [expenses.data]);
  const canCreate = hasPerm("logistics:create");
  const canPost = hasPerm("logistics:post");
  const canReverse = hasPerm("logistics:reverse");

  const run = async (
    fn: () => Promise<unknown>,
    message: string | (() => string),
    reload?: () => Promise<unknown>,
  ) => {
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      await fn();
      if (reload) await reload();
      // الرسالة قد تعتمد على رد الخادم (تحذير owner_warning) فتُحسب بعده.
      setNotice(typeof message === "function" ? message() : message);
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر الحفظ");
    } finally {
      setBusy(false);
    }
  };

  const reloadTrips = async () => {
    trips.setData(asRows(await apiGet(`/logistics/trips/?company=${companyId ?? 0}`)));
  };
  const reloadExpenses = async () => {
    if (expenseUrl) expenses.setData(asRows(await apiGet(expenseUrl)));
  };

  const createTrip = (e: FormEvent) => {
    e.preventDefault();
    void run(
      () =>
        apiPost("/logistics/trips/", {
          vehicle: Number(tripForm.vehicle),
          driver: tripForm.driver ? Number(tripForm.driver) : null,
          customer: tripForm.customer ? Number(tripForm.customer) : null,
          origin: tripForm.origin,
          destination: tripForm.destination,
          trip_date: tripForm.trip_date || null,
          status: tripForm.status,
          revenue: tripForm.revenue || "0",
          distance_km: tripForm.distance_km || "0",
        }),
      "تم حفظ الرحلة",
      reloadTrips,
    );
  };

  const createExpense = (e: FormEvent) => {
    e.preventDefault();
    if (!selected) return;
    // تحذير الخادم (مستحق بلا صاحب عربية) يُعرض مع رسالة النجاح بدل ما يضيع.
    let warning = "";
    void run(
      async () => {
        const created = (await apiPost("/logistics/trip-expenses/", {
          trip: Number(selected.id),
          kind: expenseForm.kind,
          amount: expenseForm.amount,
          expense_date: expenseForm.expense_date || today(),
          description: expenseForm.description,
          payment_source: expenseForm.payment_source,
          treasury_account:
            expenseForm.payment_source === "TREASURY" && expenseForm.treasury_account
              ? Number(expenseForm.treasury_account)
              : null,
          account: expenseForm.account ? Number(expenseForm.account) : null,
          odometer_km: expenseForm.odometer_km || null,
        })) as Row;
        warning = typeof created?.owner_warning === "string" ? created.owner_warning : "";
      },
      () => (warning ? `تم تسجيل المصروف وترحيل قيده — ${warning}` : "تم تسجيل المصروف وترحيل قيده"),
      async () => {
        await reloadExpenses();
        // إجمالي مصروفات الرحلة في الجدول الأعلى لا يتحدث إلا بإعادة تحميله.
        await reloadTrips();
      },
    );
  };

  const reverseExpense = (row: Row) => {
    if (!window.confirm("عكس المصروف؟ سيُردّ قيده وحركة الخزينة إن كان مدفوعًا منها.")) return;
    void run(
      () => apiPost(`/logistics/trip-expenses/${row.id}/reverse/`, {}),
      "تم عكس المصروف",
      reloadExpenses,
    );
  };

  const vehicleOptions = (data.vehicles.data ?? []).map((v) => ({
    id: v.id as number,
    name: `${v.plate_number}${v.vehicle_type ? ` — ${v.vehicle_type}` : ""}`,
  }));
  const driverOptions = (data.drivers.data ?? []).map((d) => ({ id: d.id as number, name: String(d.name) }));
  const customerOptions = (data.customers.data ?? []).map((c) => ({ id: c.id as number, name: String(c.name) }));
  const treasuryOptions = (data.treasury.data ?? []).map((t) => ({ id: t.id, name: `${t.name} (${money(t.current_balance)})` }));
  const expenseAccounts = (data.accounts.data ?? []).filter((a) => a.kind === "expense" || a.kind === "EXPENSE");
  const defaultAccount = data.defaults.data?.account as Row | null | undefined;

  return (
    <div>
      <PageHeader
        title="الرحلات ومصروفاتها"
        subtitle="كل رحلة بإيرادها المسجّل ومسافتها ومصروفاتها المرحّلة (وقود، صيانة، إطارات، رسوم، سائق، أخرى) مع صورة الإيصال."
      />
      <ErrorBox message={error} />
      {notice && <div className="success-box">{notice}</div>}

      {(data.alerts.data?.alerts as Row[] | undefined)?.length ? (
        <Card title="تنبيهات العربيات">
          <ul className="muted">
            {((data.alerts.data?.alerts as Row[]) ?? []).map((a, i) => (
              <li key={i}>
                <StatusBadge tone={a.severity === "danger" ? "red" : "amber"}>{String(a.plate_number)}</StatusBadge>{" "}
                {String(a.title)} — {String(a.detail)}
              </li>
            ))}
          </ul>
        </Card>
      ) : null}

      {canCreate && (
        <Card title="رحلة جديدة">
          <form className="form-grid" onSubmit={createTrip}>
            <Select
              label="المركبة"
              required
              value={tripForm.vehicle}
              onChange={(v) => setTripForm({ ...tripForm, vehicle: v })}
              options={vehicleOptions}
            />
            <Select
              label="السائق"
              value={tripForm.driver}
              onChange={(v) => setTripForm({ ...tripForm, driver: v })}
              options={driverOptions}
            />
            <Select
              label="العميل"
              value={tripForm.customer}
              onChange={(v) => setTripForm({ ...tripForm, customer: v })}
              options={customerOptions}
            />
            <Field label="من" required value={tripForm.origin} onChange={(v) => setTripForm({ ...tripForm, origin: v })} />
            <Field
              label="إلى"
              required
              value={tripForm.destination}
              onChange={(v) => setTripForm({ ...tripForm, destination: v })}
            />
            <DateField
              label="تاريخ الرحلة"
              value={tripForm.trip_date}
              onChange={(v) => setTripForm({ ...tripForm, trip_date: v })}
            />
            <label>
              الحالة
              <select value={tripForm.status} onChange={(e) => setTripForm({ ...tripForm, status: e.target.value })}>
                <option value="PLANNED">مخططة</option>
                <option value="IN_PROGRESS">جارية</option>
                <option value="COMPLETED">مكتملة</option>
                <option value="CANCELLED">ملغاة</option>
              </select>
            </label>
            <Field
              label="إيراد الرحلة"
              type="number"
              step="0.01"
              min="0"
              value={tripForm.revenue}
              onChange={(v) => setTripForm({ ...tripForm, revenue: v })}
            />
            <Field
              label="المسافة (كم)"
              type="number"
              step="0.1"
              min="0"
              value={tripForm.distance_km}
              onChange={(v) => setTripForm({ ...tripForm, distance_km: v })}
            />
            <Button variant="primary" type="submit" disabled={busy}>
              حفظ الرحلة
            </Button>
          </form>
        </Card>
      )}

      <Card title="الرحلات">
        {trips.loading ? (
          <Loading />
        ) : (
          <DataTable
            columns={TRIP_COLUMNS(setSelected)}
            rows={asRows(trips.data)}
            rowKey={(t) => String(t.id)}
            empty="لا توجد رحلات بعد."
          />
        )}
      </Card>

      {selected && (
        <Card title={`مصروفات الرحلة ${text(selected.origin)} → ${text(selected.destination)}`}>
          {canPost && (
            <form className="form-grid" onSubmit={createExpense}>
              <label>
                النوع
                <select value={expenseForm.kind} onChange={(e) => setExpenseForm({ ...expenseForm, kind: e.target.value })}>
                  {Object.entries(KIND_LABELS).map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
              <Field
                label="المبلغ"
                type="number"
                step="0.01"
                required
                value={expenseForm.amount}
                onChange={(v) => setExpenseForm({ ...expenseForm, amount: v })}
              />
              <DateField
                label="التاريخ"
                value={expenseForm.expense_date}
                onChange={(v) => setExpenseForm({ ...expenseForm, expense_date: v })}
              />
              <Field
                label="البيان"
                value={expenseForm.description}
                onChange={(v) => setExpenseForm({ ...expenseForm, description: v })}
              />
              <label>
                طريقة الدفع
                <select
                  value={expenseForm.payment_source}
                  onChange={(e) => setExpenseForm({ ...expenseForm, payment_source: e.target.value })}
                >
                  <option value="TREASURY">من الخزينة</option>
                  <option value="ACCRUED">مستحق (دفعه السائق/صاحب العربية)</option>
                </select>
              </label>
              {expenseForm.payment_source === "TREASURY" && (
                <Select
                  label="حساب الخزينة"
                  required
                  value={expenseForm.treasury_account}
                  onChange={(v) => setExpenseForm({ ...expenseForm, treasury_account: v })}
                  options={treasuryOptions}
                />
              )}
              {expenseAccounts.length > 0 && (
                <Select
                  label="حساب المصروف"
                  value={expenseForm.account}
                  onChange={(v) => setExpenseForm({ ...expenseForm, account: v })}
                  options={expenseAccounts.map((a) => ({ id: a.id, name: `${a.code} — ${a.name_ar}` }))}
                />
              )}
              <Field
                label="قراءة العداد (كم)"
                type="number"
                step="0.1"
                value={expenseForm.odometer_km}
                onChange={(v) => setExpenseForm({ ...expenseForm, odometer_km: v })}
              />
              <Button variant="primary" type="submit" disabled={busy}>
                تسجيل المصروف
              </Button>
              <p className="muted">
                يُرحَّل على {defaultAccount ? `${defaultAccount.code} — ${defaultAccount.name}` : "الحساب المختار"}؛ وغياب ربط
                «مصروفات الرحلات» يوقف الحفظ برسالة تسمّي الربط الناقص.
              </p>
            </form>
          )}
          {expenses.loading ? (
            <Loading />
          ) : (
            <DataTable
              columns={EXPENSE_COLUMNS(canReverse, reverseExpense)}
              rows={asRows(expenses.data)}
              rowKey={(row) => String(row.id)}
              empty="لا توجد مصروفات مسجّلة على هذه الرحلة بعد."
            />
          )}
          <p className="muted">المرفقات (صورة الإيصال) على المصروف نفسه — اختر المصروف ثم ارفع صورته.</p>
          {asRows(expenses.data).length > 0 && (
            <label className="field" style={{ maxWidth: 420, marginBottom: "0.5rem" }}>
              <span>مرفقات أي مصروف؟</span>
              <select value={attachmentExpense} onChange={(e) => setAttachmentExpense(e.target.value)}>
                {asRows(expenses.data).map((row) => (
                  <option key={String(row.id)} value={String(row.id)}>
                    {`${text(row.kind)} — ${money(row.amount)} — ${fmtDateDMY(String(row.expense_date ?? ""))}`}
                  </option>
                ))}
              </select>
            </label>
          )}
          {attachmentExpense && (
            <AttachmentsCard
              model="logistics.tripexpense"
              objectId={Number(attachmentExpense)}
              title="إيصال المصروف المحدد"
            />
          )}
        </Card>
      )}
    </div>
  );
}

export function TripProfitabilityPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const query = `company=${companyId ?? 0}${dateFrom ? `&date_from=${dateFrom}` : ""}${dateTo ? `&date_to=${dateTo}` : ""}`;
  const report = useLoad<Row>(() => apiGet(`/logistics/reports/trip-profitability/?${query}`), [query]);
  const totals = (report.data?.totals ?? {}) as Row;
  const byTrip = asRows(report.data?.by_trip);
  const byVehicle = asRows(report.data?.by_vehicle);

  return (
    <div>
      <PageHeader
        title="ربحية الرحلات وتكلفة الكيلومتر"
        subtitle="الإيراد المسجّل على الرحلة مقابل مصروفاتها المرحّلة — ربح أو خسارة لكل رحلة ولكل عربية، وتكلفة الكيلومتر."
      />
      <Card title="الفترة">
        <div className="form-grid">
          <DateField label="من" value={dateFrom} onChange={setDateFrom} />
          <DateField label="إلى" value={dateTo} onChange={setDateTo} />
        </div>
      </Card>
      {report.loading ? (
        <Loading />
      ) : report.error ? (
        <ErrorBox message={report.error} />
      ) : (
        <>
          <Card title="إجمالي الفترة">
            <DataTable
              columns={TOTAL_COLUMNS}
              rows={[totals]}
              rowKey={() => "totals"}
              empty="لا توجد بيانات بعد."
            />
            {report.data?.basis_note ? <p className="muted">{String(report.data.basis_note)}</p> : null}
          </Card>

          <Card title="ربحية كل رحلة">
            <DataTable
              columns={BY_TRIP_COLUMNS}
              rows={byTrip}
              rowKey={(row) => String(row.id)}
              empty="لا توجد رحلات في هذه الفترة."
            />
          </Card>

          <Card title="تكلفة الكيلومتر لكل عربية">
            <DataTable
              columns={BY_VEHICLE_COLUMNS}
              rows={byVehicle}
              rowKey={(row) => String(row.vehicle_id)}
              empty="لا توجد عربيات لها رحلات أو مصروفات في هذه الفترة."
            />
            <p className="muted">
              تكلفة الكيلومتر = المصروفات المرحّلة ÷ المسافة المسجّلة على رحلات العربية في الفترة. العربية بلا مسافة تظهر
              بلا تكلفة/كم حتى تُسجَّل مسافتها.
            </p>
          </Card>
        </>
      )}
    </div>
  );
}
