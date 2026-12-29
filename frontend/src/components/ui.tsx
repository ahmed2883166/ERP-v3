import { Fragment, useCallback, useEffect, useRef, useState, type CSSProperties, type FormEvent, type HTMLAttributes, type ReactNode } from "react";
import { Link, type LinkProps } from "react-router-dom";
import { RowActions } from "./RowActions";
import { TableSearch, filterRows, nodeText } from "./TableSearch";
import { apiDelete, apiGet, apiPatch, apiPost, peekApiCache } from "../api";
import { humanizeError } from "../errors";
import { canCreateAt } from "../createPerm";
import { usePermissions } from "../permissions";
import { DOCUMENT_STATUS_AR, labelOf } from "../labels";

export function PageHeader({ title, subtitle }: { title: ReactNode; subtitle?: string }) {
  return (
    <div className="page-header">
      <h1>{title}</h1>
      {subtitle && <p className="muted">{subtitle}</p>}
    </div>
  );
}

export function Card({ title, children }: { title?: ReactNode; children: ReactNode }) {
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
  /** كود الصلاحية يفضل في `data-permission` للاختبارات والتوثيق فقط —
   *  ما يتعرضش على الشاشة: المستخدم مالوش دعوة بأسماء الأكواد التقنية. */
  permission?: string;
  returnTo: string;
}) {
  return (
    <div className="create-permission-notice" data-permission={permission}>
      <Card title={`لا يمكن إنشاء ${subject}`}>
        <p className="muted create-permission-notice__message" style={{ marginBottom: "0.75rem" }}>
          صلاحيتك الحالية تسمح بالعرض فقط، ولا تسمح بإنشاء {subject}. اطلب من مدير الشركة الصلاحية إن كنت تحتاجها.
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

// ============================================================
// DataTable — النسخة الموحّدة (ديسمبر 2026)
// تُلصق في frontend/src/components/ui.tsx بدل المكوّن الحالي؛ بقية ui.tsx كما هي.
// ============================================================

export type DataTableAlign = "start" | "center" | "end";
export type DataTableEmphasis = "total" | "name";

/** عمود في DataTable. العرض الافتراضي حسب النوع، وعمود الاسم/النص مرن. */
export interface DataTableColumn<T> {
  key: string;
  header?: string;
  /** اسم بديل للعمود (بعض الشاشات تستخدم label بدل header). */
  label?: string;
  /** خلية مبلغ/رقم: class="num"، محاذاة يمين، أرقام جدولية، بلا التفاف. */
  numeric?: boolean;
  /** اسم بديل لـ numeric في بعض الشاشات. */
  num?: boolean;
  /** خلية تاريخ DD/MM/YYYY: اتجاه LTR ومحاذاة يمين. */
  date?: boolean;
  /** خلية نص طويل يلتف (الصف يكبر له وحده). */
  text?: boolean;
  /** اسم بديل لـ text. */
  wrap?: boolean;
  /** محاذاة صريحة؛ الافتراضي: start للنص وright للأرقام. */
  align?: DataTableAlign;
  /**
   * "total": أعلى صوت في الصف (أكبر، أثقل، على accent-soft) — ويشمل .num.
   * "name": اسم هادئ أصغر، مع سطر ثانوي باهت تحته من secondary.
   */
  emphasis?: DataTableEmphasis;
  /** السطر الثاني تحت الاسم (كود/SKU) عند emphasis="name". */
  secondary?: (row: T) => ReactNode;
  /** تلميح عرض العمود، مثال "11rem". بلا قيمة: الافتراضي حسب النوع. */
  width?: string;
  /** كلاسات إضافية على col/th/td، مثال "col-status" أو "col-code". */
  className?: string;
  /** سالب صراحةً؛ بلا قيمة يُكتشف من نص يبدأ بـ "-" أو "(". */
  isNegative?: (row: T) => boolean;
  render?: (row: T) => ReactNode;
}

export interface DataTableProps<T> {
  columns: DataTableColumn<T>[];
  rows: T[];
  rowKey?: (row: T, index: number) => string | number;
  rowClassName?: (row: T, index: number) => string | undefined;
  /** خصائص صف إضافية تُدمج على <tr> — مثل نقر الصف لفتح المستند
   *  (rowLinkProps) الذي كانت الشاشات تكتبه على <tr> بإيدها. */
  rowProps?: (row: T, index: number) => HTMLAttributes<HTMLTableRowElement>;
  /** صف تفاصيل تحت الصف (colSpan كامل) — يعيد null فلا يُعرض شيء.
   *  هذا هو المكان الشرعي للأعمدة الزايدة: تنزل سطر تفاصيل تحت السجل
   *  بدل تمرير أفقي (معيار الجداول، قسم ١.١). */
  renderDetailRow?: (row: T, index: number) => ReactNode;
  /** كلاس إضافي على <table> نفسه، مثال "table--mobile-cards" أو
   *  "table--statement". يبقى مع "table" و"table--dense" و"sticky-actions". */
  tableClassName?: string;
  /** صف الإجماليات: مصفوفة بنفس عدد الأعمدة (null لخلية فارغة)،
   *  وتأخذ كل خلية كلاسات عمودها تلقائيًا (num/total). */
  footer?: ReactNode | ReactNode[];
  emptyMessage?: string;
  /** اسم بديل لرسالة الجدول الفارغ. */
  empty?: string;
  /** صفوف أكثف (34px بدل 38px). */
  dense?: boolean;
  /** تثبيت آخر عمود؛ الافتراضي: نعم إذا كان آخر عمود key="actions". */
  stickyActions?: boolean;
  caption?: string;
  wrapClassName?: string;
  /** بحث محلي فوق الجدول يفلتر الصفوف المحمّلة (الافتراضي: مفعّل). */
  searchable?: boolean;
  searchPlaceholder?: string;
  /** نص الصف الذي يُبحث فيه؛ بلا قيمة يُقرأ من الخلايا المعروضة نفسها. */
  searchText?: (row: T) => string;
  /** اسم الجدول لقارئ الشاشة في خانة البحث. */
  searchLabel?: string;
  /** عروض الأعمدة كلها من CSS (نِسَب على `<col class="col-…">`).
   *
   * للجداول ذات `table-layout: fixed`: بلا هذا الخيار يكتب DataTable
   * `style="width:…"` على `<col>` من التلميحات، وهو يكسب على النسب في CSS. */
  widthsFromCss?: boolean;
}

/** أقل من ١١٠٠px: الجداول تتخلى عن عروض الأعمدة المضمّنة (`<col style>`).
 *
 * تلميحات العرض في `WIDTH_HINTS` مقاسة لسطح المكتب؛ تحت ١١٠٠ كان مجموعها
 * يطلب أكثر من الحاوية (قائمة فواتير البيع ٨ أعمدة: ٦٧٧px على حاوية ٦٦٦px)
 * فيفيض الجدول ١٠px خارج الكارت. بلا `style` على `<col>` يتوزّع العرض على
 * الأعمدة بحسب محتواها (`table-layout: auto`) ويدخل بلا قص ولا تمرير أفقي.
 * فوق ١١٠٠ الشكل كما هو بالحرف.
 */
const NARROW_TABLE_QUERY = "(max-width: 1100px)";

function useNarrowTable(): boolean {
  const [narrow, setNarrow] = useState(
    () => typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia(NARROW_TABLE_QUERY).matches
      : false,
  );
  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const query = window.matchMedia(NARROW_TABLE_QUERY);
    const onChange = () => setNarrow(query.matches);
    onChange();
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }, []);
  return narrow;
}

