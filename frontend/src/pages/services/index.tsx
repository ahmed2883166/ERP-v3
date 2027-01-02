import { useMemo, useRef, useState, type FormEvent } from "react";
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
import { ExtraOptions } from "../../components/ExtraOptions";
import {
  Card,
  DataTable,
  DocumentStatusBadge,
  ErrorBox,
  Loading,
  PageHeader,
  StatusBadge,
  useLoad,
  type BadgeTone,
  type DataTableColumn, CreateLink } from "../../components/ui";
import { SectionTabPanel, SectionTabs } from "../../components/SectionTabs";
import { fmtDateDMY } from "../../dates";
import { usePermissions } from "../../permissions";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { resolveDefaultBranch } from "../../hooks/useDefaultBranch";
import { TablePrintPreview } from "../../components/TablePrint";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { fmtQty } from "../reports/format";
import { SearchSelect } from "../../components/SearchSelect";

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
  billing_mode: "ONE_OFF" | "MONTHLY" | "ANNUAL";
  billing_mode_display: string;
  price: string;
  hourly_rate: string;
  tax_rate: string;
  // نسبة الخصم من المنبع على العقد (WHT) — تُخصم من كل فاتورة عقد.
  wht_rate: string;
  // عملة العقد (MH-096): الفاتورة والأمر يرثانها، فخدمة بالدولار لا تُفوتر بالجنيه.
  currency: number | null;
  currency_code?: string;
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
  /** قيد صرف الخامة (service_material_issue) — يفتح كارت القيد. */
  journal_entry?: number | null;
  journal_number?: string | null;
  /** قيد ردّ الخامة (service_material_return) — الردّ الجزئي قيد مستقل. */
  return_journal_entry?: number | null;
  return_journal_number?: string | null;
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
  /** قيد أمر الشغل (تحويل تكلفة الخامات من 1240 إلى 5000 عند الإنجاز). */
  journal_entry?: number | null;
  journal_number?: string | null;
  amount: string;
  hourly_rate: string;
  tax_rate: string;
  bill_outside_subscription?: boolean;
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
  is_partial?: boolean;
  month_amount?: string;
  remaining_amount?: string;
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
  fixed_under_subscription_label: string;
  fixed_under_subscription: {
    id: number;
    title: string;
    customer_name: string | null;
    contract: number | null;
    contract_title: string;
    amount: string;
    completed_at: string | null;
    period: string;
    period_start: string;
    period_end: string;
  }[];
  fixed_under_subscription_total: string;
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

/**
 * أقسام شاشة عقد الخدمة بالشكل الموحّد: رئيسية · بنود (دورات الفوترة) · سجل.
 * فواتير الاشتراكات شاشة مستقلة (/services/dues) وليست تابًا هنا.
 * لا تاب «قيود»: العقد نفسه لا يُنشئ قيدًا، القيود على الفواتير وأوامر الشغل.
 */
const CONTRACT_TABS = [
  { key: "main", label: "رئيسية" },
  { key: "lines", label: "بنود" },
  { key: "log", label: "سجل" },
] as const;

type ContractTab = (typeof CONTRACT_TABS)[number]["key"];

/**
 * أقسام شاشة أمر الشغل بالشكل الموحّد: رئيسية · بنود (خامات الأمر) · قيود · سجل.
 * أمر الشغل هو اللي بيعمل قيود فعلية (قيد الأمر + قيود صرف/ردّ الخامات)،
 * فتاب «قيود» هنا له بيانات حقيقية، بخلاف شاشة العقد.
 */
const ORDER_TABS = [
  { key: "main", label: "رئيسية" },
  { key: "lines", label: "بنود" },
  { key: "entries", label: "قيود" },
  { key: "log", label: "سجل" },
] as const;

