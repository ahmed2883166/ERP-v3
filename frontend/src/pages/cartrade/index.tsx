// شاشات تجارة العربيات — قائمة السيارات واستلام الشراء والبيع، والمصاريف،
// والحجوزات، وتقرير الربحية.
//
// كل شاشة تقرأ من مسارات الموديول نفسها (/cartrade/...) بلا قوائم مكرّرة في
// الواجهة: الأصناف والعملاء وحسابات الخزينة والفروع تُقرأ من مصادرها.
import { useEffect, useState } from "react";
import { apiGet, apiPost, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import {
  Card,
  ErrorBox,
  Loading,
  PageHeader,
  useLoad,
} from "../../components/ui";
import { DateInput } from "../../components/DateInput";
import { isoToDMYInput } from "../../dates";
import { useBusyGuard } from "../../hooks/useBusyGuard";

type Row = Record<string, any>;

const VEHICLE_STATUS: Record<string, string> = {
  AVAILABLE: "متاحة",
  RESERVED: "محجوزة",
  SOLD: "مباعة",
  CANCELLED: "ملغاة",
};

const EXPENSE_KINDS: Record<string, string> = {
  LOADING: "تحميل",
  TRANSPORT: "نقل",
  LICENSE: "ترخيص",
  REPAIR: "إصلاح",
  BODYWORK: "سمكرة ودهان",
  INSURANCE: "تأمين",
  OTHER: "أخرى",
};

const EXPENSE_STATUS: Record<string, string> = {
  DRAFT: "مسودة",
  POSTED: "مرحّل",
  REVERSED: "معكوس",
};

const RESERVATION_STATUS: Record<string, string> = {
  ACTIVE: "فعّال",
  CANCELLED: "ملغى",
  CONVERTED: "محول لبيع",
};

function today(): string {
  return new Date().toISOString().slice(0, 10);
}

function Field({
  label,
  value,
  onChange,
  type = "text",
  required,
  placeholder,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  type?: string;
  required?: boolean;
  placeholder?: string;
}) {
  return (
    <label>
      {label}
      <input
        type={type}
        required={required}
        placeholder={placeholder}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  );
}

/** خانة تاريخ موحّدة: تُعرض وتُكتب يوم/شهر/سنة بدل صيغة المتصفح mm/dd/yyyy. */
function DateField({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (iso: string) => void;
}) {
  return (
    <label>
      {label}
      <DateInput value={value} onChange={onChange} />
    </label>
  );
}

function Picker({
  label,
  value,
  onChange,
  options,
  required,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: { id: number; label: string }[];
  required?: boolean;
}) {
  return (
    <label>
      {label}
      <select
        required={required}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      >
        <option value="">— اختر —</option>
        {options.map((o) => (
          <option key={o.id} value={o.id}>
            {o.label}
          </option>
        ))}
      </select>
    </label>
  );
}

function useLookups() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const branches = useLoad<Row[]>(
    () => apiGet(`/core/branches/?company=${companyId ?? 0}`),
    [companyId],
  );
  const products = useLoad<Row[]>(
    () => apiGet(`/retail/products/?company=${companyId ?? 0}`),
    [companyId],
  );
  const customers = useLoad<Row[]>(
    () => apiGet(`/partners/customers/?company=${companyId ?? 0}`),
    [companyId],
  );
  const suppliers = useLoad<Row[]>(
    () => apiGet(`/partners/suppliers/?company=${companyId ?? 0}`),
    [companyId],
  );
  const accounts = useLoad<Row[]>(
    () => apiGet(`/treasury/accounts/?company=${companyId ?? 0}`),
    [companyId],
  );
  return { companyId, branches, products, customers, suppliers, accounts };
}