function isNumeric<T>(column: DataTableColumn<T>): boolean {
  return Boolean(column.numeric || column.num || column.emphasis === "total");
}

/** كلمات تدل على نوع العمود حين لا تحدد الشاشة عرضًا ولا كلاس.
 *  الهدف: أي جدول قديم بلا تلميحات ياخد عروضًا معقولة، ما ينقسمش بالتساوي. */
const WIDTH_HINTS: Array<[RegExp, string]> = [
  [/^(check|select|selected)$/i, "2.75rem"],
  [/(^|_)(code|sku|ref|number|no|serial|id)($|_)/i, "6.5rem"],
  [/(^|_)(date|day|due|created|updated)($|_)/i, "7rem"],
  [/(^|_)(qty|quantity|count|days|qty_on_hand)($|_)/i, "5rem"],
  [/(^|_)(total|grand_total|line_total|net|amount_due)($|_)/i, "9.5rem"],
  [/(^|_)(price|amount|cost|money|balance|debit|credit|paid|remaining|discount|tax)($|_)/i, "8rem"],
  [/(^|_)(status|state|type|kind|branch|warehouse)($|_)/i, "9.5rem"],
  [/(^|_)(actions|action)($|_)/i, "8rem"],
];

function hintWidth<T>(column: DataTableColumn<T>): string | undefined {
  const key = column.key.toLowerCase();
  for (const [pattern, width] of WIDTH_HINTS) {
    if (pattern.test(key)) return width;
  }
  return undefined;
}