type OrderTab = (typeof ORDER_TABS)[number]["key"];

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
  // في وضع الكروت الخلية flex عمودي بيمدّ العناصر بعرض الكارت، فالشارة
  // تتلفّ في span محاذي للبداية عشان تفضل بعرض المحتوى زي باقي الشاشات.
  return (
    <span style={{ alignSelf: "flex-start" }}>
      <StatusBadge tone={statusTone(status)}>{label || status}</StatusBadge>
    </span>
  );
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
  // تاب الشاشة: القائمة مفتوحة افتراضيًا، ودورات الفوترة تُفتح عند اختيار عقد.
  const [contractTab, setContractTab] = useState<ContractTab>("log");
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
  // عملات الشركة غير الأساسية: العقد بعملة أجنبية يرثها أمره وفاتورته.
  const currencies = useLoad<{
    base_currency: { id: number; code: string; name_ar: string };
    currencies: { id: number; code: string; name_ar: string }[];
  }>(
    () => apiGet(`/currency/list/?company=${companyId ?? 0}`),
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
  const [cycleThrough, setCycleThrough] = useState("");
  // شاشتان: قائمة العقود ومسار إنشاء عقد.
  const isNew = Boolean(useMatch("/services/contracts/new"));
  const navigate = useNavigate();
  const [form, setForm] = useState({
    customer: "",
    branch: resolveDefaultBranch(),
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
    wht_rate: "0",
    // عملة العقد: فارغة = عملة الشركة الأساسية (MH-096).
    currency: "",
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
      branch: resolveDefaultBranch(),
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
      wht_rate: "0",
      currency: "",
      billing_day: "1",
      notes: "",
    });
  };

  const startEdit = (contract: ServiceContract) => {
    setEditing(contract);
    setSelected(contract);
    // شاشة التعديل هي نفس شاشة الإنشاء: بلا تنقّل كان الزر لا يفتح شيئًا.
    navigate("/services/contracts/new");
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
      wht_rate: contract.wht_rate ?? "0",
      currency: contract.currency ? String(contract.currency) : "",
      billing_day: String(contract.billing_day || 1),
      notes: contract.notes || "",
    });
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (editing ? !canEdit : !canCreate) return;
    setError(null);
    setMessage(null);
    setSaving(true);
    try {
      const body: Record<string, unknown> = {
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
        wht_rate: form.wht_rate || "0",
        // عملة العقد تُرسل عند الإنشاء فقط: تغيير عملة عقد صدرت له دورات
        // فوترة يخلط عملتين على نفس العقد (التجديد = عقد جديد).
        currency: form.currency ? Number(form.currency) : null,
        billing_day: Number(form.billing_day || 1),
        notes: form.notes,
      };
      if (editing) delete body.currency;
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
        cycleThrough ? { period: cyclePeriod, through_date: cycleThrough } : { period: cyclePeriod },
      );
      await refresh();
      setMessage(
        `دورة ${fmtDateDMY(cycle.period_start)} إلى ${fmtDateDMY(cycle.period_end)}: فاتورة مسودة ${cycle.invoice_number || ""} بإجمالي ${money(cycle.invoice_total)}.` +
          (cycle.is_partial
            ? ` فوترة جزئية — متبقي الشهر ${money(cycle.remaining_amount)} يُفوتر لاحقًا بنفس الزر حتى تاريخ لاحق.`
            : ""),
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر توليد دورة الفوترة");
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

      {isNew && (editing ? canEdit : canCreate) && (
        <Card title={editing ? "تعديل عقد خدمة" : "عقد خدمة جديد"}>
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>العميل *</span>
              <SearchSelect
                bare
                required
                ariaLabel="العميل"
                value={form.customer}
                onChange={(v) => setF("customer", v)}
                emptyLabel={null}
                placeholder="اكتب الاسم أو الموبايل"
                options={(customers.data ?? []).map((customer) => ({
                  value: String(customer.id),
                  label: customer.name,
                  extra: [customer.phone, customer.tax_number].filter(Boolean).join(" "),
                }))}
              />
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
              <span>طريقة الفوترة</span>
              <select value={form.billing_mode} onChange={(e) => setF("billing_mode", e.target.value)}>
                <option value="ONE_OFF">مرة واحدة / حسب أوامر الشغل</option>
                <option value="MONTHLY">اشتراك شهري</option>
                <option value="ANNUAL">اشتراك سنوي</option>
              </select>
            </label>
            <label className="field">
              <span>
                {form.billing_mode === "MONTHLY"
                  ? "قيمة الاشتراك الشهري"
                  : form.billing_mode === "ANNUAL"
                    ? "قيمة الاشتراك السنوي"
                    : "سعر العقد"}
              </span>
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
              <span>نسبة الخصم من المنبع %</span>
              <input
                type="number"
                min="0"
                max="100"
                step="0.01"
                value={form.wht_rate}
                onChange={(e) => setF("wht_rate", e.target.value)}
              />
            </label>
            <label className="field">
              <span>عملة العقد</span>
              <select
                value={form.currency}
                onChange={(e) => setF("currency", e.target.value)}
                disabled={editing !== null}
                title={editing !== null ? "عملة العقد لا تتغير بعد إنشائه — التجديد بعملة أخرى عقد جديد." : undefined}
              >
                <option value="">
                  — عملة الشركة ({currencies.data?.base_currency?.code ?? "…"}) —
                </option>
                {(currencies.data?.currencies ?? [])
                  .filter((c) => c.id !== currencies.data?.base_currency?.id)
                  .map((c) => (
                    <option key={c.id} value={String(c.id)}>
                      {c.code} — {c.name_ar}
                    </option>
                  ))}
              </select>
              <small className="muted">
                العقد بالعملة الأجنبية يُفوتر بها بسعر صرف تاريخ الفاتورة.
              </small>
            </label>
            <label className="field">
              <span>تاريخ البدء</span>
              <DateInput value={form.start_date} onChange={(v) => setF("start_date", v)} />
            </label>
            <label className="field">
              <span>تاريخ الانتهاء</span>
              <DateInput value={form.end_date} onChange={(v) => setF("end_date", v)} />
            </label>
            {form.billing_mode === "MONTHLY" && (
              <label className="field">
                <span>يوم الفوترة الشهري</span>
                <input type="number" min="1" max="28" value={form.billing_day} onChange={(e) => setF("billing_day", e.target.value)} />
              </label>
            )}
            {/* خيارات إضافية (قرار ٢ يناير): التصنيف والوصف والملاحظات ويوم
                الفوترة ثانوية. أسعار العقد والضريبة والخصم من المنبع والعملة
                والتواريخ تفضل ظاهرة دايمًا لأنها بتحرك الفاتورة. */}
            <ExtraOptions label="خيارات إضافية (تصنيف · وصف · ملاحظات)">
              <label className="field">
              <span>التصنيف</span>
              <input value={form.category} onChange={(e) => setF("category", e.target.value)} />
            </label>
            <label className="field">
              <span>الوصف</span>
              <textarea value={form.description} onChange={(e) => setF("description", e.target.value)} />
            </label>
            <label className="field">
              <span>ملاحظات</span>
              <textarea value={form.notes} onChange={(e) => setF("notes", e.target.value)} />
            </label>
            </ExtraOptions>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "إنشاء العقد"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/services/contracts">رجوع للقائمة</Link>
              {editing && (
                <Button variant="outline-secondary" type="button" onClick={resetForm}>
                  إلغاء التعديل
                </Button>
              )}
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <SectionTabs
        tabs={CONTRACT_TABS}
        active={contractTab}
        onChange={setContractTab}
        idPrefix="service-contracts"
        ariaLabel="أقسام عقود الخدمات"
      />
      <SectionTabPanel tab="main" active={contractTab === "main"} idPrefix="service-contracts">
      {!selected && (
        <Card title="عقود الخدمات">
          <p className="muted" style={{ margin: 0 }}>
            اختر عقدًا من تاب «السجل» لعرض بياناته ودورات فوترته، أو أنشئ عقدًا جديدًا.
          </p>
          <div className="form-actions" style={{ marginTop: "0.75rem" }}>
            {canCreate && (
              <CreateLink className="btn btn-primary" to="/services/contracts/new" onClick={resetForm}>
                + عقد جديد
              </CreateLink>
            )}
            {canPost && (
              <Link className="btn btn-outline-secondary" to="/services/dues">
                فواتير الاشتراكات المستحقة
              </Link>
            )}
          </div>
        </Card>
      )}
      {selected && (
        <Card title={`بيانات العقد: ${selected.title}`}>
          <div className="form-grid">
            <div><span className="muted">العميل</span><div>{selected.customer_name || "—"}</div></div>
            <div><span className="muted">نوع الخدمة</span><div>{selected.service_type || "—"}</div></div>
            <div><span className="muted">من</span><div>{fmtDateDMY(selected.start_date)}</div></div>
            <div><span className="muted">إلى</span><div>{selected.end_date ? fmtDateDMY(selected.end_date) : "—"}</div></div>
            <div><span className="muted">قيمة العقد</span><div>{money(selected.price)}</div></div>
            <div><span className="muted">الحالة</span><div><ServiceStatus status={selected.status} label={selected.status_display} /></div></div>
            <div><span className="muted">دورات الفوترة</span><div>{selected.cycles_count}</div></div>
            <div><span className="muted">أوامر شغل مفتوحة</span><div>{selected.open_orders_count}</div></div>
          </div>
          <div className="form-actions" style={{ marginTop: "0.75rem" }}>
            <Button variant="primary" type="button" onClick={() => setContractTab("lines")}>
              دورات الفوترة
            </Button>
            <Button variant="outline-secondary" type="button" onClick={() => setContractTab("log")}>
              السجل
            </Button>
          </div>
        </Card>
      )}
      </SectionTabPanel>
      <SectionTabPanel tab="log" active={contractTab === "log"} idPrefix="service-contracts">
      <Card title="عقود الخدمات">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/services/contracts/new" onClick={resetForm}>+ عقد جديد</CreateLink>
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
          <EmptyState title="لا توجد عقود خدمات بعد." />
        ) : (
          <div className="table-wrap">
            {/* عمود الإجراءات مثبّت: الجدول ١٠ أعمدة فيخرج عن الشاشة عند 1366،
                وكانت أزرار الصف تختفي خارج الحافة اليسرى. */}
            <DataTable
              columns={[
                         {
                  key: "c1",
                  header: "العقد",
                  render: (contract) => <>{contract.title}<div className="muted">{contract.service_type} {contract.category}</div></>,
                },
                         { key: "c2", header: "العميل", render: (contract) => contract.customer_name || "—" },
                         { key: "c5", header: "السعر", numeric: true, render: (contract) => money(contract.price) },
                         {
                  key: "c6",
                  header: "الفترة",
                  text: true,
                  render: (contract) => (
                    <>
                      <div>من {fmtDateDMY(contract.start_date)}</div>
                      <div>إلى {contract.end_date ? fmtDateDMY(contract.end_date) : "مفتوح"}</div>
                    </>
                  ),
                },
                         {
                  key: "c9",
                  header: "الحالة",
                  render: (contract) => <ServiceStatus status={contract.status} label={contract.status_display} />,
                },
                         {
                  key: "actions",
                  header: "إجراءات",
                  render: (contract) => (
                    <div className="d-flex flex-wrap gap-1">
                      <Button variant="outline-primary" size="sm" type="button" onClick={() => {
                          setSelected(contract);
                          setContractTab("lines");
                        }}
                      >
                        التفاصيل
                      </Button>
                      {canEdit && !["COMPLETED", "CANCELLED"].includes(contract.status) && (
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => startEdit(contract)}>
                          تعديل
                        </Button>
                      )}
                      {canEdit && contract.status === "DRAFT" && (
                        <Button variant="primary" size="sm" className="btn-success" type="button" onClick={() => void action(contract, "activate")}>
                          تفعيل
                        </Button>
                      )}
                      {canEdit && contract.status === "ACTIVE" && (
                        <Button variant="primary" size="sm" className="btn-outline-success" type="button" onClick={() => void action(contract, "complete")}>
                          إكمال
                        </Button>
                      )}
                      {canEdit && ["DRAFT", "ACTIVE"].includes(contract.status) && (
                        <Button variant="outline-danger" size="sm" type="button" onClick={() => void action(contract, "cancel")}>
                          إلغاء
                        </Button>
                      )}
                      {canDelete && contract.status === "DRAFT" && (
                        <Button variant="outline-danger" size="sm" type="button" onClick={() => void remove(contract)}>
                          حذف
                        </Button>
                      )}
                    </div>
                  ),
                },
                       ]}
              rows={contracts.data ?? []}
              rowKey={(contract) => contract.id}
  tableClassName="table--mobile-cards"
/>
          </div>
        )}
      </Card>

      </SectionTabPanel>
      <SectionTabPanel tab="lines" active={contractTab === "lines"} idPrefix="service-contracts">
      {!selected && <EmptyState title="اختر عقدًا من القائمة (زر «الدورات») لعرض دورات فوترته." />}
      {selected && (
        <>
          <Card title={`دورات فوترة: ${selected.title}`}>
            {["MONTHLY", "ANNUAL"].includes(selected.billing_mode) && canPost && ["ACTIVE", "COMPLETED"].includes(selected.status) && (
              <div className="d-flex flex-wrap gap-2 align-items-end mb-3">
                <label className="field">
                  <span>{selected.billing_mode === "ANNUAL" ? "أي يوم داخل سنة الدورة" : "أي يوم داخل شهر الدورة"}</span>
                  <DateInput value={cyclePeriod} onChange={(v) => setCyclePeriod(v)} />
                </label>
                <label className="field">
                  <span>فوترة جزئية حتى (اختياري — تاريخ منقضٍ)</span>
                  <DateInput value={cycleThrough} onChange={(v) => setCycleThrough(v)} />
                </label>
                <Button variant="primary" type="button" onClick={() => void generateCycle()}>
                  {cycleThrough ? "توليد فوترة جزئية" : "توليد دورة الشهر"}
                </Button>
                <span className="muted" style={{ fontSize: "0.8rem" }}>
                  بلا تاريخ جزئي تُفوتر قيمة الشهر كاملة. بالجزئي يُفوتر المنقضي فقط بسقف متبقي الشهر.
                </span>
              </div>
            )}
            {cycles.loading ? (
              <Loading />
            ) : (cycles.data ?? []).length === 0 ? (
              <EmptyState title="لا توجد دورات فوترة لهذا العقد." />
            ) : (
              <DataTable
                columns={[
                  {
                    key: "c1",
                    header: "الفترة",
                    text: true,
                    render: (cycle) => (
                      <>
                        <div>من {fmtDateDMY(cycle.period_start)}</div>
                        <div>إلى {fmtDateDMY(cycle.period_end)}</div>
                      </>
                    ),
                  },
                  {
                    key: "c2",
                    header: "الاشتراك",
                    numeric: true,
                    render: (cycle) => (
                      <>{money(cycle.amount)}{cycle.is_partial ? (
                        <div className="text-muted" style={{ fontSize: "0.75rem" }}>
                          جزئية — متبقي {money(cycle.remaining_amount)}
                        </div>
                      ) : null}</>
                    ),
                  },
                  { key: "c3", header: "الفاتورة", render: (cycle) => cycle.invoice_number || "—" },
                  {
                    key: "c4",
                    header: "إجمالي الفاتورة",
                    numeric: true,
                    render: (cycle) => money(cycle.invoice_total),
                  },
                  {
                    key: "c5",
                    header: "حالة الفاتورة",
                    render: (cycle) => <DocumentStatusBadge status={cycle.invoice_status} />,
                  },
                  {
                    key: "c6",
                    header: "حالة الدورة",
                    render: (cycle) => <ServiceStatus status={cycle.status} label={cycle.status_display} />,
                  },
                ]}
                rows={cycles.data ?? []}
                rowKey={(cycle) => cycle.id}
  tableClassName="table--mobile-cards"
/>
            )}
          </Card>
          <AttachmentsCard model="services.servicecontract" objectId={selected.id} />
        </>
      )}
      </SectionTabPanel>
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
  // صف التفاصيل عند الطلب: صف واحد مفتوح في كل مرة.
  const [expandedId, setExpandedId] = useState<number | null>(null);
  // كارت القيد المفتوح من سطر تفاصيل الخامة.
  const [journalFor, setJournalFor] = useState<number | null>(null);
  // عنوان الكارت يفرّق بين قيد الأمر وقيد صرف الخامة — الاتنين بيفتحوا نفس الكارت.
  const [journalTitle, setJournalTitle] = useState("قيد صرف خامة");
  const [invoiceSelection, setInvoiceSelection] = useState<number[]>([]);
  const [assignTechnician, setAssignTechnician] = useState("");
  const [actualHours, setActualHours] = useState("0");
  const [completionNotes, setCompletionNotes] = useState("");
  // تاب الشاشة: السجل مفتوح افتراضيًا، والبنود/القيود تُفتح عند اختيار أمر.
  const [orderTab, setOrderTab] = useState<OrderTab>("log");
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
    branch: resolveDefaultBranch(),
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
  // خارج نطاق الاشتراك: يُفوتر بقيمته فوق الاشتراك (التزام أداء منفصل).
  const [billOutside, setBillOutside] = useState(false);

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
    setOrderTab("main");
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
      branch: resolveDefaultBranch(),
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
    setBillOutside(false);
  };

  const startEdit = (order: ServiceOrder) => {
    setEditing(order);
    selectOrder(order);
    // شاشة التعديل هي نفس شاشة الإنشاء: بلا تنقّل كان الزر لا يفتح شيئًا.
    navigate("/services/orders/new");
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
    setBillOutside(Boolean(order.bill_outside_subscription));
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (editing ? !canEdit : !canCreate) return;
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
        bill_outside_subscription: billOutside,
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

      {isNew && (editing ? canEdit : canCreate) && (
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
              <SearchSelect
                bare
                ariaLabel="العميل"
                value={form.customer}
                onChange={(v) => setF("customer", v)}
                emptyLabel="— من العقد —"
                placeholder="اكتب الاسم أو الموبايل"
                options={(customers.data ?? []).map((customer) => ({
                  value: String(customer.id),
                  label: customer.name,
                  extra: [customer.phone, customer.tax_number].filter(Boolean).join(" "),
                }))}
              />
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
              <DateInput value={form.scheduled_date} onChange={(v) => setF("scheduled_date", v)} />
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
            <label
              className="field"
              title="لو مفتوحة، قيمة الأمر الثابتة تُفوتر فوق قيمة الاشتراك في دورة العقد كالتزام أداء منفصل. لو مقفولة، الاشتراك يغطي الخدمة."
            >
              <span>خارج نطاق الاشتراك</span>
              <span style={{ display: "flex", alignItems: "center", gap: "0.5rem", minHeight: 38 }}>
                <input
                  type="checkbox"
                  checked={billOutside}
                  onChange={(e) => setBillOutside(e.target.checked)}
                  style={{ width: "1.05rem", height: "1.05rem", minHeight: "auto", margin: 0, flex: "0 0 auto" }}
                />
                <span style={{ fontSize: "0.85rem" }}>يُفوتر فوق الاشتراك</span>
              </span>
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
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "إنشاء أمر الشغل"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/services/orders">رجوع للقائمة</Link>
              {editing && (
                <Button variant="outline-secondary" type="button" onClick={resetForm}>
                  إلغاء التعديل
                </Button>
              )}
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <SectionTabs
        tabs={ORDER_TABS}
        active={orderTab}
        onChange={setOrderTab}
        idPrefix="service-orders"
        ariaLabel="أقسام أوامر الشغل"
      />
      <SectionTabPanel tab="log" active={orderTab === "log"} idPrefix="service-orders">
      <Card title="أوامر الشغل">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/services/orders/new" onClick={resetForm}>+ أمر شغل جديد</CreateLink>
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
            <Button variant="primary" type="button" disabled={pending === "create-invoice"} onClick={() => void createInvoice()}
            >
              إنشاء فاتورة مسودة للأوامر المحددة ({invoiceSelection.length})
            </Button>
            <span className="muted">أوامر الاشتراك الشهري تُفوتر من دورة العقد، لا من هنا.</span>
          </div>
        )}
        {orders.loading ? (
          <Loading />
        ) : orders.error ? (
          <ErrorBox message={orders.error} />
        ) : (orders.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد أوامر شغل بعد." />
        ) : (
          <DataTable
            columns={[
              {
                key: "check",
                header: "",
                render: (order) => (
                  <input
                    type="checkbox"
                    aria-label={`اختيار ${order.title}`}
                    disabled={
                      !(
                        order.status === "DONE" &&
                        !["MONTHLY", "ANNUAL"].includes(order.contract_billing_mode ?? "")
                      )
                    }
                    checked={invoiceSelection.includes(order.id)}
                    onChange={(e) =>
                      setInvoiceSelection((prev) =>
                        e.target.checked ? [...prev, order.id] : prev.filter((id) => id !== order.id),
                      )
                    }
                  />
                ),
              },
              {
                key: "c1",
                header: "أمر الشغل",
                text: true,
                render: (order) => (
                  <>{order.title}<div className="muted">{order.branch_name || ""}</div></>
                ),
              },
              {
                key: "c2",
                header: "العميل / العقد",
                text: true,
                render: (order) => (
                  <>{order.customer_name || "—"}<div className="muted">{order.contract_title || "مستقل"}</div></>
                ),
              },
              { key: "c3", header: "التاريخ", date: true, render: (order) => fmtDateDMY(order.scheduled_date) },
              {
                key: "c4",
                header: "الحالة",
                render: (order) => (
                  <>
                    <ServiceStatus status={order.status} label={order.status_display} />
                    {order.journal_entry ? (
                      <div>
                        <JournalInlineLink
                          number={order.journal_number}
                          onClick={() => {
                            setJournalTitle("قيد أمر الشغل");
                            setJournalFor(Number(order.journal_entry));
                          }}
                        />
                      </div>
                    ) : null}
                    {order.invoice_number && (
                      <div className="muted">{order.invoice_number} <DocumentStatusBadge status={order.invoice_status} /></div>
                    )}
                  </>
                ),
              },
              {
                key: "actions",
                header: "إجراءات",
                render: (order) => (
                  <div className="d-flex flex-wrap gap-1">
                    <Button variant="outline-primary" size="sm" type="button" onClick={() => selectOrder(order)}>
                      التنفيذ
                    </Button>
                    {canEdit && !["INVOICED", "CANCELLED"].includes(order.status) && (
                      <Button variant="outline-secondary" size="sm" type="button" onClick={() => startEdit(order)}>
                        تعديل
                      </Button>
                    )}
                    {canDelete && order.status === "DRAFT" && (
                      <Button variant="outline-danger" size="sm" type="button" onClick={() => void remove(order)}>
                        حذف
                      </Button>
                    )}
                    <Button
                      variant="outline-secondary"
                      size="sm"
                      type="button"
                      onClick={() => setExpandedId(expandedId === order.id ? null : order.id)}
                    >
                      {expandedId === order.id ? "إخفاء التفاصيل" : "التفاصيل"}
                    </Button>
                  </div>
                ),
              },
            ]}
            rows={orders.data ?? []}
            rowKey={(order) => order.id}
            renderDetailRow={(order) =>
              expandedId === order.id ? (
              <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
                <span>الفني: <strong>{order.technician_name || "—"}</strong></span>
                <span>الأولوية: <strong>{order.priority_display || "—"}</strong></span>
                <span>ساعات فعلية: <strong>{fmtQty(order.actual_hours)}</strong></span>
                <span>قابل للفوترة: <strong>{money(order.billable_amount)}</strong></span>
              </div>
              ) : null
            }
            tableClassName="table--mobile-cards"
          />
        )}
      </Card>
      </SectionTabPanel>

      <SectionTabPanel tab="main" active={orderTab === "main"} idPrefix="service-orders">
      {!selected && (
        <Card title="أوامر الشغل">
          <p className="muted" style={{ margin: 0 }}>
            اختر أمر شغل من تاب «السجل» لعرض بياناته وخاماته وقيوده.
          </p>
          <div className="form-actions" style={{ marginTop: "0.75rem" }}>
            {canCreate && (
              <CreateLink className="btn btn-primary" to="/services/orders/new" onClick={resetForm}>
                + أمر شغل جديد
              </CreateLink>
            )}
          </div>
        </Card>
      )}
      {selected && (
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
                  <EmptyState title="لا توجد مهام مسجلة." />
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
                <Button variant="outline-primary" type="button" disabled={!assignTechnician} onClick={() => void runAction(selected, "assign", { technician: Number(assignTechnician) })}
                >
                  إسناد الفني
                </Button>
              )}
              {canEdit && selected.status === "ASSIGNED" && (
                <Button variant="primary" type="button" onClick={() => void runAction(selected, "start")}>
                  بدء التنفيذ
                </Button>
              )}
              {canEdit && selected.status === "IN_PROGRESS" && (
                <Button variant="primary" className="btn-success" type="button" onClick={() =>
                    void runAction(selected, "complete", {
                      actual_hours: actualHours || "0",
                      completion_notes: completionNotes,
                    })
                  }
                >
                  إنجاز وصرف الخامات
                </Button>
              )}
              {canPost && ["ASSIGNED", "IN_PROGRESS"].includes(selected.status) && selected.materials.some((m) => !m.consumed) && (
                <Button variant="primary" className="btn-outline-warning" type="button" onClick={() => {
                  if (
                    !window.confirm(
                      `صرف خامات أمر الشغل «${selected.title}» من المخزون؟ سيُخصم المخزون وتُسجّل تكلفة المواد على الأمر.`,
                    )
                  )
                    return;
                  void runAction(selected, "consume-materials");
                }}>
                  صرف الخامات الآن
                </Button>
              )}
              {canEdit && selected.status === "DONE" && (
                <Button variant="outline-secondary" type="button" onClick={() => void runAction(selected, "reopen")}>
                  إعادة فتح
                </Button>
              )}
              {canEdit && ["DRAFT", "ASSIGNED", "IN_PROGRESS"].includes(selected.status) && (
                <Button variant="outline-danger" type="button" onClick={() => {
                  if (
                    !window.confirm(
                      `إلغاء أمر الشغل «${selected.title}»؟ الأمر الملغى لا يُنفّذ ولا يُفوتر، ولا يمكن إعادته إلا بإعادة فتح.`,
                    )
                  )
                    return;
                  void runAction(selected, "cancel");
                }}>
                  إلغاء الأمر
                </Button>
              )}
              {canPost && selected.status === "INVOICED" && (
                <Button variant="primary" className="btn-outline-warning" type="button" onClick={() => {
                  if (
                    !window.confirm(
                      `فك فوترة أمر الشغل «${selected.title}»؟ سيعود الأمر غير مفوتر وتُعكس الفاتورة المرتبطة به.`,
                    )
                  )
                    return;
                  void runAction(selected, "release-invoice");
                }}>
                  فك الفوترة بعد حذف/عكس الفاتورة
                </Button>
              )}
            </div>
          </Card>
      )}
      </SectionTabPanel>

      <SectionTabPanel tab="lines" active={orderTab === "lines"} idPrefix="service-orders">
      {selected && (
        <>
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
              <EmptyState title="لا توجد خامات على هذا الأمر." />
            ) : (
              <DataTable
                columns={[
                           {
                    key: "c1",
                    header: "الخامة",
                    render: (material) => <>{material.product_name || material.product}<div className="muted">{material.product_sku || ""}</div></>,
                  },
                           {
                    key: "c2",
                    header: "المخزن",
                    render: (material) => material.warehouse_name || "الافتراضي",
                  },
                           { key: "c3", header: "الكمية", render: (material) => material.quantity },
                           {
                    key: "c4",
                    header: "سعر العميل",
                    numeric: true,
                    render: (material) => material.is_billable ? money(material.unit_price) : "غير محمّلة",
                  },
                           {
                    key: "c5",
                    header: "القيمة",
                    numeric: true,
                    render: (material) => money(material.charge_amount),
                  },
                           {
                    key: "actions",
                    header: "",
                    render: (material) => (
                      <>
                      {canDelete && !material.consumed ? (
                       <Button variant="outline-danger" size="sm" type="button" onClick={() => void removeMaterial(material)}>
                         حذف
                       </Button>
                     ) : (
                       "—"
                     )}{" "}
                      <Button
                        variant="outline-secondary"
                        size="sm"
                        type="button"
                        onClick={() => setExpandedId(expandedId === material.id ? null : material.id)}
                      >
                        {expandedId === material.id ? "إخفاء التفاصيل" : "التفاصيل"}
                      </Button>
                      </>
                    ),
                  },
                         ]}
                rows={selected.materials}
        renderDetailRow={(material) =>
          expandedId === material.id ? (
          <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
            <span>التكلفة الفعلية: <strong>{money(material.total_cost)}</strong></span>
            <span>الصرف: <strong>{(
                      <StatusBadge tone={material.consumed ? "green" : "amber"}>
                        {material.consumed ? "مصروفة" : "غير مصروفة"}
                      </StatusBadge>
                    )}</strong></span>
            {material.journal_entry ? (
              <JournalInlineLink
                number={material.journal_number}
                onClick={() => {
                  setJournalTitle("قيد صرف خامة");
                  setJournalFor(material.journal_entry ?? null);
                }}
              />
            ) : null}
            {/* الردّ الكامل يعكس قيد الصرف ويُفرّغ journal_entry، فاللينك لازم
                يبقى بره شرط الصرف وإلا اختفى قيد الردّ من الشاشة. */}
            {material.return_journal_entry ? (
              <JournalInlineLink
                number={material.return_journal_number}
                onClick={() => {
                  setJournalTitle("قيد ردّ خامة");
                  setJournalFor(material.return_journal_entry ?? null);
                }}
              />
            ) : null}
          </div>
          ) : null
        }
                rowKey={(material) => material.id}
  tableClassName="table--mobile-cards"
/>
            )}
          </Card>
          <AttachmentsCard model="services.serviceorder" objectId={selected.id} />
        </>
      )}
      </SectionTabPanel>

      <SectionTabPanel tab="entries" active={orderTab === "entries"} idPrefix="service-orders">
      {selected && (
          <Card title="قيود أمر الشغل">
            <div className="d-flex flex-column gap-2">
              <div>
                <span className="muted">قيد أمر الشغل: </span>
                {selected.journal_entry ? (
                  <JournalInlineLink
                    number={selected.journal_number}
                    onClick={() => {
                      setJournalTitle("قيد أمر شغل");
                      setJournalFor(selected.journal_entry ?? null);
                    }}
                  />
                ) : (
                  <span className="muted">لا يوجد — القيد يتولد عند إنجاز الأمر بصرف خامات.</span>
                )}
              </div>
              {selected.materials.map((material) => (
                <div key={`j-${material.id}`} className="d-flex flex-wrap gap-2 align-items-center">
                  <span>{material.product_name || material.product_sku || `خامة #${material.id}`}</span>
                  <span className="muted">صرف:</span>
                  {material.journal_entry ? (
                    <JournalInlineLink
                      number={material.journal_number}
                      onClick={() => {
                        setJournalTitle("قيد صرف خامة");
                        setJournalFor(material.journal_entry ?? null);
                      }}
                    />
                  ) : (
                    <span className="muted">—</span>
                  )}
                  {material.return_journal_entry ? (
                    <>
                      <span className="muted">ردّ:</span>
                      <JournalInlineLink
                        number={material.return_journal_number}
                        onClick={() => {
                          setJournalTitle("قيد ردّ خامة");
                          setJournalFor(material.return_journal_entry ?? null);
                        }}
                      />
                    </>
                  ) : null}
                </div>
              ))}
              {selected.materials.length === 0 && (
                <span className="muted">مفيش خامات مصروفة على الأمر — فمفيش قيود صرف.</span>
              )}
            </div>
          </Card>
      )}
      </SectionTabPanel>
        </>
      )}
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title={journalTitle} onClose={() => setJournalFor(null)} />
      )}
    </div>
  );
}

