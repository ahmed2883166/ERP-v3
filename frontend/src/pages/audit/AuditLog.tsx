import { useState } from "react";
import {
  apiGet,
  companyIdOf,
  type AuditLogEntry,
  type User,
} from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { fmtDateTimeDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

const ACTIONS = [
  { value: "create", label: "إنشاء" },
  { value: "update", label: "تعديل" },
  { value: "delete", label: "حذف" },
  { value: "post", label: "ترحيل" },
  { value: "reverse", label: "عكس" },
  { value: "approve", label: "اعتماد" },
  { value: "reject", label: "رفض" },
  { value: "submit", label: "إرسال للاعتماد" },
  { value: "confirm_negative_treasury", label: "تأكيد رصيد خزينة سالب" },
];

const RESOURCE_TYPES = [
  { value: "sales_invoice", label: "فاتورة مبيعات" },
  { value: "sales_return", label: "مرتجع مبيعات" },
  { value: "purchase_invoice", label: "فاتورة مشتريات" },
  { value: "purchase_order", label: "أمر شراء" },
  { value: "purchase_return", label: "مرتجع مشتريات" },
  { value: "supplier_payment", label: "دفعة مورّد" },
  { value: "customer_receipt", label: "إيصال عميل" },
  { value: "journal_entry", label: "قيد محاسبي" },
  { value: "payroll_cycle", label: "دورة مرتبات" },
  { value: "payroll_settlement", label: "تسوية مرتبات" },
  { value: "custody", label: "عهدة" },
  { value: "custody_settlement", label: "تسوية عهدة" },
  { value: "accrual", label: "مصروف مستحق" },
  { value: "accrual_payment", label: "دفعة استحقاق" },
  { value: "prepayment", label: "مصروف مقدم" },
  { value: "amortization", label: "استهلاك مقدم" },
  { value: "asset", label: "أصل ثابت" },
  { value: "treasury_transaction", label: "حركة خزينة" },
  { value: "employee", label: "موظف" },
  { value: "loan", label: "سلفة" },
];

function fmtDateTime(value: string): string {
  // صيغة موحّدة: DD/MM/YYYY HH:MM بأرقام لاتينية.
  return fmtDateTimeDMY(value);
}

// أسماء عربية لمفاتيح تفاصيل السجل — السجل يُقرأ لا يُفكّ.
const DETAIL_LABELS: Record<string, string> = {
  total: "الإجمالي",
  reason: "السبب",
  description: "البيان",
  amount: "المبلغ",
  status: "الحالة",
  from_status: "من حالة",
  to_status: "إلى حالة",
  previous_status: "الحالة السابقة",
  snapshot: "لقطة المستند",
  journal_reversal: "قيد العكس",
  reversed: "تم العكس",
  credit_limit_override: "تجاوز حد الائتمان",
  outstanding_before: "المستحق قبل",
  invoice_total: "إجمالي الفاتورة",
  credit_limit: "حد الائتمان",
  opening_balance: "رصيد افتتاحي",
  payment_term: "شروط الدفع",
  discount_fixed: "خصم ثابت",
  discount_percent: "نسبة الخصم",
  price_list: "قائمة الأسعار",
  tax_number: "الرقم الضريبي",
  email: "البريد",
  phone: "الهاتف",
  address: "العنوان",
  name: "الاسم",
  is_active: "نشط",
};

const STATUS_LABELS: Record<string, string> = {
  DRAFT: "مسودة",
  PENDING_APPROVAL: "بانتظار الاعتماد",
  APPROVED: "معتمدة",
  REJECTED: "مرفوضة",
  POSTED: "مرحّل",
  REVERSED: "معكوس",
  CANCELLED: "ملغاة",
  CONFIRMED: "مؤكدة",
  IN_TRANSIT: "في الطريق",
  DELIVERED: "مسلّمة",
  INVOICED: "مفوترة",
  SETTLED: "مسوّاة",
  PARTIAL: "جزئي",
  RECEIVED: "مستلمة",
};

function detailLabel(key: string): string {
  return DETAIL_LABELS[key] ?? key;
}

function statusLabel(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  return STATUS_LABELS[String(value)] ?? String(value);
}

function renderDetails(entry: AuditLogEntry) {
  const details = entry.details ?? {};
  const changes = details.changes;
  if (Array.isArray(changes) && changes.length > 0) {
    return (
      <ul className="audit-changes">
        {changes.map((c, i) => (
          <li key={i}>
            {c.field}: <del>{c.old || "—"}</del> ← <strong>{c.new || "—"}</strong>
          </li>
        ))}
      </ul>
    );
  }
  const rest = Object.entries(details).filter(
    ([k]) => k !== "changes" && k !== "snapshot",
  );
  // انتقال الحالة يُقرأ سطرًا واحدًا مفهومًا بدل رمزين إنجليزيين.
  const from = details.from_status ?? details.previous_status;
  const to = details.to_status;
  const parts: string[] = [];
  if (from !== undefined || to !== undefined) {
    parts.push(
      `الحالة: ${statusLabel(from)} ← ${statusLabel(to)}`,
    );
  }
  // قيمة كائن (تغيير متداخل) كانت تُعرض «[object Object]» — نعرض JSON مقروءًا.
  const show = (v: unknown) =>
    v !== null && typeof v === "object" ? JSON.stringify(v) : String(v);
  for (const [key, value] of rest) {
    if (key === "from_status" || key === "to_status" || key === "previous_status") continue;
    parts.push(`${detailLabel(key)}: ${show(value)}`);
  }
  if (details.snapshot && typeof details.snapshot === "object") {
    // اللقطة الخام ليست للقراءة: تُختصر إلى «لقطة الحقول» وعددها.
    const count = Object.keys(details.snapshot as Record<string, unknown>).length;
    parts.push(`لقطة المستند (${count} حقلًا)`);
  }
  return parts.length ? parts.join("، ") : "—";
}

export default function AuditLogPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [userId, setUserId] = useState("");
  const [action, setAction] = useState("");
  const [resourceType, setResourceType] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [query, setQuery] = useState("");

  const users = useLoad<User[]>(
    () => apiGet<User[]>(`/core/users/?company=${companyId}`),
    [companyId],
  );
  const logs = useLoad<AuditLogEntry[]>(
    () => apiGet<AuditLogEntry[]>(`/audit/logs/?company=${companyId}${query}`),
    [companyId, query],
  );

  const search = () => {
    const parts: string[] = [];
    if (userId) parts.push(`user=${userId}`);
    if (action) parts.push(`action=${action}`);
    if (resourceType) parts.push(`resource_type=${resourceType}`);
    if (dateFrom) parts.push(`date_from=${dateFrom}`);
    if (dateTo) parts.push(`date_to=${dateTo}`);
    setQuery(parts.length > 0 ? `&${parts.join("&")}` : "");
  };

  const clear = () => {
    setUserId("");
    setAction("");
    setResourceType("");
    setDateFrom("");
    setDateTo("");
    setQuery("");
  };

  return (
    <div>
      <PageHeader
        title="سجل التدقيق"
        subtitle="من فعل ماذا ومتى على كل مستند — سجل قراءة فقط لا يُعدَّل ولا يُحذف"
      />
      <Card title="تصفية">
        <div className="form-grid">
          <label className="field">
            <span>المستخدم</span>
            <select value={userId} onChange={(e) => setUserId(e.target.value)}>
              <option value="">— الكل —</option>
              {(users.data ?? []).map((u) => (
                <option key={u.id} value={String(u.id)}>
                  {u.username}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>الإجراء</span>
            <select value={action} onChange={(e) => setAction(e.target.value)}>
              <option value="">— الكل —</option>
              {ACTIONS.map((a) => (
                <option key={a.value} value={a.value}>
                  {a.label}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>نوع المستند</span>
            <select value={resourceType} onChange={(e) => setResourceType(e.target.value)}>
              <option value="">— الكل —</option>
              {RESOURCE_TYPES.map((r) => (
                <option key={r.value} value={r.value}>
                  {r.label}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>من تاريخ</span>
            <DateInput value={dateFrom} onChange={setDateFrom} />
          </label>
          <label className="field">
            <span>إلى تاريخ</span>
            <DateInput value={dateTo} onChange={setDateTo} />
          </label>
        </div>
        <div className="form-actions">
          <Button variant="primary" type="button" onClick={search}>
            بحث
          </Button>
          <Button variant="outline-secondary" type="button" onClick={clear}>
            مسح التصفية
          </Button>
        </div>
      </Card>

      <Card title="الأحداث">
        {logs.loading ? (
          <Loading />
        ) : logs.error ? (
          <ErrorBox message={logs.error} />
        ) : (logs.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد أحداث مطابقة." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الوقت</th>
                  <th>المستخدم</th>
                  <th>الإجراء</th>
                  <th>المستند</th>
                  <th>البيان</th>
                  <th>التفاصيل</th>
                </tr>
              </thead>
              <tbody>
                {(logs.data ?? []).map((entry) => (
                  <tr key={entry.id}>
                    <td>{fmtDateTime(entry.created_at)}</td>
                    <td>{entry.user_name ?? "—"}</td>
                    <td>{entry.action_label ?? entry.action}</td>
                    <td>
                      {entry.resource_label ?? entry.resource_type}
                      {entry.object_id ? ` #${entry.object_id}` : ""}
                    </td>
                    <td>{entry.label || "—"}</td>
                    <td>{renderDetails(entry)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