/** السيارات: القائمة + إضافة عربية + استلام شراء + بيع. */
export function CartradeVehiclesPage() {
  const { companyId, branches, products, customers, suppliers, accounts } =
    useLookups();
  const vehicles = useLoad<Row[]>(
    () => apiGet(`/cartrade/vehicles/?company=${companyId ?? 0}`),
    [companyId],
  );
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const { busy, guard } = useBusyGuard();

  const [form, setForm] = useState({
    branch: "",
    product: "",
    chassis_number: "",
    make: "",
    model_name: "",
    year: "",
    color: "",
    sale_price_asked: "",
  });
  const [receive, setReceive] = useState({
    supplier: "",
    supplier_name: "",
    purchase_date: today(),
    unit_cost: "",
  });
  const [sell, setSell] = useState({
    customer: "",
    sale_price: "",
    sale_date: today(),
    payment_method: "CASH",
    treasury_account: "",
  });

  const rows = vehicles.data ?? [];
  const current = rows.find((r) => Number(r.id) === selected) ?? null;
  const serialProducts = (products.data ?? []).filter(
    (p) => p.tracking_mode === "SERIAL",
  );

  const createVehicle = () =>
    guard(async () => {
      setError(null);
      setNotice(null);
      try {
        await apiPost("/cartrade/vehicles/", {
          branch: Number(form.branch),
          product: Number(form.product),
          chassis_number: form.chassis_number.trim(),
          make: form.make.trim(),
          model_name: form.model_name.trim(),
          year: form.year ? Number(form.year) : null,
          color: form.color.trim(),
          sale_price_asked: form.sale_price_asked
            ? Number(form.sale_price_asked)
            : 0,
        });
        setNotice("تمت إضافة العربية.");
        setForm({
          ...form,
          chassis_number: "",
          make: "",
          model_name: "",
          year: "",
          color: "",
          sale_price_asked: "",
        });
        vehicles.retry();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    });

  const receivePurchase = () =>
    guard(async () => {
      if (!current) return;
      setError(null);
      setNotice(null);
      try {
        await apiPost(`/cartrade/vehicles/${current.id}/receive/`, {
          supplier: receive.supplier ? Number(receive.supplier) : null,
          supplier_name: receive.supplier_name.trim(),
          purchase_date: receive.purchase_date,
          unit_cost: Number(receive.unit_cost),
        });
        setNotice("تم استلام شراء العربية وترحيله.");
        vehicles.retry();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    });

  const sellVehicle = () =>
    guard(async () => {
      if (!current) return;
      setError(null);
      setNotice(null);
      try {
        await apiPost(`/cartrade/vehicles/${current.id}/sell/`, {
          customer: Number(sell.customer),
          sale_price: Number(sell.sale_price),
          sale_date: sell.sale_date,
          payment_method: sell.payment_method,
          treasury_account: sell.treasury_account
            ? Number(sell.treasury_account)
            : null,
        });
        setNotice("تم بيع العربية وترحيل الفاتورة.");
        vehicles.retry();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    });

  return (
    <>
      <PageHeader
        title="السيارات"
        subtitle="عربيات النشاط: الشراء والاستلام والبيع"
      />
      <ErrorBox message={error} />
      {notice ? <div className="success-box">{notice}</div> : null}

      <Card title="إضافة عربية">
        <div className="form-grid form-grid-4">
          <Picker
            label="الفرع"
            required
            value={form.branch}
            onChange={(v) => setForm({ ...form, branch: v })}
            options={(branches.data ?? []).map((b) => ({
              id: Number(b.id),
              label: b.name_ar ?? b.name,
            }))}
          />
          <Picker
            label="صنف العربية (متتبع بالسيريال)"
            required
            value={form.product}
            onChange={(v) => setForm({ ...form, product: v })}
            options={serialProducts.map((p) => ({
              id: Number(p.id),
              label: p.name ?? p.sku,
            }))}
          />
          <Field
            label="رقم الشاسيه/السيريال"
            required
            value={form.chassis_number}
            onChange={(v) => setForm({ ...form, chassis_number: v })}
          />
          <Field
            label="الماركة"
            required
            value={form.make}
            onChange={(v) => setForm({ ...form, make: v })}
          />
          <Field
            label="الموديل"
            value={form.model_name}
            onChange={(v) => setForm({ ...form, model_name: v })}
          />
          <Field
            label="سنة الصنع"
            type="number"
            value={form.year}
            onChange={(v) => setForm({ ...form, year: v })}
          />
          <Field
            label="اللون"
            value={form.color}
            onChange={(v) => setForm({ ...form, color: v })}
          />
          <Field
            label="سعر البيع المطلوب"
            type="number"
            value={form.sale_price_asked}
            onChange={(v) => setForm({ ...form, sale_price_asked: v })}
          />
        </div>
        <div className="form-actions">
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy}
            onClick={() => void createVehicle()}
          >
            إضافة العربية
          </button>
        </div>
      </Card>

      <Card title="قائمة السيارات">
        {vehicles.loading ? (
          <Loading />
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>الشاسيه</th>
                <th>الماركة/الموديل</th>
                <th>الحالة</th>
                <th>التكلفة</th>
                <th>سعر البيع المطلوب</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.map((v) => (
                <tr
                  key={v.id}
                  className={Number(v.id) === selected ? "selected" : undefined}
                >
                  <td>{v.chassis_number}</td>
                  <td>
                    {v.make} {v.model_name}
                  </td>
                  <td>{VEHICLE_STATUS[v.status] ?? v.status}</td>
                  <td>{fmtMoney(v.total_cost)}</td>
                  <td>{fmtMoney(v.sale_price_asked)}</td>
                  <td>
                    <button
                      type="button"
                      className="btn btn-sm btn-outline-secondary"
                      onClick={() => setSelected(Number(v.id))}
                    >
                      اختيار
                    </button>
                  </td>
                </tr>
              ))}
              {rows.length === 0 ? (
                <tr>
                  <td colSpan={6}>لا توجد سيارات بعد.</td>
                </tr>
              ) : null}
            </tbody>
          </table>
        )}
      </Card>

      {current ? (
        <>
          <Card title={`استلام شراء — ${current.chassis_number}`}>
            <div className="form-grid form-grid-3">
              <Picker
                label="المورد"
                value={receive.supplier}
                onChange={(v) => setReceive({ ...receive, supplier: v })}
                options={(suppliers.data ?? []).map((s) => ({
                  id: Number(s.id),
                  label: s.name,
                }))}
              />
              <Field
                label="أو اسم بائع العربية"
                value={receive.supplier_name}
                onChange={(v) => setReceive({ ...receive, supplier_name: v })}
              />
              <DateField
                label="تاريخ الشراء"
                value={receive.purchase_date}
                onChange={(v) => setReceive({ ...receive, purchase_date: v })}
              />
              <Field
                label="تكلفة الوحدة"
                type="number"
                value={receive.unit_cost}
                onChange={(v) => setReceive({ ...receive, unit_cost: v })}
              />
            </div>
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() => void receivePurchase()}
            >
              استلام وترحيل الشراء
            </button>
          </Card>

          <Card title={`بيع — ${current.chassis_number}`}>
            <div className="form-grid form-grid-3">
              <Picker
                label="العميل"
                required
                value={sell.customer}
                onChange={(v) => setSell({ ...sell, customer: v })}
                options={(customers.data ?? []).map((c) => ({
                  id: Number(c.id),
                  label: c.name,
                }))}
              />
              <Field
                label="سعر البيع"
                type="number"
                required
                value={sell.sale_price}
                onChange={(v) => setSell({ ...sell, sale_price: v })}
              />
              <DateField
                label="تاريخ البيع"
                value={sell.sale_date}
                onChange={(v) => setSell({ ...sell, sale_date: v })}
              />
              <label>
                طريقة الدفع
                <select
                  value={sell.payment_method}
                  onChange={(e) =>
                    setSell({ ...sell, payment_method: e.target.value })
                  }
                >
                  <option value="CASH">نقدي</option>
                  <option value="CREDIT">آجل</option>
                  <option value="CHEQUES">شيكات</option>
                </select>
              </label>
              <Picker
                label="حساب الخزينة (للنقدي)"
                value={sell.treasury_account}
                onChange={(v) => setSell({ ...sell, treasury_account: v })}
                options={(accounts.data ?? []).map((a) => ({
                  id: Number(a.id),
                  label: a.name_ar ?? a.name,
                }))}
              />
            </div>
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() => void sellVehicle()}
            >
              بيع وترحيل الفاتورة
            </button>
          </Card>
        </>
      ) : null}
    </>
  );
}

