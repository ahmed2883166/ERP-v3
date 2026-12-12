import { useMemo, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  companyIdOf,
  fmtMoney,
  type Branch,
  type Employee,
  type Partner,
  type Product,
} from "../../api";
import { useAuth } from "../../auth";
import { AttachmentsCard } from "../../components/Attachments";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import {
  Card,
  DocumentStatusBadge,
  ErrorBox,
  Loading,
  PageHeader,
  StatusBadge,
  useLoad,
  type BadgeTone,
} from "../../components/ui";
import { usePermissions } from "../../permissions";
import { ReportExport } from "../../components/ReportExport";

type Money = string | number | null | undefined;

interface ServiceContract {
  id: number;
  branch: number | null;
  branch_name?: string;
  customer: number | null;
  customer_name?: string;
  title: string;
  service_type: string;
  category: string;
  description: string;
  start_date: string | null;
  end_date: string | null;
  billing_mode: "ONE_OFF" | "MONTHLY";
  billing_mode_display: string;
  price: string;
  hourly_rate: string;
  tax_rate: string;
  billing_day: number;
  status: string;
  status_display: string;
  notes: string;
  open_orders_count: number;
  cycles_count: number;
}

interface ServiceMaterial {
  id: number;
  order: number;
  product: number;
  product_name?: string;
  product_sku?: string;
  warehouse: number | null;
  warehouse_name?: string;
  quantity: string;
  unit_price: string;
  tax_rate: string;
  is_billable: boolean;
  charge_amount: string;
  consumed: boolean;
  total_cost: string;
}

interface ServiceOrder {
  id: number;
  branch: number | null;
  branch_name?: string;
  contract: number | null;
  contract_title?: string;
  contract_billing_mode?: string;
  customer: number | null;
  customer_name?: string;
  technician: number | null;
  technician_name?: string;
  title: string;
  description: string;
  status: string;
  status_display: string;
  priority: string;
  priority_display: string;
  amount: string;
  hourly_rate: string;
  tax_rate: string;
  scheduled_date: string | null;
  checklist: { title: string; done: boolean }[];
  actual_hours: string;
  completion_notes: string;
  completed_at: string | null;
  sales_invoice: number | null;
  invoice_number?: string;
  invoice_status?: string;
  billing_cycle: number | null;
  billed_amount: string;
  materials: ServiceMaterial[];
  materials_cost: string;
  materials_charge: string;
  service_charge: string;
  billable_amount: string;
}

interface BillingCycle {
  id: number;
  contract: number;
  contract_title?: string;
  customer_name?: string;
  branch_name?: string;
  period_start: string;
  period_end: string;
  invoice_date: string;
  amount: string;
  status: string;
  status_display: string;
  sales_invoice: number | null;
  invoice_number?: string;
  invoice_status?: string;
  invoice_total?: string;
}

interface ServiceReport {
  total_revenue: string;
  revenue_by_contract: { id: number | null; name: string; revenue: string; invoices: number }[];
  revenue_by_customer: { id: number | null; name: string; revenue: string; invoices: number }[];
  revenue_by_period: { period: string; revenue: string }[];
  open_by_technician: {
    technician_id: number;
    technician_name: string;
    open_count: number;
    overdue_count: number;
  }[];
  unassigned_open: number;
  unbilled_done: {
    id: number;
    title: string;
    customer_name: string;
    contract_title: string;
    technician_name: string;
    completed_at: string | null;
    estimated_amount: string;
    subscription_covered: boolean;
  }[];
  unbilled_total: string;
}

interface WarehouseOption {
  id: number;
  branch: number;
  name: string;
  code: string;
  is_transit: boolean;
  is_active: boolean;
}

type ProductOption = Product & { is_service?: boolean };

const CONTRACT_STATUSES = [
  { value: "DRAFT", label: "مسودة" },
  { value: "ACTIVE", label: "نشط" },
  { value: "COMPLETED", label: "مكتمل" },
  { value: "CANCELLED", label: "ملغي" },
];

const ORDER_STATUSES = [
  { value: "DRAFT", label: "مسودة" },
  { value: "ASSIGNED", label: "مسند" },
  { value: "IN_PROGRESS", label: "قيد التنفيذ" },
  { value: "DONE", label: "منفذ" },
  { value: "INVOICED", label: "مفوتر" },
  { value: "CANCELLED", label: "ملغي" },
];

function today(): string {
  const d = new Date();
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  return d.toISOString().slice(0, 10);
}

function money(value: Money): string {
  // تنسيق موحّد مع باقي الشاشات: fmtMoney (فاصلة آلاف + خانتان عشريتان)
  return fmtMoney(value as number | string | null | undefined);
}

function statusTone(status: string): BadgeTone {
  if (["ACTIVE", "DONE", "GENERATED"].includes(status)) return "green";
  if (["ASSIGNED", "IN_PROGRESS"].includes(status)) return "amber";
  if (status === "INVOICED") return "blue";
  if (status === "CANCELLED") return "red";
  return "grey";
}

function ServiceStatus({ status, label }: { status: string; label?: string }) {
  return <StatusBadge tone={statusTone(status)}>{label || status}</StatusBadge>;
}

function useCompanyId(): number | null {
  const { user } = useAuth();
  return companyIdOf(user);
}

function queryString(values: Record<string, string | number | null | undefined>): string {
  const q = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) {
    if (value !== null && value !== undefined && value !== "") q.set(key, String(value));
  }
  return q.toString();
}

