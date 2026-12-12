import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { apiGet, apiPost, fmtDate, fmtMoney } from "../api";
import { usePermissions } from "../permissions";

export function PageHeader({ title, subtitle }: { title: string; subtitle?: string }) {
  return (
    <div className="page-header">
      <h1>{title}</h1>
      {subtitle && <p className="muted">{subtitle}</p>}
    </div>
  );
}

export function Card({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <section className="card">
      {title && <h2 className="card-title">{title}</h2>}
      {children}
    </section>
  );
}

/**
 * جدول موحّد على معيار البرنامج (انظر قسم «المعيار الموحد للجداول» في look.css).
 *
 * الاستخدام:
 *   <DataTable
 *     columns={[
 *       { key: "number", header: "الرقم" },
 *       { key: "total", header: "الإجمالي", numeric: true, render: (r) => fmtMoney(r.total) },
 *     ]}
 *     rows={rows}
 *     rowKey={(r) => r.id}
 *     footer={<tr><td>الإجمالي</td><td className="num">{fmtMoney(total)}</td></tr>}
 *   />
 *
 * - الأرقام: العمود numeric يضع className="num" على الخلية (محاذاة واحدة وأرقام جدولية).
 * - الفارغ: يُعرض «—» بدل خلية خالية.
 * - بلا صفوف: رسالة «لا توجد بيانات بعد.» بدل جدول فارغ.
 */
export function ErrorBox({ message }: { message: string | null }) {
  if (!message) return null;
  return <div className="error-box">{message}</div>;
}

/** عمود في DataTable: العنوان + كيف يُرسم، وهل الخلية رقمية (مبلغ) أو نصية. */
export interface DataTableColumn<T> {
  key: string;
  header: string;
  /** خلية مبلغ: تُرسم بـ fmtMoney في الصفحة وتأخذ class="num". */
  numeric?: boolean;
  /** خلية نص طويل: حد أقصى 24rem مع كسر الكلمات (بلا قص). */
  text?: boolean;
  render?: (row: T) => ReactNode;
}

export interface DataTableProps<T> {
  columns: DataTableColumn<T>[];
  rows: T[];
  rowKey?: (row: T, index: number) => string | number;
  /** صف الإجماليات في tfoot — بنفس عدد الأعمدة (null لخلية فارغة). */
  footer?: ReactNode | ReactNode[];
  emptyMessage?: string;
}

/** الجدول الموحد للبرنامج (frontend/src/look.css — «معيار الجداول»):
 *  table-wrap + table.table، رأس ثابت، تمرير أفقي، خلايا .num/.text-cell،
 *  ورسالة واحدة للجدول الفارغ. أي جدول جديد يستخدمه ولا يعمل نمطًا خاصًا. */
