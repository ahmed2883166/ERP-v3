// شاشات تجارة العربيات — قائمة السيارات واستلام الشراء والبيع، والمصاريف،
// والحجوزات، وتقرير الربحية.
//
// كل شاشة تقرأ من مسارات الموديول نفسها (/cartrade/...) بلا قوائم مكرّرة في
// الواجهة: الأصناف والعملاء وحسابات الخزينة والفروع تُقرأ من مصادرها.
import { useEffect, useMemo, useState } from "react";
import { apiGet, apiPost, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { resolveDefaultBranch } from "../../hooks/useDefaultBranch";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { ListFilters } from "../../components/ListFilters";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { RowActions } from "../../components/RowActions";
import {
  Card,
  DocumentStatusBadge,
  ErrorBox,
  Loading,
  PageHeader,
  StatusBadge,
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
  DAMAGED: "تالفة (مشطوبة)",
  RETURNED: "مرتجعة للمورّد",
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

// ألوان الشارات: نفس تدرّج البرنامج (أخضر سليم، كهرماني معلّق، أزرق منتهٍ،
// رمادي ملغى/معكوس، أحمر مرفوض).
const VEHICLE_TONE: Record<string, "grey" | "blue" | "green" | "amber" | "red"> = {
  AVAILABLE: "green",
  RESERVED: "amber",
  SOLD: "blue",
  CANCELLED: "grey",
};
const RESERVATION_TONE: Record<string, "grey" | "blue" | "green" | "amber" | "red"> = {
  ACTIVE: "green",
  CANCELLED: "grey",
  CONVERTED: "blue",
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
    <label className="field">
      <span>{label}</span>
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
    <label className="field">
      <span>{label}</span>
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
    <label className="field">
      <span>{label}</span>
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

/** نموذج حجز واحد يستخدمه تبويب الحجوزات وصف العربية — نفس الحقول ونفس الطلب.
 *  الحجز يمرّ على خدمة الباك إند التي تقبض العربون على الخزينة وتقفل العربية. */
function ReservationForm({
  vehicles,
  customers,
  accounts,
  fixedVehicle,
  onDone,
}: {
  vehicles: Row[];
  customers: Row[];
  accounts: Row[];
  fixedVehicle?: Row | null;
  onDone: () => void;
}) {
  const { busy, guard } = useBusyGuard();
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [form, setForm] = useState({
    vehicle: "",
    customer: "",
    reserved_from: today(),
    reserved_until: "",
    deposit_amount: "",
    treasury_account: "",
  });
  const vehicleId = fixedVehicle ? String(fixedVehicle.id) : form.vehicle;

  const save = () =>
    guard(async () => {
      setError(null);
      setNotice(null);
      try {
        await apiPost("/cartrade/reservations/", {
          vehicle: Number(vehicleId),
          customer: Number(form.customer),
          reserved_from: form.reserved_from,
          reserved_until: form.reserved_until,
          deposit_amount: Number(form.deposit_amount),
          treasury_account: Number(form.treasury_account),
        });
        setNotice("تم تسجيل الحجز وقبض العربون.");
        setForm({
          ...form,
          customer: "",
          reserved_until: "",
          deposit_amount: "",
        });
        onDone();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    });

  return (
    <>
      <ErrorBox message={error} />
      {notice ? <div className="success-box">{notice}</div> : null}
      <div className="form-grid form-grid-3">
        {fixedVehicle ? (
          <label className="field">
            <span>العربية</span>
            <input value={fixedVehicle.chassis_number ?? ""} readOnly />
          </label>
        ) : (
          <Picker
            label="العربية"
            required
            value={form.vehicle}
            onChange={(v) => setForm({ ...form, vehicle: v })}
            options={vehicles.map((v) => ({
              id: Number(v.id),
              label: `${v.chassis_number} — ${v.make ?? ""}`,
            }))}
          />
        )}
        <Picker
          label="العميل"
          required
          value={form.customer}
          onChange={(v) => setForm({ ...form, customer: v })}
          options={customers.map((c) => ({ id: Number(c.id), label: c.name }))}
        />
        <DateField
          label="تاريخ بداية الحجز"
          value={form.reserved_from}
          onChange={(v) => setForm({ ...form, reserved_from: v })}
        />
        <DateField
          label="تاريخ نهاية الحجز"
          value={form.reserved_until}
          onChange={(v) => setForm({ ...form, reserved_until: v })}
        />
        <Field
          label="العربون"
          type="number"
          required
          value={form.deposit_amount}
          onChange={(v) => setForm({ ...form, deposit_amount: v })}
        />
        <Picker
          label="حساب الخزينة"
          required
          value={form.treasury_account}
          onChange={(v) => setForm({ ...form, treasury_account: v })}
          options={accounts.map((a) => ({
            id: Number(a.id),
            label: a.name_ar ?? a.name,
          }))}
        />
      </div>
      <div className="form-actions">
        <Button variant="primary" disabled={busy} onClick={() => void save()}>
          تسجيل الحجز
        </Button>
      </div>
    </>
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
  const { user } = useAuth();
  const { companyId, branches, products, customers, suppliers, accounts } =
    useLookups();
  const vehicles = useLoad<Row[]>(
    () => apiGet(`/cartrade/vehicles/?company=${companyId ?? 0}`),
    [companyId],
  );
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [reserving, setReserving] = useState(false);
  const { busy, guard } = useBusyGuard();

  const [form, setForm] = useState({
    branch: resolveDefaultBranch(user?.branch),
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
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const filtered = useMemo(
    () =>
      (vehicles.data ?? []).filter((v) => {
        if (status && v.status !== status) return false;
        const q = search.trim().toLowerCase();
        if (!q) return true;
        return `${v.chassis_number ?? ""} ${v.make ?? ""} ${v.model_name ?? ""} ${v.color ?? ""}`
          .toLowerCase()
          .includes(q);
      }),
    [vehicles.data, search, status],
  );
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

  // تحرير الحجز: يلغي الحجز الفعّال ويرد العربون ويرجّع العربية «متاحة».
  const releaseReservation = (reservationId: number) =>
    guard(async () => {
      setError(null);
      setNotice(null);
      try {
        await apiPost(`/cartrade/reservations/${reservationId}/cancel/`, {});
        setNotice("تم تحرير الحجز ورد العربون.");
        setReserving(false);
        vehicles.retry();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    });

  // شطب عربية تالفة: الباك إند يشترط سببًا مكتوبًا ويصرف طبقة السيريال
  // بقيد خسارة 5200/1200 (كان الشطب مسار API بلا أي زر في الشاشة).
  const writeOffVehicle = (id: number) =>
    guard(async () => {
      const reason = window.prompt("سبب شطب العربية (إلزامي)؟")?.trim();
      if (!reason) return;
      setError(null);
      setNotice(null);
      try {
        await apiPost(`/cartrade/vehicles/${id}/write-off/`, { reason });
        setNotice("تم شطب العربية التالفة.");
        vehicles.retry();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    });

  // عكس الشطب: بصلاحية عكس (cartrade:reverse) وسبب مكتوب إلزامي.
  const reverseWriteOffVehicle = (id: number) =>
    guard(async () => {
      const reason = window.prompt("سبب عكس الشطب (إلزامي)؟")?.trim();
      if (!reason) return;
      setError(null);
      setNotice(null);
      try {
        await apiPost(`/cartrade/vehicles/${id}/reverse-write-off/`, { reason });
        setNotice("تم عكس شطب العربية — عادت متاحة.");
        vehicles.retry();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    });

  // إلغاء العربية: الباك إند يرفضه لو محجوزة أو مستلمة بفاتورة مرحّلة.
  const cancelVehicle = (id: number) =>
    guard(async () => {
      setError(null);
      setNotice(null);
      try {
        await apiPost(`/cartrade/vehicles/${id}/cancel/`, {});
        setNotice("تم إلغاء العربية.");
        setReserving(false);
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
          <Button variant="primary" disabled={busy} onClick={() => void createVehicle()}>
            إضافة العربية
          </Button>
        </div>
      </Card>

      <Card title="قائمة السيارات">
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الشاسيه أو الماركة…"
          statusOptions={Object.entries(VEHICLE_STATUS).map(([value, label]) => ({
            value,
            label,
          }))}
          status={status}
          onStatusChange={setStatus}
          count={filtered.length}
          onClear={() => {
            setSearch("");
            setStatus("");
          }}
        />
        {vehicles.loading ? (
          <Loading />
        ) : vehicles.error ? (
          <ErrorBox message={vehicles.error} />
        ) : filtered.length === 0 ? (
          <EmptyState title="لا توجد سيارات مطابقة." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الشاسيه</th>
                  <th>الماركة/الموديل</th>
                  <th>الحالة</th>
                  <th className="num">التكلفة</th>
                  <th className="num">سعر البيع المطلوب</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((v) => (
                  <tr
                    key={v.id}
                    className={Number(v.id) === selected ? "selected" : undefined}
                  >
                    <td className="nowrap">{v.chassis_number}</td>
                    <td>
                      {v.make} {v.model_name}
                    </td>
                    <td>
                      <StatusBadge tone={VEHICLE_TONE[v.status] ?? "grey"}>
                        {VEHICLE_STATUS[v.status] ?? v.status}
                      </StatusBadge>
                    </td>
                    <td className="num">{fmtMoney(v.total_cost)}</td>
                    <td className="num">{fmtMoney(v.sale_price_asked)}</td>
                    <td>
                      <RowActions
                        primary={
                          <Button
                            size="sm"
                            variant="outline-secondary"
                            onClick={() => setSelected(Number(v.id))}
                          >
                            اختيار
                          </Button>
                        }
                      >
                        {v.status === "AVAILABLE" ? (
                          <Button
                            size="sm"
                            variant="outline-secondary"
                            disabled={busy}
                            onClick={() => {
                              setSelected(Number(v.id));
                              setReserving(true);
                            }}
                          >
                            حجز
                          </Button>
                        ) : null}
                        {v.status === "RESERVED" && v.active_reservation ? (
                          <Button
                            size="sm"
                            variant="outline-secondary"
                            disabled={busy}
                            onClick={() =>
                              void releaseReservation(
                                Number(v.active_reservation.id),
                              )
                            }
                          >
                            تحرير الحجز
                          </Button>
                        ) : null}
                        {v.status === "AVAILABLE" || v.status === "RESERVED" ? (
                          <Button
                            size="sm"
                            variant="outline-secondary"
                            disabled={busy}
                            onClick={() => {
                              setSelected(Number(v.id));
                              setReserving(false);
                              setTimeout(() => {
                                document
                                  .getElementById("cartrade-sell-card")
                                  ?.scrollIntoView({
                                    behavior: "smooth",
                                    block: "start",
                                  });
                              }, 0);
                            }}
                          >
                            بيع
                          </Button>
                        ) : null}
                        {v.status === "AVAILABLE" ? (
                          <Button
                            size="sm"
                            variant="outline-danger"
                            disabled={busy}
                            onClick={() => void writeOffVehicle(Number(v.id))}
                          >
                            شطب (تالف)
                          </Button>
                        ) : null}
                        {v.status === "DAMAGED" ? (
                          <Button
                            size="sm"
                            variant="outline-secondary"
                            disabled={busy}
                            onClick={() => void reverseWriteOffVehicle(Number(v.id))}
                          >
                            عكس الشطب
                          </Button>
                        ) : null}
                        {v.status === "AVAILABLE" ? (
                          <Button
                            size="sm"
                            variant="outline-danger"
                            disabled={busy}
                            onClick={() => void cancelVehicle(Number(v.id))}
                          >
                            إلغاء
                          </Button>
                        ) : null}
                      </RowActions>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {current ? (
        <>
          {reserving ? (
            <Card title={`حجز — ${current.chassis_number}`}>
              <ReservationForm
                vehicles={[]}
                customers={customers.data ?? []}
                accounts={accounts.data ?? []}
                fixedVehicle={current}
                onDone={() => {
                  setReserving(false);
                  vehicles.retry();
                }}
              />
            </Card>
          ) : null}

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
            <div className="form-actions">
              <Button variant="primary" disabled={busy} onClick={() => void receivePurchase()}>
                استلام وترحيل الشراء
              </Button>
            </div>
          </Card>

          <div id="cartrade-sell-card">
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
              <label className="field">
                <span>طريقة الدفع</span>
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
            <div className="form-actions">
              <Button variant="primary" disabled={busy} onClick={() => void sellVehicle()}>
                بيع وترحيل الفاتورة
              </Button>
            </div>
          </Card>
          </div>
        </>
      ) : null}
    </>
  );
}

/** المصاريف: قائمة + إضافة + ترحيل. */
export function CartradeExpensesPage() {
  const { user } = useAuth();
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
    branch: resolveDefaultBranch(user?.branch),
    kind: "OTHER",
    amount: "",
    expense_date: today(),
    description: "",
  });

  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const filtered = useMemo(
    () =>
      (expenses.data ?? []).filter((e) => {
        if (status && e.status !== status) return false;
        const q = search.trim().toLowerCase();
        if (!q) return true;
        return `${e.display_number ?? e.number ?? ""} ${e.vehicle_code ?? e.vehicle_label ?? ""} ${e.description ?? ""}`
          .toLowerCase()
          .includes(q);
      }),
    [expenses.data, search, status],
  );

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
          <label className="field">
            <span>النوع</span>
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
          <Button variant="primary" disabled={busy} onClick={() => void addExpense()}>
            إضافة المصروف
          </Button>
        </div>
      </Card>

      <Card title="المصاريف">
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم المصروف أو العربية…"
          statusOptions={Object.entries(EXPENSE_STATUS).map(([value, label]) => ({
            value,
            label,
          }))}
          status={status}
          onStatusChange={setStatus}
          count={filtered.length}
          onClear={() => {
            setSearch("");
            setStatus("");
          }}
        />
        {expenses.loading ? (
          <Loading />
        ) : expenses.error ? (
          <ErrorBox message={expenses.error} />
        ) : filtered.length === 0 ? (
          <EmptyState title="لا توجد مصاريف مطابقة." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th>
                  <th>العربية</th>
                  <th>النوع</th>
                  <th className="num">المبلغ</th>
                  <th>التاريخ</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((e) => (
                  <tr key={e.id}>
                    <td className="nowrap">{e.display_number ?? e.number}</td>
                    <td>
                      {e.vehicle_code ??
                        e.vehicle_label ??
                        e.vehicle_chassis ??
                        e.vehicle}
                    </td>
                    <td>{EXPENSE_KINDS[e.kind] ?? e.kind}</td>
                    <td className="num">{fmtMoney(e.amount)}</td>
                    <td className="nowrap">{isoToDMYInput(e.expense_date) || "—"}</td>
                    <td>
                      <DocumentStatusBadge status={e.status} />
                    </td>
                    <td>
                      {e.status === "DRAFT" ? (
                        <RowActions
                          primary={
                            <Button
                              size="sm"
                              variant="outline-secondary"
                              disabled={busy}
                              onClick={() => void postExpense(Number(e.id))}
                            >
                              ترحيل
                            </Button>
                          }
                        />
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}

/** الحجوزات: حجز جديد + تحويل حجز فعّال لبيع + إلغاء. */
export function CartradeReservationsPage() {
  const { companyId, customers, accounts } = useLookups();
  const vehicles = useLoad<Row[]>(
    () => apiGet(`/cartrade/vehicles/?company=${companyId ?? 0}`),
    [companyId],
  );
  const reservations = useLoad<Row[]>(
    () => apiGet(`/cartrade/reservations/?company=${companyId ?? 0}`),
    [companyId],
  );
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const { busy, guard } = useBusyGuard();
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [converting, setConverting] = useState<Row | null>(null);
  const [sale, setSale] = useState({
    sale_price: "",
    sale_date: today(),
    payment_method: "CASH",
    treasury_account: "",
  });
  const filtered = useMemo(
    () =>
      (reservations.data ?? []).filter((r) => {
        if (status && r.status !== status) return false;
        const q = search.trim().toLowerCase();
        if (!q) return true;
        return `${r.display_number ?? r.number ?? ""} ${r.vehicle_code ?? r.vehicle_label ?? ""} ${r.customer_name ?? ""}`
          .toLowerCase()
          .includes(q);
      }),
    [reservations.data, search, status],
  );

  const cancel = (id: number) =>
    guard(async () => {
      setError(null);
      try {
        await apiPost(`/cartrade/reservations/${id}/cancel/`, {});
        setNotice("تم إلغاء الحجز ورد العربة.");
        reservations.retry();
        vehicles.retry();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    });

  // تحويل حجز فعّال لبيع: العميل من الحجز نفسه، والباقي بيانات البيع.
  const startConvert = (r: Row) => {
    const vehicle = (vehicles.data ?? []).find(
      (v) => Number(v.id) === Number(r.vehicle),
    );
    setError(null);
    setNotice(null);
    setConverting(r);
    setSale({
      sale_price: vehicle?.sale_price_asked
        ? String(vehicle.sale_price_asked)
        : "",
      sale_date: today(),
      payment_method: "CASH",
      treasury_account: "",
    });
  };

  const convert = () =>
    guard(async () => {
      if (!converting) return;
      setError(null);
      setNotice(null);
      try {
        await apiPost(`/cartrade/reservations/${converting.id}/convert/`, {
          sale_price: Number(sale.sale_price),
          sale_date: sale.sale_date,
          payment_method: sale.payment_method,
          treasury_account: sale.treasury_account
            ? Number(sale.treasury_account)
            : null,
        });
        setNotice("تم تحويل الحجز لبيع وترحيل الفاتورة.");
        setConverting(null);
        reservations.retry();
        vehicles.retry();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    });

  return (
    <>
      <PageHeader
        title="حجوزات العربيات"
        subtitle="حجز بعربون وتاريخ بداية ونهاية، وتحويل الحجز الفعّال إلى بيع"
      />
      <ErrorBox message={error} />
      {notice ? <div className="success-box">{notice}</div> : null}

      <Card title="حجز جديد">
        <ReservationForm
          vehicles={vehicles.data ?? []}
          customers={customers.data ?? []}
          accounts={accounts.data ?? []}
          onDone={() => {
            reservations.retry();
            vehicles.retry();
          }}
        />
      </Card>

      {converting ? (
        <Card
          title={`تحويل حجز لبيع — ${converting.display_number ?? converting.number ?? ""}`}
        >
          <div className="form-grid form-grid-3">
            <label className="field">
              <span>العميل</span>
              <input
                value={converting.customer_name ?? ""}
                readOnly
              />
            </label>
            <Field
              label="سعر البيع"
              type="number"
              required
              value={sale.sale_price}
              onChange={(v) => setSale({ ...sale, sale_price: v })}
            />
            <DateField
              label="تاريخ البيع"
              value={sale.sale_date}
              onChange={(v) => setSale({ ...sale, sale_date: v })}
            />
            <label className="field">
              <span>طريقة الدفع</span>
              <select
                value={sale.payment_method}
                onChange={(e) =>
                  setSale({ ...sale, payment_method: e.target.value })
                }
              >
                <option value="CASH">نقدي</option>
                <option value="CREDIT">آجل</option>
                <option value="CHEQUES">شيكات</option>
              </select>
            </label>
            <Picker
              label="حساب الخزينة (للنقدي)"
              value={sale.treasury_account}
              onChange={(v) => setSale({ ...sale, treasury_account: v })}
              options={(accounts.data ?? []).map((a) => ({
                id: Number(a.id),
                label: a.name_ar ?? a.name,
              }))}
            />
          </div>
          <div className="form-actions">
            <Button variant="primary" disabled={busy} onClick={() => void convert()}>
              تحويل لبيع وترحيل الفاتورة
            </Button>
            <Button
              variant="secondary"
              disabled={busy}
              onClick={() => setConverting(null)}
            >
              رجوع
            </Button>
          </div>
        </Card>
      ) : null}

      <Card title="الحجوزات">
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الحجز أو العميل…"
          statusOptions={Object.entries(RESERVATION_STATUS).map(([value, label]) => ({
            value,
            label,
          }))}
          status={status}
          onStatusChange={setStatus}
          count={filtered.length}
          onClear={() => {
            setSearch("");
            setStatus("");
          }}
        />
        {reservations.loading ? (
          <Loading />
        ) : reservations.error ? (
          <ErrorBox message={reservations.error} />
        ) : filtered.length === 0 ? (
          <EmptyState title="لا توجد حجوزات مطابقة." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th>
                  <th>العربية</th>
                  <th>العميل</th>
                  <th className="num">العربون</th>
                  <th>من</th>
                  <th>حتى</th>
                  <th>الحالة</th>
                  <th>فاتورة البيع</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((r) => (
                  <tr key={r.id}>
                    <td className="nowrap">{r.display_number ?? r.number}</td>
                    <td>{r.vehicle_code ?? r.vehicle_label ?? r.vehicle}</td>
                    <td>{r.customer_name ?? r.customer}</td>
                    <td className="num">{fmtMoney(r.deposit_amount)}</td>
                    <td className="nowrap">{isoToDMYInput(r.reserved_from) || "—"}</td>
                    <td className="nowrap">{isoToDMYInput(r.reserved_until) || "—"}</td>
                    <td>
                      <StatusBadge tone={RESERVATION_TONE[r.status] ?? "grey"}>
                        {RESERVATION_STATUS[r.status] ?? r.status}
                      </StatusBadge>
                    </td>
                    <td className="nowrap">{r.sale_invoice_number || "—"}</td>
                    <td>
                      {r.status === "ACTIVE" ? (
                        <RowActions
                          primary={
                            <Button
                              size="sm"
                              variant="outline-primary"
                              disabled={busy}
                              onClick={() => startConvert(r)}
                            >
                              تحويل لبيع
                            </Button>
                          }
                        >
                          <Button
                            size="sm"
                            variant="outline-danger"
                            disabled={busy}
                            onClick={() => void cancel(Number(r.id))}
                          >
                            إلغاء
                          </Button>
                        </RowActions>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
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

  // صف الإجماليات: مجموع أرقام الشاشة نفسها، فلا يُقرأ التقرير سطرًا سطرًا.
  const num = (value: unknown) => Number(value ?? 0) || 0;
  const totals = rows.reduce(
    (acc, r) => ({
      cost: acc.cost + num(r.total_cost ?? r.cost),
      sale: acc.sale + num(r.sale_price ?? r.revenue),
      profit: acc.profit + num(r.profit ?? r.margin),
    }),
    { cost: 0, sale: 0, profit: 0 },
  );
  const query = new URLSearchParams({ company: String(companyId ?? 0) });
  if (from) query.set("date_from", from);
  if (to) query.set("date_to", to);
  const [showPrint, setShowPrint] = useState(false);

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
        <ReportToolbar
          path="/cartrade/vehicles/profitability/"
          query={query.toString()}
          disabled={rows.length === 0}
          onPrint={() => setShowPrint(true)}
        />
        {loading ? (
          <Loading />
        ) : rows.length === 0 ? (
          <EmptyState title="لا توجد بيانات في الفترة." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>العربية</th>
                  <th className="num">التكلفة</th>
                  <th className="num">سعر البيع</th>
                  <th className="num">الربح</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={r.id ?? i}>
                    <td>{r.chassis_number ?? r.vehicle ?? r.label ?? "—"}</td>
                    <td className="num">{fmtMoney(r.total_cost ?? r.cost)}</td>
                    <td className="num">{fmtMoney(r.sale_price ?? r.revenue)}</td>
                    <td className="num">{fmtMoney(r.profit ?? r.margin)}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr>
                  <th>الإجمالي</th>
                  <th className="num">{fmtMoney(totals.cost)}</th>
                  <th className="num">{fmtMoney(totals.sale)}</th>
                  <th className="num">{fmtMoney(totals.profit)}</th>
                </tr>
              </tfoot>
            </table>
          </div>
        )}
      </Card>
      {showPrint ? (
        <ReportPrint
          docType="cartrade_profitability"
          title="ربحية العربيات"
          period={
            from || to
              ? `${isoToDMYInput(from) || "البداية"} ← ${isoToDMYInput(to) || "الآن"}`
              : undefined
          }
          note="سعر البيع ناقص تكلفة العربية والمصاريف المرسملة."
          sections={[
            {
              columns: ["العربية", "التكلفة", "سعر البيع", "الربح"],
              rows: rows.map((r) => [
                String(r.chassis_number ?? r.vehicle ?? r.label ?? "—"),
                fmtMoney(r.total_cost ?? r.cost),
                fmtMoney(r.sale_price ?? r.revenue),
                fmtMoney(r.profit ?? r.margin),
              ]),
              totalRow: [
                "الإجمالي",
                fmtMoney(totals.cost),
                fmtMoney(totals.sale),
                fmtMoney(totals.profit),
              ],
              numericFrom: 1,
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      ) : null}
    </>
  );
}