export function ServiceContractsPage() {
  const companyId = useCompanyId();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("services:create");
  const canEdit = hasPerm("services:edit");
  const canDelete = hasPerm("services:delete");
  const canPost = hasPerm("services:post");

  const customers = useLoad<Partner[]>(
    () => apiGet(`/partners/customers/?company=${companyId ?? 0}`),
    [companyId],
  );
  const branches = useLoad<Branch[]>(
    () => apiGet(`/core/branches/?company=${companyId ?? 0}`),
    [companyId],
  );

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [status, setStatus] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // حماية من الضغط المزدوج: مفتاح الإجراء الجاري، فلا يُرسل مرتين.
  const [pending, setPending] = useState<string | null>(null);
  const [editing, setEditing] = useState<ServiceContract | null>(null);
  const [selected, setSelected] = useState<ServiceContract | null>(null);
  const [cyclePeriod, setCyclePeriod] = useState(today());
  const [dueDate, setDueDate] = useState(today());
  // شاشتان: قائمة العقود ومسار إنشاء عقد.
  const isNew = Boolean(useMatch("/services/contracts/new"));
  const navigate = useNavigate();
  const [form, setForm] = useState({
    customer: "",
    branch: "",
    title: "",
    service_type: "",
    category: "",
    description: "",
    start_date: today(),
    end_date: "",
    billing_mode: "ONE_OFF",
    price: "0",
    hourly_rate: "0",
    tax_rate: "0",
    billing_day: "1",
    notes: "",
  });

  const contractsUrl = `/services/contracts/?${queryString({
    company: companyId ?? 0,
    search: debouncedSearch,
    status,
    date_from: dateFrom,
    date_to: dateTo,
  })}`;
  const contracts = useLoad<ServiceContract[]>(() => apiGet(contractsUrl), [
    companyId,
    debouncedSearch,
    status,
    dateFrom,
    dateTo,
  ]);
  const cycles = useLoad<BillingCycle[]>(
    () =>
      selected
        ? apiGet(`/services/contracts/${selected.id}/cycles/?company=${companyId ?? 0}`)
        : Promise.resolve([]),
    [companyId, selected?.id],
  );

  const refresh = async () => {
    const rows = await apiGet<ServiceContract[]>(contractsUrl);
    contracts.setData(rows);
    if (selected) {
      const fresh = rows.find((row) => row.id === selected.id) ?? null;
      setSelected(fresh);
      if (fresh) {
        cycles.setData(
          await apiGet<BillingCycle[]>(
            `/services/contracts/${fresh.id}/cycles/?company=${companyId ?? 0}`,
          ),
        );
      }
    }
  };

  const setF = (key: keyof typeof form, value: string) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const resetForm = () => {
    setEditing(null);
    setForm({
      customer: "",
      branch: "",
      title: "",
      service_type: "",
      category: "",
      description: "",
      start_date: today(),
      end_date: "",
      billing_mode: "ONE_OFF",
      price: "0",
      hourly_rate: "0",
      tax_rate: "0",
      billing_day: "1",
      notes: "",
    });
  };

  const startEdit = (contract: ServiceContract) => {
    setEditing(contract);
    setSelected(contract);
    setForm({
      customer: contract.customer ? String(contract.customer) : "",
      branch: contract.branch ? String(contract.branch) : "",
      title: contract.title,
      service_type: contract.service_type || "",
      category: contract.category || "",
      description: contract.description || "",
      start_date: contract.start_date || "",
      end_date: contract.end_date || "",
      billing_mode: contract.billing_mode,
      price: contract.price,
      hourly_rate: contract.hourly_rate,
      tax_rate: contract.tax_rate,
      billing_day: String(contract.billing_day || 1),
      notes: contract.notes || "",
    });
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setMessage(null);
    setSaving(true);
    try {
      const body = {
        customer: form.customer ? Number(form.customer) : null,
        branch: form.branch ? Number(form.branch) : null,
        title: form.title,
        service_type: form.service_type,
        category: form.category,
        description: form.description,
        start_date: form.start_date || null,
        end_date: form.end_date || null,
        billing_mode: form.billing_mode,
        price: form.price || "0",
        hourly_rate: form.hourly_rate || "0",
        tax_rate: form.tax_rate || "0",
        billing_day: Number(form.billing_day || 1),
        notes: form.notes,
      };
      if (editing) await apiPatch(`/services/contracts/${editing.id}/`, body);
      else await apiPost("/services/contracts/", body);
      resetForm();
      await refresh();
      setMessage("تم حفظ عقد الخدمة.");
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/services/contracts");
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حفظ العقد");
    } finally {
      setSaving(false);
    }
  };

  const actionLabels: Record<string, { question: string; done: string }> = {
    activate: {
      question: "تفعيل العقد يجعله جاريًا وتصبح أوامر الشغل والفوترة تحته ممكنة.",
      done: "تم تفعيل العقد.",
    },
    complete: {
      question: "إكمال العقد ينهيه: لا أوامر شغل جديدة ولا دورات فوترة بعده.",
      done: "تم إكمال العقد.",
    },
    cancel: {
      question: "إلغاء العقد يوقفه نهائيًا ولا يمكن التراجع عنه.",
      done: "تم إلغاء العقد.",
    },
  };

  const action = async (contract: ServiceContract, name: string) => {
    const label = actionLabels[name];
    if (
      label &&
      !window.confirm(`«${contract.title}» — ${label.question} متابعة؟`)
    )
      return;
    if (pending) return;
    setPending(`${contract.id}:${name}`);
    setError(null);
    setMessage(null);
    try {
      await apiPost(`/services/contracts/${contract.id}/${name}/`, {});
      await refresh();
      if (label) setMessage(label.done);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    } finally {
      setPending(null);
    }
  };

  const remove = async (contract: ServiceContract) => {
    if (!window.confirm(`حذف عقد «${contract.title}»؟`)) return;
    setError(null);
    try {
      await apiDelete(`/services/contracts/${contract.id}/`);
      if (selected?.id === contract.id) setSelected(null);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حذف العقد");
    }
  };

  const generateCycle = async () => {
    if (!selected) return;
    setError(null);
    setMessage(null);
    try {
      const cycle = await apiPost<BillingCycle>(
        `/services/contracts/${selected.id}/generate-cycle/`,
        { period: cyclePeriod },
      );
      await refresh();
      setMessage(
        `دورة ${cycle.period_start} إلى ${cycle.period_end}: فاتورة مسودة ${cycle.invoice_number || ""} بإجمالي ${money(cycle.invoice_total)}.`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر توليد دورة الفوترة");
    }
  };

  const generateDue = async () => {
    setError(null);
    setMessage(null);
    try {
      const result = await apiPost<{
        created: unknown[];
        existing: number;
        errors: { contract_title: string; error: string }[];
      }>("/services/contracts/generate-due-invoices/", { as_of: dueDate });
      await refresh();
      setMessage(
        `تم توليد ${result.created.length} فاتورة مسودة جديدة، و${result.existing} دورة موجودة من قبل` +
          (result.errors.length
            ? `، مع ${result.errors.length} خطأ: ${result.errors.map((e) => `${e.contract_title}: ${e.error}`).join(" | ")}`
            : "."),
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر توليد الفواتير المستحقة");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "عقد خدمة جديد" : "عقود الخدمات"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "عقود مرة واحدة أو اشتراك شهري — فواتير الاشتراك تتولد مسودات للمراجعة ولا تُرحّل تلقائيًا"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/services/contracts">← رجوع للقائمة</Link>
        </div>
      )}
      <ErrorBox message={error} />
      {message && <div className="alert alert-success">{message}</div>}

      {isNew && (canCreate || canEdit) && (
        <Card title={editing ? "تعديل عقد خدمة" : "عقد خدمة جديد"}>
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>العميل *</span>
              <select value={form.customer} onChange={(e) => setF("customer", e.target.value)} required>
                <option value="">— اختر العميل —</option>
                {(customers.data ?? []).map((customer) => (
                  <option key={customer.id} value={customer.id}>{customer.name}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>الفرع</span>
              <select value={form.branch} onChange={(e) => setF("branch", e.target.value)}>
                <option value="">— الفرع الافتراضي —</option>
                {(branches.data ?? []).map((branch) => (
                  <option key={branch.id} value={branch.id}>{branch.name}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>عنوان العقد *</span>
              <input value={form.title} onChange={(e) => setF("title", e.target.value)} required />
            </label>
            <label className="field">
              <span>نوع الخدمة</span>
              <input value={form.service_type} onChange={(e) => setF("service_type", e.target.value)} />
            </label>
            <label className="field">
              <span>التصنيف</span>
              <input value={form.category} onChange={(e) => setF("category", e.target.value)} />
            </label>
            <label className="field">
              <span>طريقة الفوترة</span>
              <select value={form.billing_mode} onChange={(e) => setF("billing_mode", e.target.value)}>
                <option value="ONE_OFF">مرة واحدة / حسب أوامر الشغل</option>
                <option value="MONTHLY">اشتراك شهري</option>
              </select>
            </label>
            <label className="field">
              <span>{form.billing_mode === "MONTHLY" ? "قيمة الاشتراك الشهري" : "سعر العقد"}</span>
              <input type="number" min="0" step="0.01" value={form.price} onChange={(e) => setF("price", e.target.value)} />
            </label>
            <label className="field">
              <span>سعر الساعة</span>
              <input type="number" min="0" step="0.01" value={form.hourly_rate} onChange={(e) => setF("hourly_rate", e.target.value)} />
            </label>
            <label className="field">
              <span>نسبة الضريبة %</span>
              <input type="number" min="0" max="100" step="0.01" value={form.tax_rate} onChange={(e) => setF("tax_rate", e.target.value)} />
            </label>
            <label className="field">
              <span>تاريخ البدء</span>
              <input type="date" value={form.start_date} onChange={(e) => setF("start_date", e.target.value)} />
            </label>
            <label className="field">
              <span>تاريخ الانتهاء</span>
              <input type="date" value={form.end_date} onChange={(e) => setF("end_date", e.target.value)} />
            </label>
            {form.billing_mode === "MONTHLY" && (
              <label className="field">
                <span>يوم الفوترة الشهري</span>
                <input type="number" min="1" max="28" value={form.billing_day} onChange={(e) => setF("billing_day", e.target.value)} />
              </label>
            )}
            <label className="field">
              <span>الوصف</span>
              <textarea value={form.description} onChange={(e) => setF("description", e.target.value)} />
            </label>
            <label className="field">
              <span>ملاحظات</span>
              <textarea value={form.notes} onChange={(e) => setF("notes", e.target.value)} />
            </label>
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "إنشاء العقد"}
              </button>
              <Link className="btn btn-outline-secondary" to="/services/contracts">رجوع للقائمة</Link>
              {editing && (
                <button type="button" className="btn btn-outline-secondary" onClick={resetForm}>
                  إلغاء التعديل
                </button>
              )}
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      {canPost && (
        <Card title="فواتير الاشتراكات المستحقة">
          <div className="d-flex flex-wrap gap-2 align-items-end">
            <label className="field">
              <span>حتى تاريخ</span>
              <input type="date" value={dueDate} onChange={(e) => setDueDate(e.target.value)} />
            </label>
            <button type="button" className="btn btn-primary" onClick={() => void generateDue()}>
              توليد الفواتير المستحقة
            </button>
            <span className="muted">تتولد كمسودات فقط، وتكرار التوليد لنفس الفترة لا يكرر الفاتورة.</span>
          </div>
        </Card>
      )}

      <Card title="عقود الخدمات">
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-primary" to="/services/contracts/new">+ عقد جديد</Link>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث بالعقد أو العميل أو نوع الخدمة…"
          statusOptions={CONTRACT_STATUSES}
          status={status}
          onStatusChange={setStatus}
          showDates
          dateFrom={dateFrom}
          dateTo={dateTo}
          onDateFromChange={setDateFrom}
          onDateToChange={setDateTo}
          count={(contracts.data ?? []).length}
          onClear={() => {
            setSearch("");
            setStatus("");
            setDateFrom("");
            setDateTo("");
          }}
        />
        {contracts.loading ? (
          <Loading />
        ) : contracts.error ? (
          <ErrorBox message={contracts.error} />
        ) : (contracts.data ?? []).length === 0 ? (
          <p className="muted">لا توجد عقود خدمات بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>العقد</th><th>العميل</th><th>الفرع</th><th>الفوترة</th><th>السعر</th>
                  <th>الفترة</th><th>أوامر مفتوحة</th><th>دورات</th><th>الحالة</th><th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(contracts.data ?? []).map((contract) => (
                  <tr key={contract.id}>
                    <td>{contract.title}<div className="muted">{contract.service_type} {contract.category}</div></td>
                    <td>{contract.customer_name || "—"}</td>
                    <td>{contract.branch_name || "—"}</td>
                    <td>{contract.billing_mode_display}</td>
                    <td>{money(contract.price)}</td>
                    <td>{contract.start_date || "—"} ← {contract.end_date || "مفتوح"}</td>
                    <td>{contract.open_orders_count}</td>
                    <td>{contract.cycles_count}</td>
                    <td><ServiceStatus status={contract.status} label={contract.status_display} /></td>
                    <td>
                      <div className="d-flex flex-wrap gap-1">
                        <button type="button" className="btn btn-sm btn-outline-primary" onClick={() => setSelected(contract)}>
                          التفاصيل
                        </button>
                        {canEdit && !["COMPLETED", "CANCELLED"].includes(contract.status) && (
                          <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => startEdit(contract)}>
                            تعديل
                          </button>
                        )}
                        {canEdit && contract.status === "DRAFT" && (
                          <button type="button" className="btn btn-sm btn-success" onClick={() => void action(contract, "activate")}>
                            تفعيل
                          </button>
                        )}
                        {canEdit && contract.status === "ACTIVE" && (
                          <button type="button" className="btn btn-sm btn-outline-success" onClick={() => void action(contract, "complete")}>
                            إكمال
                          </button>
                        )}
                        {canEdit && ["DRAFT", "ACTIVE"].includes(contract.status) && (
                          <button type="button" className="btn btn-sm btn-outline-danger" onClick={() => void action(contract, "cancel")}>
                            إلغاء
                          </button>
                        )}
                        {canDelete && contract.status === "DRAFT" && (
                          <button type="button" className="btn btn-sm btn-outline-danger" onClick={() => void remove(contract)}>
                            حذف
                          </button>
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

      {selected && (
        <>
          <Card title={`دورات فوترة: ${selected.title}`}>
            {selected.billing_mode === "MONTHLY" && canPost && ["ACTIVE", "COMPLETED"].includes(selected.status) && (
              <div className="d-flex flex-wrap gap-2 align-items-end mb-3">
                <label className="field">
                  <span>أي يوم داخل شهر الدورة</span>
                  <input type="date" value={cyclePeriod} onChange={(e) => setCyclePeriod(e.target.value)} />
                </label>
                <button type="button" className="btn btn-primary" onClick={() => void generateCycle()}>
                  توليد دورة الشهر
                </button>
              </div>
            )}
            {cycles.loading ? (
              <Loading />
            ) : (cycles.data ?? []).length === 0 ? (
              <p className="muted">لا توجد دورات فوترة لهذا العقد.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr><th>الفترة</th><th>الاشتراك</th><th>الفاتورة</th><th>إجمالي الفاتورة</th><th>حالة الفاتورة</th><th>حالة الدورة</th></tr>
                  </thead>
                  <tbody>
                    {(cycles.data ?? []).map((cycle) => (
                      <tr key={cycle.id}>
                        <td>{cycle.period_start} ← {cycle.period_end}</td>
                        <td>{money(cycle.amount)}</td>
                        <td>{cycle.invoice_number || "—"}</td>
                        <td>{money(cycle.invoice_total)}</td>
                        <td><DocumentStatusBadge status={cycle.invoice_status} /></td>
                        <td><ServiceStatus status={cycle.status} label={cycle.status_display} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
          <AttachmentsCard model="services.servicecontract" objectId={selected.id} />
        </>
      )}
        </>
      )}
    </div>
  );
}

export function ServiceOrdersPage() {
  const companyId = useCompanyId();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("services:create");
  const canEdit = hasPerm("services:edit");
  const canDelete = hasPerm("services:delete");
  const canPost = hasPerm("services:post");

  const customers = useLoad<Partner[]>(() => apiGet(`/partners/customers/?company=${companyId ?? 0}`), [companyId]);
  const branches = useLoad<Branch[]>(() => apiGet(`/core/branches/?company=${companyId ?? 0}`), [companyId]);
  const employees = useLoad<Employee[]>(() => apiGet(`/hr/employees/?company=${companyId ?? 0}`), [companyId]);
  const contracts = useLoad<ServiceContract[]>(() => apiGet(`/services/contracts/?company=${companyId ?? 0}`), [companyId]);
  const products = useLoad<ProductOption[]>(() => apiGet(`/retail/products/?company=${companyId ?? 0}`), [companyId]);
  const warehouses = useLoad<WarehouseOption[]>(() => apiGet(`/warehouses/warehouses/?company=${companyId ?? 0}`), [companyId]);

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [status, setStatus] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // حماية من الضغط المزدوج: مفتاح الإجراء الجاري، فلا يُرسل مرتين.
  const [pending, setPending] = useState<string | null>(null);
  const [editing, setEditing] = useState<ServiceOrder | null>(null);
  const [selected, setSelected] = useState<ServiceOrder | null>(null);
  const [invoiceSelection, setInvoiceSelection] = useState<number[]>([]);
  const [assignTechnician, setAssignTechnician] = useState("");
  const [actualHours, setActualHours] = useState("0");
  const [completionNotes, setCompletionNotes] = useState("");
  const [materialForm, setMaterialForm] = useState({
    product: "",
    warehouse: "",
    quantity: "1",
    unit_price: "",
    tax_rate: "",
    is_billable: true,
  });
  // شاشتان: قائمة أوامر الشغل ومسار إنشاء أمر.
  const isNew = Boolean(useMatch("/services/orders/new"));
  const navigate = useNavigate();
  const [form, setForm] = useState({
    contract: "",
    customer: "",
    branch: "",
    technician: "",
    title: "",
    description: "",
    scheduled_date: today(),
    priority: "NORMAL",
    amount: "0",
    hourly_rate: "0",
    tax_rate: "0",
    checklist: "",
  });

  const ordersUrl = `/services/orders/?${queryString({
    company: companyId ?? 0,
    search: debouncedSearch,
    status,
    date_from: dateFrom,
    date_to: dateTo,
  })}`;
  const orders = useLoad<ServiceOrder[]>(() => apiGet(ordersUrl), [
    companyId,
    debouncedSearch,
    status,
    dateFrom,
    dateTo,
  ]);

  const refresh = async (keepSelectedId?: number) => {
    const rows = await apiGet<ServiceOrder[]>(ordersUrl);
    orders.setData(rows);
    const targetId = keepSelectedId ?? selected?.id;
    if (targetId) {
      const fresh = rows.find((row) => row.id === targetId) ?? null;
      setSelected(fresh);
      if (fresh) {
        setAssignTechnician(fresh.technician ? String(fresh.technician) : "");
        setActualHours(fresh.actual_hours || "0");
        setCompletionNotes(fresh.completion_notes || "");
      }
    }
  };

  const selectOrder = (order: ServiceOrder) => {
    setSelected(order);
    setAssignTechnician(order.technician ? String(order.technician) : "");
    setActualHours(order.actual_hours || "0");
    setCompletionNotes(order.completion_notes || "");
  };

  const setF = (key: keyof typeof form, value: string) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const resetForm = () => {
    setEditing(null);
    setForm({
      contract: "",
      customer: "",
      branch: "",
      technician: "",
      title: "",
      description: "",
      scheduled_date: today(),
      priority: "NORMAL",
      amount: "0",
      hourly_rate: "0",
      tax_rate: "0",
      checklist: "",
    });
  };

  const startEdit = (order: ServiceOrder) => {
    setEditing(order);
    selectOrder(order);
    setForm({
      contract: order.contract ? String(order.contract) : "",
      customer: order.customer ? String(order.customer) : "",
      branch: order.branch ? String(order.branch) : "",
      technician: order.technician ? String(order.technician) : "",
      title: order.title,
      description: order.description || "",
      scheduled_date: order.scheduled_date || today(),
      priority: order.priority,
      amount: order.amount,
      hourly_rate: order.hourly_rate,
      tax_rate: order.tax_rate,
      checklist: order.checklist.map((item) => item.title).join("\n"),
    });
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setMessage(null);
    setSaving(true);
    try {
      const body: Record<string, unknown> = {
        contract: form.contract ? Number(form.contract) : null,
        customer: form.customer ? Number(form.customer) : null,
        branch: form.branch ? Number(form.branch) : null,
        technician: form.technician ? Number(form.technician) : null,
        title: form.title,
        description: form.description,
        scheduled_date: form.scheduled_date || null,
        order_date: form.scheduled_date || null,
        priority: form.priority,
        amount: form.amount || "0",
        hourly_rate: form.hourly_rate || "0",
        tax_rate: form.tax_rate || "0",
      };
      if (!editing) body.checklist = form.checklist;
      const saved = editing
        ? await apiPatch<ServiceOrder>(`/services/orders/${editing.id}/`, body)
        : await apiPost<ServiceOrder>("/services/orders/", body);
      resetForm();
      await refresh(saved.id);
      setMessage("تم حفظ أمر الشغل.");
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/services/orders");
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حفظ أمر الشغل");
    } finally {
      setSaving(false);
    }
  };

  const runAction = async (
    order: ServiceOrder,
    name: string,
    body: Record<string, unknown> = {},
  ) => {
    if (pending) return;
    setPending(`${order.id}:${name}`);
    setError(null);
    setMessage(null);
    try {
      await apiPost(`/services/orders/${order.id}/${name}/`, body);
      await refresh(order.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    } finally {
      setPending(null);
    }
  };

  const remove = async (order: ServiceOrder) => {
    if (!window.confirm(`حذف أمر الشغل «${order.title}»؟`)) return;
    setError(null);
    try {
      await apiDelete(`/services/orders/${order.id}/`);
      if (selected?.id === order.id) setSelected(null);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حذف أمر الشغل");
    }
  };

  const toggleChecklist = async (index: number) => {
    if (!selected) return;
    const checklist = selected.checklist.map((item, i) =>
      i === index ? { ...item, done: !item.done } : item,
    );
    setError(null);
    try {
      await apiPatch(`/services/orders/${selected.id}/`, { checklist });
      await refresh(selected.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تحديث قائمة المهام");
    }
  };

  const addMaterial = async (event: FormEvent) => {
    event.preventDefault();
    if (!selected) return;
    setError(null);
    try {
      await apiPost("/services/materials/", {
        order: selected.id,
        product: Number(materialForm.product),
        warehouse: materialForm.warehouse ? Number(materialForm.warehouse) : null,
        quantity: materialForm.quantity || "1",
        unit_price: materialForm.unit_price || undefined,
        tax_rate: materialForm.tax_rate || undefined,
        is_billable: materialForm.is_billable,
      });
      setMaterialForm({ product: "", warehouse: "", quantity: "1", unit_price: "", tax_rate: "", is_billable: true });
      await refresh(selected.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر إضافة الخامة");
    }
  };

  const removeMaterial = async (material: ServiceMaterial) => {
    if (!selected || !window.confirm("حذف هذه الخامة قبل صرفها؟")) return;
    setError(null);
    try {
      await apiDelete(`/services/materials/${material.id}/`);
      await refresh(selected.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حذف الخامة");
    }
  };

  const createInvoice = async () => {
    if (!invoiceSelection.length || pending) return;
    const selectedOrders = (orders.data ?? []).filter((order) =>
      invoiceSelection.includes(order.id),
    );
    const total = selectedOrders.reduce(
      (sum, order) => sum + (Number(order.billable_amount) || 0),
      0,
    );
    if (
      !window.confirm(
        `إنشاء فاتورة مبيعات مسودة لعدد ${selectedOrders.length} أمر شغل` +
          ` بإجمالي ${money(String(total))}؟` +
          " الفاتورة مسودة تُراجع وتُعتمد من فواتير المبيعات.",
      )
    )
      return;
    setPending("create-invoice");
    setError(null);
    setMessage(null);
    try {
      const invoice = await apiPost<{ number: string; total: string }>(
        "/services/orders/create-invoice/",
        { order_ids: invoiceSelection, invoice_date: today() },
      );
      setInvoiceSelection([]);
      await refresh();
      setMessage(`تم إنشاء فاتورة مبيعات مسودة ${invoice.number} بإجمالي ${money(invoice.total)}. راجعها واعتمدها من فواتير المبيعات.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر إنشاء الفاتورة");
    } finally {
      setPending(null);
    }
  };

  const stockedProducts = useMemo(
    () => (products.data ?? []).filter((product) => !product.is_service),
    [products.data],
  );
  const availableWarehouses = useMemo(
    () =>
      (warehouses.data ?? []).filter(
        (warehouse) =>
          warehouse.is_active &&
          !warehouse.is_transit &&
          (!selected?.branch || warehouse.branch === selected.branch),
      ),
    [warehouses.data, selected?.branch],
  );

  return (
    <div>
      <PageHeader
        title={isNew ? "أمر شغل جديد" : "أوامر شغل الخدمات"}
        subtitle={
          isNew
            ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
            : "إسناد للفني، تنفيذ وقائمة مهام، صرف خامات من المخزون، ثم فوترة بلا ازدواج"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/services/orders">← رجوع للقائمة</Link>
        </div>
      )}
      <ErrorBox message={error} />
      {message && <div className="alert alert-success">{message}</div>}

      {isNew && (canCreate || canEdit) && (
        <Card title={editing ? "تعديل أمر شغل" : "أمر شغل جديد"}>
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>العقد (اختياري)</span>
              <select value={form.contract} onChange={(e) => setF("contract", e.target.value)}>
                <option value="">— أمر مستقل —</option>
                {(contracts.data ?? []).map((contract) => (
                  <option key={contract.id} value={contract.id}>
                    {contract.title} — {contract.customer_name || ""}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>العميل</span>
              <select value={form.customer} onChange={(e) => setF("customer", e.target.value)}>
                <option value="">— من العقد —</option>
                {(customers.data ?? []).map((customer) => (
                  <option key={customer.id} value={customer.id}>{customer.name}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>الفرع</span>
              <select value={form.branch} onChange={(e) => setF("branch", e.target.value)}>
                <option value="">— من العقد / الافتراضي —</option>
                {(branches.data ?? []).map((branch) => (
                  <option key={branch.id} value={branch.id}>{branch.name}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>الفني</span>
              <select value={form.technician} onChange={(e) => setF("technician", e.target.value)}>
                <option value="">— إسناد لاحقًا —</option>
                {(employees.data ?? []).map((employee) => (
                  <option key={employee.id} value={employee.id}>{employee.full_name_ar}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>عنوان أمر الشغل *</span>
              <input value={form.title} onChange={(e) => setF("title", e.target.value)} required />
            </label>
            <label className="field">
              <span>تاريخ التنفيذ المخطط</span>
              <input type="date" value={form.scheduled_date} onChange={(e) => setF("scheduled_date", e.target.value)} />
            </label>
            <label className="field">
              <span>الأولوية</span>
              <select value={form.priority} onChange={(e) => setF("priority", e.target.value)}>
                <option value="LOW">منخفضة</option>
                <option value="NORMAL">عادية</option>
                <option value="HIGH">عالية</option>
                <option value="URGENT">عاجلة</option>
              </select>
            </label>
            <label className="field">
              <span>مقابل خدمة ثابت (0 = بالساعة)</span>
              <input type="number" min="0" step="0.01" value={form.amount} onChange={(e) => setF("amount", e.target.value)} />
            </label>
            <label className="field">
              <span>سعر الساعة</span>
              <input type="number" min="0" step="0.01" value={form.hourly_rate} onChange={(e) => setF("hourly_rate", e.target.value)} />
            </label>
            <label className="field">
              <span>نسبة الضريبة %</span>
              <input type="number" min="0" max="100" step="0.01" value={form.tax_rate} onChange={(e) => setF("tax_rate", e.target.value)} />
            </label>
            <label className="field">
              <span>الوصف</span>
              <textarea value={form.description} onChange={(e) => setF("description", e.target.value)} />
            </label>
            {!editing && (
              <label className="field">
                <span>قائمة المهام — كل مهمة في سطر</span>
                <textarea value={form.checklist} onChange={(e) => setF("checklist", e.target.value)} />
              </label>
            )}
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "إنشاء أمر الشغل"}
              </button>
              <Link className="btn btn-outline-secondary" to="/services/orders">رجوع للقائمة</Link>
              {editing && (
                <button type="button" className="btn btn-outline-secondary" onClick={resetForm}>
                  إلغاء التعديل
                </button>
              )}
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="أوامر الشغل">
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-primary" to="/services/orders/new">+ أمر شغل جديد</Link>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث بأمر الشغل أو العميل أو الفني…"
          statusOptions={ORDER_STATUSES}
          status={status}
          onStatusChange={setStatus}
          showDates
          dateFrom={dateFrom}
          dateTo={dateTo}
          onDateFromChange={setDateFrom}
          onDateToChange={setDateTo}
          count={(orders.data ?? []).length}
          onClear={() => {
            setSearch("");
            setStatus("");
            setDateFrom("");
            setDateTo("");
          }}
        />
        {canPost && invoiceSelection.length > 0 && (
          <div className="d-flex flex-wrap gap-2 align-items-center mb-3">
            <button
              type="button"
              className="btn btn-primary"
              disabled={pending === "create-invoice"}
              onClick={() => void createInvoice()}
            >
              إنشاء فاتورة مسودة للأوامر المحددة ({invoiceSelection.length})
            </button>
            <span className="muted">أوامر الاشتراك الشهري تُفوتر من دورة العقد، لا من هنا.</span>
          </div>
        )}
        {orders.loading ? (
          <Loading />
        ) : orders.error ? (
          <ErrorBox message={orders.error} />
        ) : (orders.data ?? []).length === 0 ? (
          <p className="muted">لا توجد أوامر شغل بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>فوترة</th><th>أمر الشغل</th><th>العميل / العقد</th><th>الفني</th><th>التاريخ</th>
                  <th>الأولوية</th><th>ساعات فعلية</th><th>قابل للفوترة</th><th>الحالة</th><th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(orders.data ?? []).map((order) => {
                  const invoiceable =
                    order.status === "DONE" && order.contract_billing_mode !== "MONTHLY";
                  return (
                    <tr key={order.id}>
                      <td>
                        <input
                          type="checkbox"
                          disabled={!invoiceable}
                          checked={invoiceSelection.includes(order.id)}
                          onChange={(e) =>
                            setInvoiceSelection((prev) =>
                              e.target.checked
                                ? [...prev, order.id]
                                : prev.filter((id) => id !== order.id),
                            )
                          }
                        />
                      </td>
                      <td>{order.title}<div className="muted">{order.branch_name || ""}</div></td>
                      <td>{order.customer_name || "—"}<div className="muted">{order.contract_title || "مستقل"}</div></td>
                      <td>{order.technician_name || "—"}</td>
                      <td>{order.scheduled_date || "—"}</td>
                      <td>{order.priority_display}</td>
                      <td>{order.actual_hours}</td>
                      <td>{money(order.billable_amount)}</td>
                      <td>
                        <ServiceStatus status={order.status} label={order.status_display} />
                        {order.invoice_number && (
                          <div className="muted">{order.invoice_number} <DocumentStatusBadge status={order.invoice_status} /></div>
                        )}
                      </td>
                      <td>
                        <div className="d-flex flex-wrap gap-1">
                          <button type="button" className="btn btn-sm btn-outline-primary" onClick={() => selectOrder(order)}>
                            التنفيذ
                          </button>
                          {canEdit && !["INVOICED", "CANCELLED"].includes(order.status) && (
                            <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => startEdit(order)}>
                              تعديل
                            </button>
                          )}
                          {canDelete && order.status === "DRAFT" && (
                            <button type="button" className="btn btn-sm btn-outline-danger" onClick={() => void remove(order)}>
                              حذف
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {selected && (
        <>
          <Card title={`تنفيذ: ${selected.title}`}>
            <div className="row g-3">
              <div className="col-md-4">
                <p><strong>العميل:</strong> {selected.customer_name || "—"}</p>
                <p><strong>العقد:</strong> {selected.contract_title || "أمر مستقل"}</p>
                <p><strong>الحالة:</strong> <ServiceStatus status={selected.status} label={selected.status_display} /></p>
                <p><strong>مقابل الخدمة:</strong> {money(selected.service_charge)}</p>
                <p><strong>خامات قابلة للفوترة:</strong> {money(selected.materials_charge)}</p>
                <p><strong>تكلفة الخامات المصروفة:</strong> {money(selected.materials_cost)}</p>
                {selected.invoice_number && (
                  <p><strong>الفاتورة:</strong> {selected.invoice_number} <DocumentStatusBadge status={selected.invoice_status} /></p>
                )}
              </div>
              <div className="col-md-4">
                <h3 className="h6">قائمة المهام</h3>
                {selected.checklist.length === 0 ? (
                  <p className="muted">لا توجد مهام مسجلة.</p>
                ) : (
                  selected.checklist.map((item, index) => (
                    <label key={`${item.title}-${index}`} className="d-flex gap-2 align-items-center mb-2">
                      <input
                        type="checkbox"
                        checked={item.done}
                        disabled={!canEdit || ["DONE", "INVOICED", "CANCELLED"].includes(selected.status)}
                        onChange={() => void toggleChecklist(index)}
                      />
                      <span>{item.title}</span>
                    </label>
                  ))
                )}
              </div>
              <div className="col-md-4">
                <label className="field">
                  <span>الفني المسند</span>
                  <select value={assignTechnician} onChange={(e) => setAssignTechnician(e.target.value)}>
                    <option value="">— اختر الفني —</option>
                    {(employees.data ?? []).map((employee) => (
                      <option key={employee.id} value={employee.id}>{employee.full_name_ar}</option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span>ساعات التنفيذ الفعلية</span>
                  <input type="number" min="0" step="0.25" value={actualHours} onChange={(e) => setActualHours(e.target.value)} />
                </label>
                <label className="field">
                  <span>ملاحظات الإنجاز</span>
                  <textarea value={completionNotes} onChange={(e) => setCompletionNotes(e.target.value)} />
                </label>
              </div>
            </div>

            <div className="d-flex flex-wrap gap-2 mt-3">
              {canEdit && ["DRAFT", "ASSIGNED"].includes(selected.status) && (
                <button
                  type="button"
                  className="btn btn-outline-primary"
                  disabled={!assignTechnician}
                  onClick={() => void runAction(selected, "assign", { technician: Number(assignTechnician) })}
                >
                  إسناد الفني
                </button>
              )}
              {canEdit && selected.status === "ASSIGNED" && (
                <button type="button" className="btn btn-primary" onClick={() => void runAction(selected, "start")}>
                  بدء التنفيذ
                </button>
              )}
              {canEdit && selected.status === "IN_PROGRESS" && (
                <button
                  type="button"
                  className="btn btn-success"
                  onClick={() =>
                    void runAction(selected, "complete", {
                      actual_hours: actualHours || "0",
                      completion_notes: completionNotes,
                    })
                  }
                >
                  إنجاز وصرف الخامات
                </button>
              )}
              {canPost && ["ASSIGNED", "IN_PROGRESS"].includes(selected.status) && selected.materials.some((m) => !m.consumed) && (
                <button type="button" className="btn btn-outline-warning" onClick={() => {
                  if (
                    !window.confirm(
                      `صرف خامات أمر الشغل «${selected.title}» من المخزون؟ سيُخصم المخزون وتُسجّل تكلفة المواد على الأمر.`,
                    )
                  )
                    return;
                  void runAction(selected, "consume-materials");
                }}>
                  صرف الخامات الآن
                </button>
              )}
              {canEdit && selected.status === "DONE" && (
                <button type="button" className="btn btn-outline-secondary" onClick={() => void runAction(selected, "reopen")}>
                  إعادة فتح
                </button>
              )}
              {canEdit && ["DRAFT", "ASSIGNED", "IN_PROGRESS"].includes(selected.status) && (
                <button type="button" className="btn btn-outline-danger" onClick={() => {
                  if (
                    !window.confirm(
                      `إلغاء أمر الشغل «${selected.title}»؟ الأمر الملغى لا يُنفّذ ولا يُفوتر، ولا يمكن إعادته إلا بإعادة فتح.`,
                    )
                  )
                    return;
                  void runAction(selected, "cancel");
                }}>
                  إلغاء الأمر
                </button>
              )}
              {canPost && selected.status === "INVOICED" && (
                <button type="button" className="btn btn-outline-warning" onClick={() => {
                  if (
                    !window.confirm(
                      `فك فوترة أمر الشغل «${selected.title}»؟ سيعود الأمر غير مفوتر وتُعكس الفاتورة المرتبطة به.`,
                    )
                  )
                    return;
                  void runAction(selected, "release-invoice");
                }}>
                  فك الفوترة بعد حذف/عكس الفاتورة
                </button>
              )}
            </div>
          </Card>

          <Card title="خامات أمر الشغل">
            {canCreate && !["DONE", "INVOICED", "CANCELLED"].includes(selected.status) && (
              <form className="form-grid" onSubmit={addMaterial}>
                <label className="field">
                  <span>الخامة *</span>
                  <select
                    value={materialForm.product}
                    onChange={(e) => setMaterialForm((prev) => ({ ...prev, product: e.target.value }))}
                    required
                  >
                    <option value="">— اختر الخامة —</option>
                    {stockedProducts.map((product) => (
                      <option key={product.id} value={product.id}>
                        {product.name}{product.sku ? ` (${product.sku})` : ""}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span>المخزن</span>
                  <select
                    value={materialForm.warehouse}
                    onChange={(e) => setMaterialForm((prev) => ({ ...prev, warehouse: e.target.value }))}
                  >
                    <option value="">— المخزن الافتراضي للفرع —</option>
                    {availableWarehouses.map((warehouse) => (
                      <option key={warehouse.id} value={warehouse.id}>{warehouse.name} ({warehouse.code})</option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span>الكمية</span>
                  <input
                    type="number" min="0.001" step="0.001" value={materialForm.quantity}
                    onChange={(e) => setMaterialForm((prev) => ({ ...prev, quantity: e.target.value }))}
                  />
                </label>
                <label className="field">
                  <span>سعر بيع الخامة للعميل</span>
                  <input
                    type="number" min="0" step="0.01" value={materialForm.unit_price}
                    placeholder="سعر بيع المنتج"
                    onChange={(e) => setMaterialForm((prev) => ({ ...prev, unit_price: e.target.value }))}
                  />
                </label>
                <label className="field">
                  <span>ضريبة الخامة %</span>
                  <input
                    type="number" min="0" max="100" step="0.01" value={materialForm.tax_rate}
                    placeholder="ضريبة المنتج"
                    onChange={(e) => setMaterialForm((prev) => ({ ...prev, tax_rate: e.target.value }))}
                  />
                </label>
                <label className="field">
                  <span>تحميل العميل؟</span>
                  <select
                    value={materialForm.is_billable ? "yes" : "no"}
                    onChange={(e) => setMaterialForm((prev) => ({ ...prev, is_billable: e.target.value === "yes" }))}
                  >
                    <option value="yes">قابلة للفوترة</option>
                    <option value="no">تكلفة داخلية فقط</option>
                  </select>
                </label>
                <div className="form-actions">
                  <button type="submit" className="btn btn-primary">إضافة خامة</button>
                </div>
              </form>
            )}
            {selected.materials.length === 0 ? (
              <p className="muted">لا توجد خامات على هذا الأمر.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr><th>الخامة</th><th>المخزن</th><th>الكمية</th><th>سعر العميل</th><th>القيمة</th><th>التكلفة الفعلية</th><th>الصرف</th><th></th></tr>
                  </thead>
                  <tbody>
                    {selected.materials.map((material) => (
                      <tr key={material.id}>
                        <td>{material.product_name || material.product}<div className="muted">{material.product_sku || ""}</div></td>
                        <td>{material.warehouse_name || "الافتراضي"}</td>
                        <td>{material.quantity}</td>
                        <td>{material.is_billable ? money(material.unit_price) : "غير محمّلة"}</td>
                        <td>{money(material.charge_amount)}</td>
                        <td>{money(material.total_cost)}</td>
                        <td>
                          <StatusBadge tone={material.consumed ? "green" : "amber"}>
                            {material.consumed ? "مصروفة" : "غير مصروفة"}
                          </StatusBadge>
                        </td>
                        <td>
                          {canDelete && !material.consumed && (
                            <button type="button" className="btn btn-sm btn-outline-danger" onClick={() => void removeMaterial(material)}>
                              حذف
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
          <AttachmentsCard model="services.serviceorder" objectId={selected.id} />
        </>
      )}
        </>
      )}
    </div>
  );
}

export function ServiceReportsPage() {
  const companyId = useCompanyId();
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const reportUrl = `/services/reports/?${queryString({
    company: companyId ?? 0,
    date_from: dateFrom,
    date_to: dateTo,
  })}`;
  const report = useLoad<ServiceReport>(() => apiGet(reportUrl), [companyId, dateFrom, dateTo]);
  const data = report.data;

  return (
    <div>
      <PageHeader
        title="تقارير الخدمات"
        subtitle="الإيراد قبل الضريبة من فواتير مبيعات مرحّلة فقط — المسودات والمعكوسة لا تدخل الإيراد"
      />
      <Card title="فترة التقرير">
        <div className="d-flex flex-wrap gap-2 align-items-end">
          <label className="field">
            <span>من</span>
            <input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
          </label>
          <label className="field">
            <span>إلى</span>
            <input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
          </label>
          {(dateFrom || dateTo) && (
            <button type="button" className="btn btn-outline-secondary" onClick={() => { setDateFrom(""); setDateTo(""); }}>
              كل الفترات
            </button>
          )}
          <div className="form-actions">
            <ReportExport
              path={reportUrl.split("?")[0]}
              query={reportUrl.split("?")[1] ?? ""}
              disabled={!data}
            />
          </div>
        </div>
      </Card>

      {report.loading ? (
        <Loading />
      ) : report.error ? (
        <ErrorBox message={report.error} />
      ) : data ? (
        <>
          <div className="row g-3 mb-3">
            <div className="col-md-4"><Card title="إيراد الخدمات المرحّل قبل الضريبة"><strong className="fs-4">{money(data.total_revenue)}</strong></Card></div>
            <div className="col-md-4"><Card title="أوامر منفذة غير مفوترة"><strong className="fs-4">{money(data.unbilled_total)}</strong><div className="muted">{data.unbilled_done.length} أمر</div></Card></div>
            <div className="col-md-4"><Card title="أوامر مفتوحة بلا فني"><strong className="fs-4">{data.unassigned_open}</strong></Card></div>
          </div>

          <Card title="الإيراد حسب العقد">
            <ReportRows rows={data.revenue_by_contract.map((row) => [row.name, money(row.revenue), String(row.invoices)])} headers={["العقد", "الإيراد قبل الضريبة", "فواتير"]} />
          </Card>
          <Card title="الإيراد حسب العميل">
            <ReportRows rows={data.revenue_by_customer.map((row) => [row.name, money(row.revenue), String(row.invoices)])} headers={["العميل", "الإيراد قبل الضريبة", "فواتير"]} />
          </Card>
          <Card title="الإيراد حسب الفترة">
            <ReportRows rows={data.revenue_by_period.map((row) => [row.period, money(row.revenue)])} headers={["الشهر", "الإيراد قبل الضريبة"]} />
          </Card>
          <Card title="الأوامر المفتوحة حسب الفني">
            <ReportRows
              rows={data.open_by_technician.map((row) => [row.technician_name, String(row.open_count), String(row.overdue_count)])}
              headers={["الفني", "مفتوح", "متأخر"]}
            />
          </Card>
          <Card title="أوامر منفذة غير مفوترة">
            {data.unbilled_done.length === 0 ? (
              <p className="muted">لا توجد أوامر منفذة بانتظار الفوترة.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead><tr><th>أمر الشغل</th><th>العميل</th><th>العقد</th><th>الفني</th><th>القيمة التقديرية</th><th>ملاحظة</th></tr></thead>
                  <tbody>
                    {data.unbilled_done.map((row) => (
                      <tr key={row.id}>
                        <td>{row.title}</td>
                        <td>{row.customer_name || "—"}</td>
                        <td>{row.contract_title || "مستقل"}</td>
                        <td>{row.technician_name || "—"}</td>
                        <td>{money(row.estimated_amount)}</td>
                        <td>{row.subscription_covered ? "العمالة داخل الاشتراك؛ القيمة للخامات فقط" : ""}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </>
      ) : null}
    </div>
  );
}

function ReportRows({ rows, headers }: { rows: string[][]; headers: string[] }) {
  if (rows.length === 0) return <p className="muted">لا توجد بيانات في الفترة المحددة.</p>;
  return (
    <div className="table-wrap">
      <table className="table">
        <thead><tr>{headers.map((header) => <th key={header}>{header}</th>)}</tr></thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={index}>{row.map((cell, cellIndex) => <td key={cellIndex}>{cell}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