function defaultWidth<T>(column: DataTableColumn<T>): string | undefined {
  // العمود النصي مرن بطبيعته: عرض ثابت له (14rem مثلًا) يفرض عرضًا مفضّلًا
  // أكبر من الحاجة فيدفع بقية الأعمدة خارج الحاوية عند 1024. الباقي ياخده.
  if ((column.text || column.wrap) && column.emphasis !== "name") return undefined;
  if (column.width) return column.width;
  if (column.emphasis === "total") return "9.5rem";
  if (column.emphasis === "name") return undefined; // العمود المرن
  // عمود الإجراءات على قد أزراره (CSS: .row-actions { width: 1% })
  if (column.key === "actions") return undefined;
  if (column.key === "check") return "2.75rem";
  if (column.date) return "7rem";
  if (isNumeric(column)) return "7.5rem";
  if (column.text || column.wrap) return undefined;
  return hintWidth(column); // بلا تلميح: يبقى مرنًا (يأخذ الباقي)
}

/** عمود واحد على الأقل لازم يبقى مرنًا، وإلا الجدول المثبّت العرض يقسم
 *  الأعمدة بالتساوي ويضغط الأرقام. لو كل الأعمدة ليها عرض ثابت، أول عمود
 *  نصي (أو أول عمود مش رقمي) يبقى هو المرن. */
function flexibleKey<T>(columns: DataTableColumn<T>[]): string | undefined {
  const explicit = columns.find(
    (c) => c.width === undefined && (c.emphasis === "name" || c.text || c.wrap),
  );
  if (explicit) return explicit.key;
  const alreadyFlexible = columns.find((c) => defaultWidth(c) === undefined);
  if (alreadyFlexible) return alreadyFlexible.key;
  const firstText = columns.find((c) => !isNumeric(c) && c.key !== "actions" && c.key !== "check");
  return (firstText ?? columns[0])?.key;
}

/** أعمدة التاريخ والرمز تُعرف من اسمها حتى لو الشاشة لم تعلّمها:
 *  بلا ذلك يلتف «19/12/2026» إلى «19/12/202» و«6»، ورقم الفاتورة إلى سطرين. */
function isDateKey(key: string): boolean {
  return /(^|_)(date|day|due|created|updated)($|_)/i.test(key);
}
function isCodeKey(key: string): boolean {
  return /(^|_)(code|sku|ref|number|no|serial|id)($|_)/i.test(key);
}

function columnClassName<T>(column: DataTableColumn<T>): string | undefined {
  const classes = [
    column.className,
    isNumeric(column) ? "num" : undefined,
    column.emphasis === "total" ? "total" : undefined,
    column.emphasis === "name" ? "name" : undefined,
    column.date || isDateKey(column.key) ? "date" : undefined,
    isCodeKey(column.key) ? "nowrap" : undefined,
    column.text || column.wrap ? "text-cell" : undefined,
    column.key === "actions" ? "row-actions" : undefined,
    column.key === "check" ? "col-check" : undefined,
    column.align ? `align-${column.align}` : undefined,
  ].filter(Boolean);
  return classes.length ? classes.join(" ") : undefined;
}