/** المصاريف: قائمة + إضافة + ترحيل. */
export function CartradeExpensesPage() {
  const { companyId, branches } = useLookups();
  const vehicles = useLoad<Row[]>(
    () => apiGet(`/cartrade/vehicles/?company=${companyId ?? 0}`),
    [companyId],
  );
  const expenses = useLoad<Row[]>(
    () => apiGet(`/cartrade/expenses/?company=${companyId ?? 0}`),
    [companyId],
  );
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const { busy, guard } = useBusyGuard();
  const [form, setForm] = useState({
    vehicle: "",
    branch: "",
    kind: "OTHER",
    amount: "",
    expense_date: today(),
    description: "",
  });

  const rows = expenses.data ?? [];

  const addExpense = () =>
    guard(async () => {
      setError(null);
      setNotice(null);
      try {
        await apiPost("/cartrade/expenses/", {
          vehicle: Number(form.vehicle),
          branch: form.branch ? Number(form.branch) : undefined,
          kind: form.kind,
          amount: Number(form.amount),
          expense_date: form.expense_date,
          description: form.description.trim(),
        });
        setNotice("تمت إضافة المصروف كمسودة.");
        setForm({ ...form, amount: "", description: "" });
        expenses.retry();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    });

  const postExpense = (id: number) =>
    guard(async () => {
      setError(null);
      try {
        await apiPost(`/cartrade/expenses/${id}/post/`, {});
        setNotice("تم ترحيل المصروف على تكلفة العربية.");
        expenses.retry();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    });

  return (
    <>
      <PageHeader
        title="مصاريف العربيات"
        subtitle="تحميل ونقل وترخيص وإصلاح — تُرسمل على تكلفة العربية عند الترحيل"
      />
      <ErrorBox message={error} />
      {notice ? <div className="success-box">{notice}</div> : null}

      <Card title="مصروف جديد">
        <div className="form-grid form-grid-3">
          <Picker
            label="العربية"
            required
            value={form.vehicle}
            onChange={(v) => setForm({ ...form, vehicle: v })}
            options={(vehicles.data ?? []).map((v) => ({
              id: Number(v.id),
              label: `${v.chassis_number} — ${v.make}`,
            }))}
          />
          <Picker
            label="الفرع (اختياري)"
            value={form.branch}
            onChange={(v) => setForm({ ...form, branch: v })}
            options={(branches.data ?? []).map((b) => ({
              id: Number(b.id),
              label: b.name_ar ?? b.name,
            }))}
          />
          <label>
            النوع
            <select
              value={form.kind}
              onChange={(e) => setForm({ ...form, kind: e.target.value })}
            >
              {Object.entries(EXPENSE_KINDS).map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <Field
            label="المبلغ"
            type="number"
            required
            value={form.amount}
            onChange={(v) => setForm({ ...form, amount: v })}
          />
          <DateField
            label="التاريخ"
            value={form.expense_date}
            onChange={(v) => setForm({ ...form, expense_date: v })}
          />
          <Field
            label="الوصف"
            value={form.description}
            onChange={(v) => setForm({ ...form, description: v })}
          />
        </div>
        <div className="form-actions">
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy}
            onClick={() => void addExpense()}
          >
            إضافة المصروف
          </button>
        </div>
      </Card>

      <Card title="المصاريف">
        {expenses.loading ? (
          <Loading />
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>الرقم</th>
                <th>العربية</th>
                <th>النوع</th>
                <th>المبلغ</th>
                <th>التاريخ</th>
                <th>الحالة</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.map((e) => (
                <tr key={e.id}>
                  <td>{e.display_number ?? e.number}</td>
                  <td>
                    {e.vehicle_code ??
                      e.vehicle_label ??
                      e.vehicle_chassis ??
                      e.vehicle}
                  </td>
                  <td>{EXPENSE_KINDS[e.kind] ?? e.kind}</td>
                  <td>{fmtMoney(e.amount)}</td>
                  <td>{isoToDMYInput(e.expense_date) || "—"}</td>
                  <td>{EXPENSE_STATUS[e.status] ?? e.status}</td>
                  <td>
                    {e.status === "DRAFT" ? (
                      <button
                        type="button"
                        className="btn btn-sm btn-outline-secondary"
                        disabled={busy}
                        onClick={() => void postExpense(Number(e.id))}
                      >
                        ترحيل
                      </button>
                    ) : null}
                  </td>
                </tr>
              ))}
              {rows.length === 0 ? (
                <tr>
                  <td colSpan={7}>لا توجد مصاريف.</td>
                </tr>
              ) : null}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}

/** الحجوزات: قائمة + إلغاء. */
export function CartradeReservationsPage() {
  const { companyId } = useLookups();
  const reservations = useLoad<Row[]>(
    () => apiGet(`/cartrade/reservations/?company=${companyId ?? 0}`),
    [companyId],
  );
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const { busy, guard } = useBusyGuard();
  const rows = reservations.data ?? [];

  const cancel = (id: number) =>
    guard(async () => {
      setError(null);
      try {
        await apiPost(`/cartrade/reservations/${id}/cancel/`, {});
        setNotice("تم إلغاء الحجز ورد العربة.");
        reservations.retry();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    });

  return (
    <>
      <PageHeader
        title="حجوزات العربيات"
        subtitle="حجز بعربون مع تاريخ انتهاء، والإلغاء يرد العربة"
      />
      <ErrorBox message={error} />
      {notice ? <div className="success-box">{notice}</div> : null}
      <Card title="الحجوزات">
        {reservations.loading ? (
          <Loading />
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>الرقم</th>
                <th>العربية</th>
                <th>العميل</th>
                <th>العربون</th>
                <th>حتى</th>
                <th>الحالة</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}>
                  <td>{r.display_number ?? r.number}</td>
                  <td>{r.vehicle_code ?? r.vehicle_label ?? r.vehicle}</td>
                  <td>{r.customer_name ?? r.customer}</td>
                  <td>{fmtMoney(r.deposit_amount)}</td>
                  <td>{isoToDMYInput(r.reserved_until) || "—"}</td>
                  <td>{RESERVATION_STATUS[r.status] ?? r.status}</td>
                  <td>
                    {r.status === "ACTIVE" ? (
                      <button
                        type="button"
                        className="btn btn-sm btn-outline-secondary"
                        disabled={busy}
                        onClick={() => void cancel(Number(r.id))}
                      >
                        إلغاء
                      </button>
                    ) : null}
                  </td>
                </tr>
              ))}
              {rows.length === 0 ? (
                <tr>
                  <td colSpan={7}>لا توجد حجوزات.</td>
                </tr>
              ) : null}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}

/** تقرير ربحية العربيات: تكلفة وبيع وربح لكل عربية مباعة. */
export function CartradeProfitabilityPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [report, setReport] = useState<Row | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const qs = new URLSearchParams({ company: String(companyId ?? 0) });
      if (from) qs.set("date_from", from);
      if (to) qs.set("date_to", to);
      setReport(
        await apiGet<Row>(`/cartrade/vehicles/profitability/?${qs.toString()}`),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [companyId]);

  const rows: Row[] = Array.isArray(report?.rows)
    ? report!.rows
    : Array.isArray(report)
      ? (report as unknown as Row[])
      : [];

  return (
    <>
      <PageHeader
        title="ربحية العربيات"
        subtitle="سعر البيع ناقص تكلفة العربية والمصاريف المرسملة"
      />
      <ErrorBox message={error} />
      <Card title="الفترة">
        <div className="form-grid form-grid-2">
          <DateField label="من" value={from} onChange={setFrom} />
          <DateField label="إلى" value={to} onChange={setTo} />
        </div>
        <div className="form-actions">
          <button
            type="button"
            className="btn btn-primary"
            disabled={loading}
            onClick={() => void load()}
          >
            تحديث
          </button>
        </div>
      </Card>
      <Card title="النتيجة">
        {loading ? (
          <Loading />
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>العربية</th>
                <th>التكلفة</th>
                <th>سعر البيع</th>
                <th>الربح</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={r.id ?? i}>
                  <td>{r.chassis_number ?? r.vehicle ?? r.label ?? "—"}</td>
                  <td>{fmtMoney(r.total_cost ?? r.cost)}</td>
                  <td>{fmtMoney(r.sale_price ?? r.revenue)}</td>
                  <td>{fmtMoney(r.profit ?? r.margin)}</td>
                </tr>
              ))}
              {rows.length === 0 ? (
                <tr>
                  <td colSpan={4}>لا توجد بيانات في الفترة.</td>
                </tr>
              ) : null}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}