export function DataTable<T>({
  columns,
  rows,
  rowKey,
  footer,
  emptyMessage = "لا توجد بيانات بعد.",
}: DataTableProps<T>) {
  if (!rows || rows.length === 0) return <p className="table-empty">{emptyMessage}</p>;
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.key} className={column.numeric ? "num" : undefined}>
                {column.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={rowKey ? rowKey(row, index) : index}>
              {columns.map((column) => (
                <td
                  key={column.key}
                  className={column.numeric ? "num" : column.text ? "text-cell" : undefined}
                >
                  {column.render
                    ? column.render(row)
                    : (((row as Record<string, unknown>)[column.key] as ReactNode) ?? "—")}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
        {footer ? (
          <tfoot>
            {Array.isArray(footer) ? (
              <tr>
                {footer.map((cell, index) => (
                  <td key={index}>{cell}</td>
                ))}
              </tr>
            ) : (
              footer
            )}
          </tfoot>
        ) : null}
      </table>
    </div>
  );
}

export function Loading({ label = "جارٍ التحميل…" }: { label?: string }) {
  return <div className="loading">{label}</div>;
}

/* ------------------------------------------------------------------ */
/* DataTable — الجدول الوحيد المعتمد في البرنامج.                     */
/* يطبّق معيار الجداول الموحّد (look.css): div.table-wrap + table.table، */
/* رأس ثابت، عرض أدنى 7rem للعمود، تمرير أفقي بدل ضغط الأعمدة، أرقام   */
/* عبر fmtMoney في خلية num، فارغ ← «—»، ورسالة «لا توجد بيانات بعد.»  */
/* بدل جدول بلا صفوف. أي جدول جديد يستخدمه ولا يعمل نمطًا خاصًا.       */
/* ------------------------------------------------------------------ */
export type DataCellKind = "text" | "num" | "date" | "plain";

export interface DataColumn<T> {
  key: string;
  label: string;
  /** text: نص يلتف بحد 24rem — num: مبلغ عبر fmtMoney — date: YYYY-MM-DD */
  kind?: DataCellKind;
  /** قيمة مخصّصة بدل قراءة الحقل من الصف. */
  value?: (row: T) => number | string | null | undefined;
  /** عرض كامل للخلية (شريط حالة، أزرار…) — يُستخدم بدل القيمة. */
  render?: (row: T) => ReactNode;
}

function _cellClass(kind: DataCellKind | undefined): string | undefined {
  if (kind === "num") return "num";
  if (kind === "date") return "date";
  if (kind === "text") return "cell-text";
  return undefined;
}

function _empty(value: unknown): boolean {
  return value === null || value === undefined || value === "";
}

function DataCell<T>({ column, row }: { column: DataColumn<T>; row: T }) {
  if (column.render) return <>{column.render(row)}</>;
  const raw = column.value ? column.value(row) : (row as Record<string, unknown>)[column.key];
  if (_empty(raw)) return <>—</>;
  if (column.kind === "num") return <>{fmtMoney(raw as number | string)}</>;
  if (column.kind === "date") return <>{fmtDate(raw as string)}</>;
  return <>{String(raw)}</>;
}

export function DataTable<T>({
  columns,
  rows,
  rowKey,
  footer,
  emptyMessage = "لا توجد بيانات بعد.",
  loading = false,
  error = null,
  variant = "default",
  stickyFirst = false,
  pinEnd,
}: {
  columns: DataColumn<T>[];
  rows: T[] | null | undefined;
  rowKey?: (row: T, index: number) => string | number;
  /** سطر الإجماليات — خلية لكل عمود، تُعرض في tfoot بخلفية مميزة. */
  footer?: ReactNode[];
  emptyMessage?: string;
  loading?: boolean;
  error?: string | null;
  /** compact: جدول بند/قيمة لا يتمدد. default: جدول بيانات كامل العرض. */
  variant?: "default" | "compact";
  /** تثبيت العمود الأول أثناء التمرير الأفقي (اسم العميل/المورّد). */
  stickyFirst?: boolean;
  /** مفتاح عمود يُثبَّت على الحافة (عمود الإجمالي في الجداول العريضة). */
  pinEnd?: string;
}) {
  const tableClass = ["table", variant === "compact" ? "table--compact" : "", stickyFirst ? "table--sticky-first" : ""]
    .filter(Boolean)
    .join(" ");
  const cellClass = (column: DataColumn<T>) =>
    [_cellClass(column.kind), column.key === pinEnd ? "col-pin-end" : ""].filter(Boolean).join(" ") || undefined;
  if (error) return <ErrorBox message={error} />;
  if (loading) return <Loading />;
  const data = rows ?? [];
  return (
    <div className="table-wrap">
      <table className={tableClass}>
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.key} className={cellClass(column)}>
                {column.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {data.length === 0 ? (
            <tr>
              <td className="table-empty" colSpan={columns.length}>
                {emptyMessage}
              </td>
            </tr>
          ) : (
            data.map((row, index) => (
              <tr key={rowKey ? rowKey(row, index) : index}>
                {columns.map((column) => (
                  <td key={column.key} className={cellClass(column)}>
                    <DataCell column={column} row={row} />
                  </td>
                ))}
              </tr>
            ))
          )}
        </tbody>
        {footer && footer.length > 0 && (
          <tfoot>
            <tr>
              {footer.map((cell, index) => (
                <td key={index} className={columns[index] ? cellClass(columns[index]) : undefined}>
                  {cell}
                </td>
              ))}
            </tr>
          </tfoot>
        )}
      </table>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* شارات الحالة الملوّنة — مكون مشترك لكل قوائم المستندات والمخزون.  */
/* الألوان هي نفسها المستخدمة في صفحة فواتير المبيعات (Invoices.tsx): */
/* رمادي للمسودة/المعكوسة، كهرماني للانتظار/الجزئي/المنخفض، أخضر      */
/* للمعتمد/المرحّل/المسدد/المتوفر، أحمر للمرفوض/غير المسدد/النافد،   */
/* وأزرق (indigo) للمرحّل.                                            */
/* ------------------------------------------------------------------ */
export type BadgeTone = "grey" | "blue" | "green" | "amber" | "red";

const BADGE_TONE_STYLE: Record<BadgeTone, { background: string; color: string }> = {
  grey: { background: "var(--surface-muted)", color: "var(--muted)" },
  blue: { background: "var(--accent-soft)", color: "var(--accent-strong)" },
  green: { background: "var(--success-soft)", color: "var(--success)" },
  amber: { background: "var(--warning-soft)", color: "var(--warning)" },
  red: { background: "var(--danger-soft)", color: "var(--danger)" },
};

export function StatusBadge({ tone, children }: { tone: BadgeTone; children: ReactNode }) {
  return (
    <span className="badge" style={BADGE_TONE_STYLE[tone]}>
      {children}
    </span>
  );
}

export const DOCUMENT_STATUS_BADGE: Record<string, { label: string; tone: BadgeTone }> = {
  DRAFT: { label: "مسودة", tone: "grey" },
  PENDING_APPROVAL: { label: "بانتظار الاعتماد", tone: "amber" },
  APPROVED: { label: "معتمدة", tone: "green" },
  REJECTED: { label: "مرفوضة", tone: "red" },
  POSTED: { label: "مرحّلة", tone: "blue" },
  REVERSED: { label: "معكوسة", tone: "grey" },
  CANCELLED: { label: "ملغاة", tone: "red" },
  OPEN: { label: "مفتوحة", tone: "blue" },
  CLOSED: { label: "مغلقة", tone: "grey" },
  CONFIRMED: { label: "مؤكدة", tone: "green" },
  INVOICED: { label: "مفوترة", tone: "blue" },
  EXPIRED: { label: "منتهية", tone: "grey" },
  CONVERTED: { label: "محوّلة", tone: "blue" },
  PARTIAL: { label: "جزئي", tone: "amber" },
};

export function DocumentStatusBadge({ status }: { status?: string | null }) {
  if (!status) return <>—</>;
  const m = DOCUMENT_STATUS_BADGE[status];
  if (!m) return <>{status}</>;
  return <StatusBadge tone={m.tone}>{m.label}</StatusBadge>;
}

export const PAYMENT_STATUS_BADGE: Record<string, { label: string; tone: BadgeTone }> = {
  paid: { label: "مسدد", tone: "green" },
  partial: { label: "مسدد جزئيًا", tone: "amber" },
  unpaid: { label: "غير مسدد", tone: "red" },
  returned: { label: "مرتجعة", tone: "grey" },
  reversed: { label: "معكوسة", tone: "grey" },
};

export function PaymentStatusBadge({ status }: { status?: string | null }) {
  if (!status) return <>—</>;
  const m = PAYMENT_STATUS_BADGE[status];
  if (!m) return <>{status}</>;
  return <StatusBadge tone={m.tone}>{m.label}</StatusBadge>;
}

/** شارة حالة المخزون: نفد (0) أحمر، منخفض (≤ حد إعادة الطلب و> 0) كهرماني، متوفر أخضر. */
export function StockStatusBadge({
  quantity,
  reorderLevel,
}: {
  quantity: number;
  reorderLevel?: number | null;
}) {
  if (quantity <= 0) return <StatusBadge tone="red">نفد</StatusBadge>;
  if (reorderLevel != null && reorderLevel > 0 && quantity <= reorderLevel)
    return <StatusBadge tone="amber">منخفض</StatusBadge>;
  return <StatusBadge tone="green">متوفر</StatusBadge>;
}

/** شارة حالة الشيك: بانتظار رمادي، مستحق كهرماني، مصفّى أخضر، مرتد/ملغى أحمر. */
export const CHEQUE_STATUS_BADGE: Record<string, { label: string; tone: BadgeTone }> = {
  PENDING: { label: "بانتظار الاستحقاق", tone: "grey" },
  DUE: { label: "مستحق", tone: "amber" },
  CLEARED: { label: "مصفّى", tone: "green" },
  BOUNCED: { label: "مرتد", tone: "red" },
  CANCELLED: { label: "ملغى", tone: "red" },
};

export function ChequeStatusBadge({ status }: { status?: string | null }) {
  if (!status) return <>—</>;
  const m = CHEQUE_STATUS_BADGE[status];
  if (!m) return <>{status}</>;
  return <StatusBadge tone={m.tone}>{m.label}</StatusBadge>;
}

export function useLoad<T>(loader: () => Promise<T>, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => {
    let alive = true;
    setLoading(true);
    loader()
      .then((d) => {
        if (alive) {
          setData(d);
          setError(null);
        }
      })
      .catch((e: unknown) => {
        if (alive) setError(e instanceof Error ? e.message : "حدث خطأ غير متوقع");
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return { data, loading, error, setData };
}

// ---------- Generic list + create form (used by stub modules) ----------

export type FieldType = "text" | "number" | "date" | "select" | "textarea";

export interface FieldDef {
  key: string;
  label: string;
  type: FieldType;
  required?: boolean;
  /** Static options for select fields. */
  options?: { value: string | number; label: string }[];
  /** API path (relative, e.g. "/partners/customers/?company=1") to load select options from. */
  optionsEndpoint?: string;
  /** Key on the option objects to show as label (default: name). */
  optionLabelKey?: string;
}

interface Row {
  id: number;
  [key: string]: unknown;
}

function displayValue(
  row: Row,
  f: FieldDef,
  optionsMap: Record<string, { value: string | number; label: string }[]>,
): string {
  const v = row[f.key];
  if (v == null || v === "") return "—";
  if (f.type === "select") {
    const opts = optionsMap[f.key] ?? f.options ?? [];
    const hit = opts.find((o) => String(o.value) === String(v));
    if (hit) return hit.label;
  }
  if (typeof v === "object") {
    const o = v as { name?: string; title?: string; label?: string };
    return o.name ?? o.title ?? o.label ?? JSON.stringify(v);
  }
  return String(v);
}

export function CrudPage({
  title,
  endpoint,
  fields,
  companyId,
  createPerm,
}: {
  title: string;
  endpoint: string; // e.g. "/services/contracts/"
  fields: FieldDef[];
  companyId: number;
  /** Hide the create form unless the user has this "module:action" permission. */
  createPerm?: string;
}) {
  const { hasPerm } = usePermissions();
  const canCreate = !createPerm || hasPerm(createPerm);
  const [rows, setRows] = useState<Row[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [form, setForm] = useState<Record<string, string>>({});
  const [optionsMap, setOptionsMap] = useState<
    Record<string, { value: string | number; label: string }[]>
  >({});

  const listUrl = `${endpoint}?company=${companyId}`;

  const load = async () => {
    setLoading(true);
    try {
      const data = await apiGet<Row[]>(listUrl);
      setRows(Array.isArray(data) ? data : []);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر تحميل البيانات");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    // Load select options from API endpoints.
    const loadOptions = async () => {
      const map: Record<string, { value: string | number; label: string }[]> = {};
      for (const f of fields) {
        if (f.type === "select" && f.optionsEndpoint) {
          try {
            const rawUrl = f.optionsEndpoint;
            const url = rawUrl.includes("company=")
              ? rawUrl.replace(/company=\d+/, `company=${companyId}`)
              : `${rawUrl}${rawUrl.includes("?") ? "&" : "?"}company=${companyId}`;
            const items = await apiGet<Row[]>(url);
            map[f.key] = (Array.isArray(items) ? items : []).map((it) => ({
              value: it.id,
              label: String(
                it[f.optionLabelKey ?? "name"] ?? it.title ?? it.id,
              ),
            }));
          } catch {
            map[f.key] = [];
          }
        }
      }
      setOptionsMap(map);
    };
    void loadOptions();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [listUrl]);

  const setField = (key: string, value: string) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    setSaving(true);
    try {
      const body: Record<string, unknown> = { company: companyId };
      for (const f of fields) {
        const raw = form[f.key];
        if (raw == null || raw === "") continue;
        if (f.type === "number") body[f.key] = Number(raw);
        else if (f.type === "select" && f.optionsEndpoint) body[f.key] = Number(raw);
        else if (raw === "true" || raw === "false") body[f.key] = raw === "true";
        else body[f.key] = raw;
      }
      await apiPost<Row>(endpoint, body);
      setForm({});
      await load();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر الحفظ");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader title={title} />
      <ErrorBox message={error} />
      {canCreate && (
        <Card title="إضافة جديد">
          <form className="form-grid" onSubmit={submit}>
          {fields.map((f) => (
            <label key={f.key} className="field">
              <span>{f.label}</span>
              {f.type === "select" ? (
                <select
                  value={form[f.key] ?? ""}
                  onChange={(e) => setField(f.key, e.target.value)}
                  required={f.required}
                >
                  <option value="">— اختر —</option>
                  {(optionsMap[f.key] ?? f.options ?? []).map((o) => (
                    <option key={String(o.value)} value={String(o.value)}>
                      {o.label}
                    </option>
                  ))}
                </select>
              ) : f.type === "textarea" ? (
                <textarea
                  value={form[f.key] ?? ""}
                  onChange={(e) => setField(f.key, e.target.value)}
                  required={f.required}
                  rows={3}
                />
              ) : (
                <input
                  type={f.type}
                  value={form[f.key] ?? ""}
                  onChange={(e) => setField(f.key, e.target.value)}
                  required={f.required}
                  step={f.type === "number" ? "0.01" : undefined}
                />
              )}
            </label>
          ))}
          <div className="form-actions">
            <button className="btn btn-primary" type="submit" disabled={saving}>
              {saving ? "جارٍ الحفظ…" : "حفظ"}
            </button>
          </div>
        </form>
        <ErrorBox message={formError} />
        </Card>
      )}

      <Card title="القائمة">
        {loading ? (
          <Loading />
        ) : rows.length === 0 ? (
          <p className="muted">لا توجد بيانات بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>#</th>
                  {fields.map((f) => (
                    <th key={f.key}>{f.label}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id}>
                    <td>{r.id}</td>
                    {fields.map((f) => (
                      <td key={f.key}>{displayValue(r, f, optionsMap)}</td>
                    ))}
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