function cellContent<T>(column: DataTableColumn<T>, row: T): ReactNode {
  const primary = column.render
    ? column.render(row)
    : (((row as Record<string, unknown>)[column.key] as ReactNode) ?? "—");
  if (column.emphasis !== "name") {
    /* عمود نصّي حر (text/wrap): النص يُلَف في صندوق بحد أدنى حقيقي
       للعرض (9rem)، فلا ينهار العمود إلى عرض صفر ويتحوّل الاسم إلى
       حرف في كل سطر. النص الأطول من ثلاثة سطور يُقصّ ويظهر كاملًا في
       title (table-tooltips.ts). */
    if ((column.text || column.wrap) && typeof primary === "string") {
      return <span className="cell-text">{primary}</span>;
    }
    /* أي عمود نصي (حتى بلا تلميح text) له حد أدنى حقيقي للعرض: بدونه
       ينضغط العمود إلى صفر حين يتجاوز مجموع الأعمدة الرقمية عرض الحاوية،
       فيلتف الاسم حرفًا في كل سطر ويطول الصف بطول الشاشة (أنواع العمولات). */
    if (
      !isNumeric(column) &&
      column.emphasis !== "total" &&
      !column.date &&
      !isDateKey(column.key) &&
      !isCodeKey(column.key) &&
      typeof primary === "string"
    ) {
      return <span className="cell-text cell-text--plain">{primary}</span>;
    }
    return primary;
  }
  const secondary = column.secondary?.(row);
  return (
    <span className="cell-name">
      <span
        className="cell-name__primary"
        title={typeof primary === "string" ? primary : undefined}
      >
        {primary}
      </span>
      {secondary != null && secondary !== "" ? (
        <span className="cell-name__secondary">{secondary}</span>
      ) : null}
    </span>
  );
}

