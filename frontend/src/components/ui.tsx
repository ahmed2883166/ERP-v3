import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link, type LinkProps } from "react-router-dom";
import { RowActions } from "./RowActions";
import { apiDelete, apiGet, apiPatch, apiPost, peekApiCache } from "../api";
import { humanizeError } from "../errors";
import { canCreateAt } from "../createPerm";
import { usePermissions } from "../permissions";
import { DOCUMENT_STATUS_AR, labelOf } from "../labels";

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

/** يشرح مسار الإنشاء المخفي عند غياب صلاحية الإنشاء، بدل ترك صفحة فارغة. */
export function CreatePermissionNotice({
  subject,
  permission,
  returnTo,
}: {
  subject: string;
  permission: string;
  returnTo: string;
}) {
  return (
    <div className="create-permission-notice">
      <Card title={`لا يمكن إنشاء ${subject}`}>
        <p className="muted create-permission-notice__message" style={{ marginBottom: "0.75rem" }}>
          صلاحيتك الحالية تسمح بالعرض فقط، ولا تسمح بإنشاء {subject}. اطلب من مدير الشركة صلاحية {permission} إن كنت تحتاجها.
        </p>
        <Link className="btn btn-primary create-permission-notice__back" to={returnTo}>
          العودة إلى القائمة
        </Link>
      </Card>
    </div>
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
  return <div className="error-box">{humanizeError(message)}</div>;
}

/**
 * بوابة زر «+ جديد»: الرابط لا يُعرض لمن لا يملك صلاحية إنشاء الموديول.
 *
 * كانت 73 من 82 وصلة «+ جديد» تُعرض للجميع، فيصل من لا يملك الإنشاء إلى
 * صفحة بلا نموذج (أو نموذج يُرفض عند الحفظ). الصلاحية تُشتق من المسار
 * (createPerm.ts) فيبقى الإصلاح مركزيًا: أي شاشة جديدة ترث البوابة وحدها.
 * أثناء تحميل الصلاحيات لا يُعرض الرابط بدل أن يومض ثم يختفي.
 */
export function CreateLink({ to, ...rest }: LinkProps) {
  const { hasPerm, loading } = usePermissions();
  const path = typeof to === "string" ? to : to.pathname ?? "";
  if (loading || !canCreateAt(path, hasPerm)) return null;
  return <Link to={to} {...rest} />;
}

/**
 * خطأ تحميل قائمة — يُعرض بدل «لا توجد بيانات بعد».
 *
 * عشر قوائم كانت تبتلع خطأ التحميل وتعرض رسالة الفراغ، فيقرأ المستخدم
 * «لا توجد شيكات» وهو لا يرى شيكاته أصلًا. الخطأ هنا برسالة موحّدة عربية
 * (humanizeError) وزر إعادة محاولة يعيد نفس الطلب.
 */
export function LoadError({
  error,
  onRetry,
}: {
  error: string | null | undefined;
  onRetry?: () => void;
}) {
  if (!error) return null;
  return (
    <div className="error-box" role="alert">
      <div>{humanizeError(error)}</div>
      {onRetry && (
        <button type="button" className="btn btn-sm btn-outline-secondary" onClick={onRetry}>
          إعادة المحاولة
        </button>
      )}
    </div>
  );
}

/** عمود في DataTable: العنوان + كيف يُرسم، وهل الخلية رقمية (مبلغ) أو نصية. */
export interface DataTableColumn<T> {
  key: string;
  header?: string;
  /** اسم بديل للعمود (بعض الشاشات تستخدم label بدل header). */
  label?: string;
  /** خلية مبلغ: تُرسم بـ fmtMoney في الصفحة وتأخذ class="num". */
  numeric?: boolean;
  /** خلية رقمية (اسم بديل لـ numeric في بعض الشاشات). */
  num?: boolean;
  /** خلية نص طويل: حد أقصى 24rem مع كسر الكلمات (بلا قص). */
  text?: boolean;
  /** خلية نصية ملتفة (اسم بديل لـ text). */
  wrap?: boolean;
  render?: (row: T) => ReactNode;
}

export interface DataTableProps<T> {
  columns: DataTableColumn<T>[];
  rows: T[];
  rowKey?: (row: T, index: number) => string | number;
  /** صف الإجماليات في tfoot — بنفس عدد الأعمدة (null لخلية فارغة). */
  footer?: ReactNode | ReactNode[];
  emptyMessage?: string;
  /** اسم بديل لرسالة الجدول الفارغ. */
  empty?: string;
}

/** الجدول الموحد للبرنامج (frontend/src/look.css — «معيار الجداول»):
 *  table-wrap + table.table، رأس ثابت، تمرير أفقي، خلايا .num/.text-cell،
 *  ورسالة واحدة للجدول الفارغ. أي جدول جديد يستخدمه ولا يعمل نمطًا خاصًا. */
export function DataTable<T>({
  columns,
  rows,
  rowKey,
  footer,
  emptyMessage,
  empty,
}: DataTableProps<T>) {
  const emptyText = emptyMessage ?? empty ?? "لا توجد بيانات بعد.";
  if (!rows || rows.length === 0) return <p className="table-empty">{emptyText}</p>;
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.key} className={column.numeric || column.num ? "num" : column.text || column.wrap ? "text-cell" : undefined}>
                {column.header ?? column.label ?? column.key}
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
                  className={
                    column.numeric || column.num
                      ? "num"
                      : column.text || column.wrap
                        ? "text-cell"
                        : undefined
                  }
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

export function StatusBadge({
  tone,
  dot = false,
  children,
}: {
  tone: BadgeTone;
  /** نقطة ملوّنة قبل النص بنفس لون الشارة (نمط قوائم Muse). */
  dot?: boolean;
  children: ReactNode;
}) {
  return (
    <span className={dot ? "badge badge-dot" : "badge"} style={BADGE_TONE_STYLE[tone]}>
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
  // حالة غير معروفة: تُعرض من خريطة التسميات العربية الموحّدة قبل القيمة الخام.
  if (!m) return <>{labelOf(DOCUMENT_STATUS_AR, status)}</>;
  return <StatusBadge tone={m.tone}>{m.label}</StatusBadge>;
}

export const PAYMENT_STATUS_BADGE: Record<string, { label: string; tone: BadgeTone }> = {
  paid: { label: "مسدد", tone: "green" },
  paid_with_return: { label: "مسدد — عليه مرتجع", tone: "amber" },
  partial: { label: "مسدد جزئيًا", tone: "amber" },
  unpaid: { label: "غير مسدد", tone: "red" },
  returned: { label: "مرتجعة", tone: "grey" },
  reversed: { label: "معكوسة", tone: "grey" },
};

export function PaymentStatusBadge({ status }: { status?: string | null }) {
  // بلا حالة سداد: لا نطبع شيئًا — «—» بجانب شارة الحالة كانت تُقرأ كنص مقطوع.
  if (!status) return null;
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
  UNDER_COLLECTION: { label: "مودع للتحصيل", tone: "blue" },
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

type LoadErrorListener = (message: string) => void;
const loadErrorListeners = new Set<LoadErrorListener>();

/** إشعار مركزي بفشل تحميل أي قائمة: 210 من 375 تحميلًا لا تعرض خطأها
 *  إطلاقًا فتظهر قائمة منسدلة فارغة بلا تفسير. الشل يشترك هنا ويعرض
 *  شريطًا واحدًا بدل تعديل كل شاشة على حدة. */
/** إبلاغ الشريط المركزي بفشل تحميل خارج `useLoad` (مثل الصلاحيات). */
export function notifyLoadError(message: string): void {
  for (const listener of loadErrorListeners) listener(message);
}

export function onLoadError(listener: LoadErrorListener): () => void {
  loadErrorListeners.add(listener);
  return () => {
    loadErrorListeners.delete(listener);
  };
}

/**
 * cachePath: مسار apiGet الذي يقرأه هذا التحميل (اختياري).
 *
 * إن كان في الكاش قيمة صالحة له تبدأ الشاشة بها بلا وميض تحميل — الكاش
 * المركزي (apiGet) يحتفظ بالقراءات 20 ثانية، لكن الشاشة كانت تبدأ دائمًا
 * بـdata=null/loading=true فتُظهر هيكل التحميل ثم نفس البيانات فورًا
 * (بند ٩٧). سياسة الكاش نفسها لم تتغيّر: لا عمر جديد ولا تفريغ جديد.
 */
/**
 * رسالة واحدة لكل حالات «لا صلاحية» و«فشل تحميل» (بند ١٠٢).
 *
 * كانت أربعة أشكال لنفس المعنى: تنبيه أحمر بعد التوجيه، تحذير أصفر في
 * حارس المسارات، نص عادي في النسخ الاحتياطي، ونص خافت في الاستيراد —
 * فيظن المستخدم أن كل واحدة مشكلة مختلفة. اللون يحمل الدلالة وحدها:
 * warning = ممنوع أو ناقص الصلاحية، danger = فشل حقيقي.
 */
export function Notice({
  tone = "warning",
  children,
  action,
}: {
  tone?: "warning" | "danger";
  children: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div
      className={tone === "danger" ? "error-box" : "alert alert-warning"}
      role="alert"
      style={{ marginBottom: "0.9rem" }}
    >
      <div>{children}</div>
      {action}
    </div>
  );
}

export function useLoad<T>(loader: () => Promise<T>, deps: unknown[] = [], cachePath?: string | null) {
  const cached = () => (cachePath ? peekApiCache<T>(cachePath) : undefined);
  const [data, setData] = useState<T | null>(() => {
    const hit = cached();
    return hit === undefined ? null : hit;
  });
  const [loading, setLoading] = useState(() => cached() === undefined);
  const [error, setError] = useState<string | null>(null);
  // إعادة المحاولة بنفس الطلب: زر «إعادة المحاولة» في LoadError.
  const [nonce, setNonce] = useState(0);
  const retry = useCallback(() => setNonce((n) => n + 1), []);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  // أول تحميل: الحالة الابتدائية كافية (كاش أو تحميل). من التحميل الثاني
  // (تغيّر deps) نُظهر التحميل لأن المعروض يخص طلبًا سابقًا.
  const firstRun = useRef(true);
  useEffect(() => {
    let alive = true;
    if (!firstRun.current) setLoading(true);
    firstRun.current = false;
    loader()
      .then((d) => {
        if (alive) {
          setData(d);
          setError(null);
        }
      })
      .catch((e: unknown) => {
        if (!alive) return;
        const message =
          e instanceof Error ? e.message : "حدث خطأ غير متوقع";
        setError(message);
        notifyLoadError(message);
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, nonce]);
  return { data, loading, error, setData, retry };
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
  editPerm,
  deletePerm,
  requireAllBranches = false,
}: {
  title: string;
  endpoint: string; // e.g. "/services/contracts/"
  fields: FieldDef[];
  companyId: number;
  /** كل عملية لها صلاحية مستقلة، كما في خريطة صلاحيات الخادم. */
  createPerm: string;
  editPerm: string;
  deletePerm: string;
  requireAllBranches?: boolean;
}) {
  const { hasPerm } = usePermissions();
  const inScope = !requireAllBranches || hasPerm("core:branch_all");
  const canCreate = inScope && hasPerm(createPerm);
  const canEdit = inScope && hasPerm(editPerm);
  const canDelete = inScope && hasPerm(deletePerm);
  const [editing, setEditing] = useState<Row | null>(null);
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
    if (editing ? !canEdit : !canCreate) return;
    setFormError(null);
    setSaving(true);
    try {
      const body: Record<string, unknown> = { company: companyId };
      for (const f of fields) {
        const raw = form[f.key];
        if (raw == null || raw === "") {
          // عند التعديل: الحقل الاختياري الذي مسحه المستخدم يُرسل null
          // صريحًا. حذفه من الحمولة كان يُبقي القيمة القديمة في الخادم،
          // فيستحيل مسح وجهة/وزن/تاريخ بعد كتابته.
          if (editing && !f.required && f.type !== "select") {
            body[f.key] = null;
          }
          continue;
        }
        if (f.type === "number") body[f.key] = Number(raw);
        else if (f.type === "select" && f.optionsEndpoint) body[f.key] = Number(raw);
        else if (raw === "true" || raw === "false") body[f.key] = raw === "true";
        else body[f.key] = raw;
      }
      if (editing) await apiPatch<Row>(`${endpoint}${editing.id}/`, body);
      else await apiPost<Row>(endpoint, body);
      setForm({});
      setEditing(null);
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
      {(editing ? canEdit : canCreate) && (
        <Card title={editing ? "تعديل السجل" : "إضافة جديد"}>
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
              {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "حفظ"}
            </button>
            {editing && (
              <button
                type="button"
                className="btn btn-outline-secondary"
                onClick={() => {
                  setEditing(null);
                  setForm({});
                }}
              >
                إلغاء التعديل
              </button>
            )}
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
                  {fields.map((f) => (
                    <th key={f.key}>{f.label}</th>
                  ))}
                  {(canEdit || canDelete) && <th>إجراءات</th>}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id}>
                    {fields.map((f) => (
                      <td key={f.key}>{displayValue(r, f, optionsMap)}</td>
                    ))}
                    {(canEdit || canDelete) && (
                      <td>
                        {/* الإجراءات الثانوية (تعديل/حذف) في قائمة «…» بدل أزرار
                            ظاهرة تدفع الجدول للخارج عند العرض الضيق. */}
                        {/* قاعدة الجدول: الإجراء الأساسي ظاهر، والثانوي
                            (حذف) في قائمة «…» — كان الاتنين جوّه «…» فاختفى
                            «تعديل» وهو الإجراء الأساسي في شاشة CRUD. */}
                        <RowActions
                          primary={
                            canEdit ? (
                              <button
                                type="button"
                                className="btn btn-sm btn-outline-secondary"
                                onClick={() => {
                                  const next: Record<string, string> = {};
                                  for (const f of fields) {
                                    const value = r[f.key];
                                    next[f.key] = value == null ? "" : String(value);
                                  }
                                  setForm(next);
                                  setEditing(r);
                                }}
                              >
                                تعديل
                              </button>
                            ) : null
                          }
                        >
                          {canDelete && (
                            <button
                              type="button"
                              className="btn btn-sm btn-outline-danger"
                              onClick={async () => {
                                if (!window.confirm("حذف هذا السجل؟ لا يمكن التراجع.")) return;
                                try {
                                  await apiDelete(`${endpoint}${r.id}/`);
                                  await load();
                                } catch (e) {
                                  setError(e instanceof Error ? e.message : "تعذّر الحذف");
                                }
                              }}
                            >
                              حذف
                            </button>
                          )}
                        </RowActions>
                      </td>
                    )}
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