/** عدد صحيح بأرقام لاتينية وبفاصل آلاف — معيار البرنامج §4 (بلا كسور). */
function fmtCount(value: number | string | null | undefined): string {
  const n = typeof value === "string" ? Number(value) : value;
  if (n == null || Number.isNaN(n)) return "0";
  return Number(n).toLocaleString("en-US");
}

/**
 * شهر التقرير يصل من الـAPI بصيغة «YYYY-MM» ويُعرض MM/YYYY — نفس ترتيب
 * dd/mm/yyyy في باقي الشاشات (اليوم يسقط لأن الفترة شهر كامل).
 */
function monthLabel(period: string): string {
  const match = /^(\d{4})-(\d{2})$/.exec(period ?? "");
  return match ? `${match[2]}/${match[1]}` : period || "—";
}

/** مجموع عمود في صفوف التقرير — يُستخدم في صف الإجماليات (tfoot). */
function sumOf<T>(rows: T[], pick: (row: T) => number | string | null | undefined): number {
  return rows.reduce((total, row) => total + Number(pick(row) || 0), 0);
}

/**
 * أقصى عرض لخلية النص الطويل في جدول «أوامر منفذة غير مفوترة».
 * بدونه يتسع الجدول (max-content) أكثر من الكارت عند 1280px فيُقص العمود
 * الأيسر — التقييد هنا محلي للشاشة ولا يغيّر معيار الجداول العام.
 */