function negativeClass<T>(
  column: DataTableColumn<T>,
  row: T,
  content: ReactNode,
): string | undefined {
  if (!isNumeric(column)) return undefined;
  const negative =
    column.isNegative?.(row) ??
    (typeof content === "string" && /^[-−(]/.test(content.trim()));
  return negative ? "is-negative" : undefined;
}

/** الجدول الموحّد: table-wrap + table.table، رأس ثابت، عرض ثابت بلا
 *  تمرير أفقي، إجمالي بارز، اسم هادئ بسطرين، وإجراءات ثابتة أخيرًا. */
export function DataTable<T>({
  columns,
  rows,
  rowKey,
  rowClassName,
  rowProps,
  renderDetailRow,
  tableClassName,
  footer,
  emptyMessage,
  empty,
  dense,
  stickyActions,
  caption,
  wrapClassName,
  searchable = true,
  searchPlaceholder,
  searchText,
  searchLabel,
  widthsFromCss,
}: DataTableProps<T>) {
  const [query, setQuery] = useState("");
  // نص الصف للبحث: إما دالة من الشاشة، وإما ما تعرضه الخلايا فعلًا — فلا
  // تحتاج كل شاشة تعريفًا جديدًا، وما تراه العين هو ما يُبحث فيه.
  const rowText = (row: T) =>
    searchText
      ? searchText(row)
      : columns.map((column) => nodeText(cellContent(column, row))).join(" ");
  const visibleRows = searchable ? filterRows(rows ?? [], query, rowText) : rows ?? [];
  const filtering = searchable && query.trim() !== "";
  const emptyText = filtering
    ? "لا توجد صفوف مطابقة للبحث."
    : emptyMessage ?? empty ?? "لا توجد بيانات بعد.";
  const sticky =
    stickyActions ?? columns[columns.length - 1]?.key === "actions";
  const flexKey = flexibleKey(columns);
  // تحت ١١٠٠px: بلا عروض مضمّنة على <col> — التوزيع بحسب المحتوى.
  const narrowTable = useNarrowTable();
  const tableClass = [
    "table",
    dense ? "table--dense" : undefined,
    sticky ? "sticky-actions" : undefined,
    tableClassName,
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className={wrapClassName ? `table-wrap ${wrapClassName}` : "table-wrap"}>
      {searchable && (
        <TableSearch
          value={query}
          onChange={setQuery}
          placeholder={searchPlaceholder}
          shown={visibleRows.length}
          total={(rows ?? []).length}
          label={searchLabel ?? caption}
        />
      )}
      <table className={tableClass}>
        {caption ? <caption>{caption}</caption> : null}
        <colgroup>
          {columns.map((column) => {
            // عرض صريح من الصفحة (نسبة مئوية في الجداول ذات table-layout: fixed)
            // يكسب على تلميحات العرض وعلى استثناء العمود المرن.
            const width = widthsFromCss
              ? undefined
              : column.width ??
                (narrowTable || column.key === flexKey ? undefined : defaultWidth(column));
            const style: CSSProperties | undefined = width
              ? { width }
              : undefined;
            return (
              <col key={column.key} className={column.className} style={style} />
            );
          })}
        </colgroup>
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.key} scope="col" className={columnClassName(column)}>
                {column.header ?? column.label ?? column.key}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {visibleRows.length > 0 ? (
            visibleRows.map((row, index) => {
              const key = rowKey ? rowKey(row, index) : index;
              const extra = rowProps?.(row, index);
              const detail = renderDetailRow?.(row, index);
              return (
              <Fragment key={key}>
              <tr
                {...extra}
                className={
                  [rowClassName?.(row, index), extra?.className].filter(Boolean).join(" ") || undefined
                }
              >
                {columns.map((column) => {
                  const content = cellContent(column, row);
                  const classes = [
                    columnClassName(column),
                    negativeClass(column, row, content),
                  ]
                    .filter(Boolean)
                    .join(" ");
                  return (
                    <td
                      key={column.key}
                      className={classes || undefined}
                      /* في وضع البطاقة/الكارت (أقل من 1200px) الرأس بيختفي،
                         فالرقم المالي بلا اسم عموده يُقرأ غلط. نحمّل اسم
                         العمود على الخلية زي صف الإجمالي (tfoot) بالظبط،
                         والـCSS بيرسمه من data-mobile-label / data-label. */
                      data-label={column.header ?? column.label ?? ""}
                      data-mobile-label={column.header ?? column.label ?? ""}
                      title={
                        column.emphasis !== "name" &&
                        typeof content === "string"
                          ? content
                          : undefined
                      }
                    >
                      {content}
                    </td>
                  );
                })}
              </tr>
              {detail ? (
                <tr className="table-detail-row">
                  <td colSpan={columns.length}>{detail}</td>
                </tr>
              ) : null}
              </Fragment>
              );
            })
          ) : (
            <tr>
              <td className="table-empty-cell" colSpan={columns.length}>
                {emptyText}
              </td>
            </tr>
          )}
        </tbody>
        {/* الإجماليات مخفية أثناء البحث: صف الإجمالي يخص كل الصفوف
            المحمّلة، وعرضه تحت مجموعة مفلترة يقرأه المحاسب كإجماليها. */}
        {footer && !filtering && visibleRows.length > 0 ? (
          <tfoot>
            {Array.isArray(footer) ? (
              <tr>
                {columns.map((column, index) => (
                  // خلية الإجمالي تحمل عنوان عمودها: في وضع الكروت على
                  // الموبايل الرقم بلا اسم عموده يُقرأ غلط.
                  <td
                    key={column.key}
                    className={columnClassName(column)}
                    data-label={column.header ?? column.label ?? ""}
                    data-mobile-label={column.header ?? column.label ?? ""}
                  >
                    {footer[index] ?? null}
                  </td>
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
export type BadgeTone = "grey" | "blue" | "green" | "amber" | "red" | "void";

const BADGE_TONE_STYLE: Record<BadgeTone, { background: string; color: string; border?: string }> = {
  grey: { background: "var(--surface-muted)", color: "var(--muted)" },
  blue: { background: "var(--accent-soft)", color: "var(--accent-strong)" },
  green: { background: "var(--success-soft)", color: "var(--success)" },
  amber: { background: "var(--warning-soft)", color: "var(--warning)" },
  red: { background: "var(--danger-soft)", color: "var(--danger)" },
  // «معكوسة»: أحمر فاتح بحدود متقطّعة — متميّز عن «مسودة» (رمادي) وعن
  // «مرفوضة» (أحمر مصمت)، فسطر معكوس ما يتقريش مسودة.
  void: { background: "var(--danger-soft)", color: "var(--danger)", border: "1px dashed var(--danger)" },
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
  REVERSED: { label: "معكوسة", tone: "void" },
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
  // قيمة سداد غير معروفة: «—» بدل طباعة الكود الإنجليزي الخام في واجهة عربية
  // (من غير إخفاء الخلية تمامًا — علامة الاستفهام تقول إن فيه قيمة مش معرّفة).
  if (!m) return <>—</>;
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
  // بند ٤٩: إيقاف الصرف ليس إلغاءً — الالتزام قائم والورقة موجودة.
  STOPPED: { label: "إيقاف صرف", tone: "amber" },
  PARTIAL: { label: "محصّل جزئيًا", tone: "blue" },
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
  // `reload` اسم بديل لـ`retry`: صفحات ٢٨/١٢ بتنادي reload بعد أي إجراء.
  return { data, loading, error, setData, retry, reload: retry };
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
