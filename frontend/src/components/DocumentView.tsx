// مكوّنات «وضع العرض» للمستندات: ترويسة واحدة، وشبكة حقول، وصندوق إجماليات،
// ورابط القيد. تستخدمها فاتورة البيع وفاتورة الشراء والمرتجع وإيصال العميل
// ودفعة المورّد، فيفتح كل مستند بنفس الشكل ونفس مواضع الأزرار.
import type { MouseEvent, ReactNode } from "react";
import { Link } from "react-router-dom";
import { Card, ErrorBox, Loading, PageHeader } from "./ui";

function isEmpty(value: ReactNode): boolean {
  return value === null || value === undefined || value === "" || value === "—";
}

/**
 * 404 عام يعني «المستند مش موجود» لا «تعذّر تحميل البيانات»: المستند اتحذف
 * والشاشة لسه على مساره، أو الرابط قديم. الرسالة الإنجليزية الخام
 * (`No SalesInvoice matches the given query`) كانت تظهر كعطل مع بانر تحميل.
 *
 * 404 برسالة عربية صريحة (مثل «الفاتورة … تخص فرع …») تفضل خطأً معروضًا:
 * فيها سبب يفهمه المستخدم.
 */
export function isMissingDocumentError(message?: string | null): boolean {
  if (!message) return false;
  const text = message.trim();
  return (
    text === "خطأ 404" ||
    /^not found\.?$/i.test(text) ||
    text.includes("matches the given query")
  );
}

function MissingDocument({ message, backTo, backLabel }: { message: string; backTo: string; backLabel: string }) {
  return (
    <div className="doc-missing">
      <p className="muted">{message}</p>
      <Link className="btn btn-outline-secondary btn-sm" to={backTo}>
        {backLabel}
      </Link>
    </div>
  );
}

export function DocViewPage({
  title,
  subtitle,
  badge,
  backTo,
  backLabel,
  actions,
  loading,
  error,
  missing,
  children,
}: {
  title: string;
  subtitle?: string;
  /** شارة الحالة في الترويسة (DocumentStatusBadge أو ما يشبهها). */
  badge?: ReactNode;
  backTo: string;
  backLabel: string;
  /** أزرار المستند: تعديل/ترحيل/إلغاء/عكس/طباعة. */
  actions?: ReactNode;
  loading?: boolean;
  error?: string | null;
  /** نص يظهر حين لا يوجد المستند أصلًا. */
  missing?: string;
  children?: ReactNode;
}) {
  return (
    <div>
      <PageHeader title={title} subtitle={subtitle} />
      <div className="doc-hero" aria-label="ترويسة المستند">
        <div className="doc-hero-actions doc-hero-status">{badge}</div>
        <div className="doc-hero-actions">
          <Link className="btn btn-outline-secondary btn-sm" to={backTo}>
            {backLabel}
          </Link>
          {actions}
        </div>
      </div>
      {loading ? (
        <Loading />
      ) : isMissingDocumentError(error) ? (
        <MissingDocument
          message="المستند مش موجود — يمكن أن يكون اتحذف أو الرابط قديم."
          backTo={backTo}
          backLabel={backLabel}
        />
      ) : error ? (
        <ErrorBox message={error} />
      ) : missing ? (
        <MissingDocument message={missing} backTo={backTo} backLabel={backLabel} />
      ) : (
        children
      )}
    </div>
  );
}

/** حقول المستند كما يقرأها المحاسب: خانة اسم وخانة قيمة، عمودان في الشبكة. */
export function DocFields({
  rows,
  title = "بيانات المستند",
}: {
  rows: { label: string; value: ReactNode; hideWhenEmpty?: boolean }[];
  title?: string;
}) {
  const visible = rows.filter((row) => !(row.hideWhenEmpty && isEmpty(row.value)));
  return (
    <Card title={title}>
      <div className="table-wrap">
        <table className="table table--compact">
          <tbody>
            {visible.map((row) => (
              <tr key={row.label}>
                <td className="muted">{row.label}</td>
                <td>{row.value}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

/** الإجماليات: آخر سطر (الإجمالي) بارز، وما فوقه تفصيل. */
export function DocTotals({
  rows,
  title = "الإجماليات",
}: {
  rows: { label: string; value: ReactNode; strong?: boolean }[];
  title?: string;
}) {
  return (
    <Card title={title}>
      <div className="table-wrap">
        <table className="table table--compact">
          <tbody>
            {rows.map((row) => (
              <tr key={row.label}>
                <td>{row.strong ? <strong>{row.label}</strong> : row.label}</td>
                <td className="num">
                  {row.strong ? <strong>{row.value}</strong> : row.value}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

/** كارت قسم داخل صفحة العرض (بنود، سداد، سجل…). */
export function DocSection({ title, children }: { title: string; children: ReactNode }) {
  return <Card title={title}>{children}</Card>;
}

/**
 * رابط قيد المستند: يفتح شاشة قيود اليومية على رقم القيد نفسه.
 * الرقم هو ما يقرأه المحاسب ويبحث به، فالبحث بالرقم أوصل من تمرير معرّف.
 */
export function JournalLink({ number, label }: { number: string; label?: string }) {
  return (
    <Link to={`/accounting/journals?search=${encodeURIComponent(number)}`}>
      {label ? `${label} ` : ""}
      {number}
    </Link>
  );
}

/**
 * فتح المستند بالنقر على صفه في القائمة.
 *
 * القائمة كانت تعرض رقمًا فقط بلا طريق ظاهر لفتح المستند، والنقر على الصف
 * لا يفعل شيئًا. النقر في أي مكان بالصف يفتح صفحة العرض، والنقر على زر أو
 * رابط أو خانة إدخال يبقى لصاحبه، وتحديد نص لا يفتح شيئًا.
 */
export function rowLinkProps(to: string, navigate: (path: string) => void) {
  return {
    onClick: (event: MouseEvent<HTMLTableRowElement>) => {
      const target = event.target as HTMLElement;
      if (target.closest("a,button,input,select,textarea,label,[role='button']")) return;
      if (typeof window !== "undefined" && window.getSelection()?.toString()) return;
      navigate(to);
    },
    style: { cursor: "pointer" } as const,
  };
}