const TEXT_CELL_STYLE = { maxWidth: "15rem" } as const;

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

  const byContract = data?.revenue_by_contract ?? [];
  const byCustomer = data?.revenue_by_customer ?? [];
  const byPeriod = data?.revenue_by_period ?? [];
  const byTechnician = data?.open_by_technician ?? [];
  const unbilled = data?.unbilled_done ?? [];

  const contractRevenue = sumOf(byContract, (row) => row.revenue);
  const contractInvoices = sumOf(byContract, (row) => row.invoices);
  const customerRevenue = sumOf(byCustomer, (row) => row.revenue);
  const customerInvoices = sumOf(byCustomer, (row) => row.invoices);
  const periodRevenue = sumOf(byPeriod, (row) => row.revenue);
  const openOrders = sumOf(byTechnician, (row) => row.open_count);
  const overdueOrders = sumOf(byTechnician, (row) => row.overdue_count);
  const unbilledAmount = sumOf(unbilled, (row) => row.estimated_amount);

  // أعمدة الجداول: المبالغ numeric (خانة .num بخط جدولي ومحاذاة واحدة)،
  // والنصوص الطويلة text (التفاف بلا قص).
  const contractColumns: DataTableColumn<ServiceReport["revenue_by_contract"][number]>[] = [
    { key: "name", header: "العقد", text: true, render: (row) => row.name || "—" },
    { key: "revenue", header: "الإيراد قبل الضريبة", numeric: true, render: (row) => money(row.revenue) },
    { key: "invoices", header: "فواتير", numeric: true, render: (row) => fmtCount(row.invoices) },
  ];
  const customerColumns: DataTableColumn<ServiceReport["revenue_by_customer"][number]>[] = [
    { key: "name", header: "العميل", text: true, render: (row) => row.name || "—" },
    { key: "revenue", header: "الإيراد قبل الضريبة", numeric: true, render: (row) => money(row.revenue) },
    { key: "invoices", header: "فواتير", numeric: true, render: (row) => fmtCount(row.invoices) },
  ];
  const periodColumns: DataTableColumn<ServiceReport["revenue_by_period"][number]>[] = [
    { key: "period", header: "الشهر", numeric: true, render: (row) => monthLabel(row.period) },
    { key: "revenue", header: "الإيراد قبل الضريبة", numeric: true, render: (row) => money(row.revenue) },
  ];
  const technicianColumns: DataTableColumn<ServiceReport["open_by_technician"][number]>[] = [
    { key: "technician_name", header: "الفني", text: true, render: (row) => row.technician_name || "—" },
    { key: "open_count", header: "مفتوح", numeric: true, render: (row) => fmtCount(row.open_count) },
    { key: "overdue_count", header: "متأخر", numeric: true, render: (row) => fmtCount(row.overdue_count) },
  ];
  const unbilledColumns: DataTableColumn<ServiceReport["unbilled_done"][number]>[] = [
    {
      key: "title",
      header: "أمر الشغل",
      text: true,
      render: (row) => (
        <div style={TEXT_CELL_STYLE}>
          {row.title || "—"}
          {row.subscription_covered && (
            <div className="muted small">العمالة داخل الاشتراك؛ القيمة للخامات فقط</div>
          )}
        </div>
      ),
    },
    {
      key: "customer_name",
      header: "العميل",
      text: true,
      render: (row) => (
        <div style={TEXT_CELL_STYLE}>
          {row.customer_name || "—"}
          <div className="muted small">{row.contract_title || "مستقل"}</div>
        </div>
      ),
    },
    { key: "technician_name", header: "الفني", text: true, render: (row) => row.technician_name || "—" },
    { key: "completed_at", header: "تاريخ التنفيذ", render: (row) => fmtDateDMY(row.completed_at) },
    { key: "estimated_amount", header: "القيمة التقديرية", numeric: true, render: (row) => money(row.estimated_amount) },
  ];
  const fixedUnderSubscriptionColumns: DataTableColumn<
    ServiceReport["fixed_under_subscription"][number]
  >[] = [
    {
      key: "title",
      header: "أمر الشغل",
      text: true,
      render: (row) => <div style={TEXT_CELL_STYLE}>{row.title || "—"}</div>,
    },
    {
      key: "customer_name",
      header: "العميل",
      text: true,
      render: (row) => (
        <div style={TEXT_CELL_STYLE}>
          {row.customer_name || "—"}
          <div className="muted small">{row.contract_title || "—"}</div>
        </div>
      ),
    },
    { key: "period", header: "الفترة", numeric: true, render: (row) => monthLabel(row.period) },
    { key: "period_start", header: "من", render: (row) => fmtDateDMY(row.period_start) },
    { key: "period_end", header: "إلى", render: (row) => fmtDateDMY(row.period_end) },
    { key: "amount", header: "القيمة الثابتة", numeric: true, render: (row) => money(row.amount) },
  ];

  // حاوية الجداول المعروضة: ورقة الطباعة تنسخها كما هي ببنودها.
  const printRef = useRef<HTMLDivElement>(null);
  const [showPrint, setShowPrint] = useState(false);
  return (
    <div ref={printRef}>
      <PageHeader
        title="تقارير الخدمات"
        subtitle="الإيراد قبل الضريبة من فواتير مبيعات مرحّلة فقط — المسودات والمعكوسة لا تدخل الإيراد"
      />
      <Card title="فترة التقرير">
        <div className="form-grid">
          <label className="field">
            <span>من</span>
            <DateInput value={dateFrom} onChange={(v) => setDateFrom(v)} />
          </label>
          <label className="field">
            <span>إلى</span>
            <DateInput value={dateTo} onChange={(v) => setDateTo(v)} />
          </label>
        </div>
        <ReportToolbar
          path={reportUrl.split("?")[0]}
          query={reportUrl.split("?")[1] ?? ""}
          disabled={!data}
        onPrint={() => setShowPrint(true)}
        />
        <div className="form-actions">
          {(dateFrom || dateTo) && (
            <Button variant="outline-secondary" type="button" onClick={() => {
                setDateFrom("");
                setDateTo("");
              }}
            >
              كل الفترات
            </Button>
          )}
        </div>
      </Card>

      {report.loading ? (
        <Loading />
      ) : report.error ? (
        <ErrorBox message={report.error} />
      ) : data ? (
        <>
          <div className="kpi-row">
            <div className="kpi">
              <span>إيراد الخدمات المرحّل قبل الضريبة</span>
              <strong>{money(data.total_revenue)}</strong>
            </div>
            <div className="kpi">
              <span>أوامر منفذة غير مفوترة</span>
              <strong>{money(data.unbilled_total)}</strong>
              <small>{fmtCount(unbilled.length)} أمر</small>
            </div>
            <div className="kpi kpi--accent">
              <span>أوامر مفتوحة بلا فني</span>
              <strong>{fmtCount(data.unassigned_open)}</strong>
            </div>
          </div>

          <Card title="الإيراد حسب العقد">
            <DataTable
              columns={contractColumns}
              rows={byContract}
              rowKey={(row, index) => `${row.id ?? "none"}-${index}`}
              emptyMessage="لا يوجد إيراد مرحّل على عقود في هذه الفترة."
              footer={
                <tr>
                  <td>الإجمالي</td>
                  <td className="num">{money(contractRevenue)}</td>
                  <td className="num">{fmtCount(contractInvoices)}</td>
                </tr>
              }
              tableClassName="table--mobile-cards"
            />
          </Card>

          <Card title="الإيراد حسب العميل">
            <DataTable
              columns={customerColumns}
              rows={byCustomer}
              rowKey={(row, index) => `${row.id ?? "none"}-${index}`}
              emptyMessage="لا يوجد إيراد مرحّل على عملاء في هذه الفترة."
              footer={
                <tr>
                  <td>الإجمالي</td>
                  <td className="num">{money(customerRevenue)}</td>
                  <td className="num">{fmtCount(customerInvoices)}</td>
                </tr>
              }
              tableClassName="table--mobile-cards"
            />
          </Card>

          <Card title="الإيراد حسب الفترة">
            <DataTable
              columns={periodColumns}
              rows={byPeriod}
              rowKey={(row) => row.period}
              emptyMessage="لا يوجد إيراد مرحّل في هذه الفترة."
              footer={
                <tr>
                  <td>الإجمالي</td>
                  <td className="num">{money(periodRevenue)}</td>
                </tr>
              }
              tableClassName="table--mobile-cards"
            />
          </Card>

          <Card title="الأوامر المفتوحة حسب الفني">
            <DataTable
              columns={technicianColumns}
              rows={byTechnician}
              rowKey={(row, index) => `${row.technician_id ?? "none"}-${index}`}
              emptyMessage="لا توجد أوامر مفتوحة مسندة لفنيين."
              footer={
                <tr>
                  <td>الإجمالي</td>
                  <td className="num">{fmtCount(openOrders)}</td>
                  <td className="num">{fmtCount(overdueOrders)}</td>
                </tr>
              }
              tableClassName="table--mobile-cards"
            />
          </Card>

          <Card title="أوامر منفذة غير مفوترة">
            <DataTable
              columns={unbilledColumns}
              rows={unbilled}
              rowKey={(row) => row.id}
              emptyMessage="لا توجد أوامر منفذة بانتظار الفوترة."
              footer={
                <tr>
                  <td>الإجمالي</td>
                  <td colSpan={3}>{fmtCount(unbilled.length)} أمر</td>
                  <td className="num">{money(unbilledAmount)}</td>
                </tr>
              }
              tableClassName="table--mobile-cards"
            />
          </Card>

          <Card title="فواتير ثابتة تحت الاشتراك">
            <p className="muted">{data.fixed_under_subscription_label}</p>
            <DataTable
              columns={fixedUnderSubscriptionColumns}
              rows={data.fixed_under_subscription}
              rowKey={(row) => row.id}
              emptyMessage="لا توجد أوامر ثابتة معلّقة تحت اشتراك شهري."
              footer={
                <tr>
                  <td>إجمالي المعلّق تحت الاشتراك</td>
                  <td colSpan={4}>{fmtCount((data.fixed_under_subscription ?? []).length)} أمر</td>
                  <td className="num">{money(data.fixed_under_subscription_total)}</td>
                </tr>
              }
              tableClassName="table--mobile-cards"
            />
          </Card>
        </>
      ) : null}
      {showPrint && (
        <TablePrintPreview
          source={printRef}
          docType="services_report"
          title="تقارير الخدمات"
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
