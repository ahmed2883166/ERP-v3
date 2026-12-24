// ورقة القوائم المالية (الميزانية، الدخل، ميزان المراجعة، التدفقات).
//
// الشكل: ترويسة موحّدة من إعدادات الشركة (شعار، اسم، فرع، عنوان، رقم ضريبي)
// وسطر عنوان القائمة والفترة، ثم جدول بند/مبلغ بأرقام لاتينية مفصولة
// بالآلاف، ثم تذييل يحمل اسم الشركة وتاريخ الطباعة ورقم الصفحة.
//
// الترقيم: CSS وحده لا يعطي رقم صفحة في كروم (@page margin boxes غير مدعومة)،
// فالورقة تُقسَّم إلى صفحات بارتفاع ثابت مقيسة فعليًا: تُقاس الترويسة وكل
// سطر مرة واحدة قبل العرض، ثم توزَّع السطور على صفحات بحيث لا يُقطع سطر بين
// صفحتين، وتُعاد الترويسة أعلى كل صفحة والتذييل أسفلها.
//
// العرض فقط: لا حساب ولا رقم يُعاد اشتقاقه هنا — كل قيمة تصل جاهزة من
// التقرير نفسه (خدمات reports)، والورقة ترتّبها وتطبعها.
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";

export interface StatementColumn {
  label: string;
  /** عمود مبلغ: يُحاذى لليسار بخط أرقام ثابت العرض. */
  numeric?: boolean;
}

export type StatementRowKind = "group" | "line" | "subtotal" | "total" | "note" | "spacer";

export interface StatementRow {
  /** خلية البيان ثم خلية لكل عمود مبلغ. */
  cells: ReactNode[];
  kind?: StatementRowKind;
  /** مسافة بادئة (بكسل) لسطر حساب داخل بنده. */
  indent?: number;
}

export interface StatementHeader {
  companyName?: string;
  logo?: string;
  branchName?: string;
  address?: string;
  taxNumber?: string;
  phone?: string;
  email?: string;
}

/** ارتفاع منطقة الطباعة بالبكسل (CSS px = 1/96 بوصة) بعد هوامش @page. */
const PAGE_HEIGHT: Record<"a4" | "a4-landscape", number> = {
  // A4 297mm − هامش 12mm أعلى وأسفل = 273mm ≈ 1032px.
  a4: 1031,
  // A4 عرضي 210mm − هامش 10mm أعلى وأسفل = 190mm ≈ 718px.
  "a4-landscape": 718,
};
const PAGE_WIDTH: Record<"a4" | "a4-landscape", number> = {
  // A4 210mm − هامش 12mm يمين ويسار، بهامش أمان لكل ناحية.
  a4: 680,
  // A4 عرضي: القياس على 1020px لا على العرض الكامل 1047px — القياس لازم
  // يكون أضيق من منطقة الطباعة الفعلية، وإلا خرج آخر عمود خارج الورقة في
  // الطباعة المباشرة (تُقاس السطور على الأضيق وتُطبع على الأوسع: آمن).
  "a4-landscape": 1020,
};

function Head({
  title,
  header,
  period,
  printDate,
  meta,
}: {
  title: string;
  header: StatementHeader;
  period?: string;
  printDate: string;
  meta?: { label: string; value: string }[];
}) {
  return (
    <div className="stmt-head">
      <div className="stmt-head-main">
        <div className="stmt-company">
          {header.logo && <img className="stmt-logo" src={header.logo} alt={header.companyName ?? "شعار الشركة"} />}
          <div className="stmt-company-text">
            <div className="stmt-company-name">{header.companyName || "شركتي"}</div>
            <div className="stmt-company-lines">
              {header.branchName && <span>فرع: {header.branchName}</span>}
              {header.address && <span>{header.address}</span>}
              {header.taxNumber && (
                <span>
                  الرقم الضريبي: <bdi dir="ltr">{header.taxNumber}</bdi>
                </span>
              )}
              {header.phone && (
                <span>
                  ت: <bdi dir="ltr">{header.phone}</bdi>
                </span>
              )}
              {header.email && <span>{header.email}</span>}
            </div>
          </div>
        </div>
        <div className="stmt-doc">
          <div className="stmt-title">{title}</div>
          {period && <div className="stmt-period">{period}</div>}
          <div className="stmt-printdate">تاريخ الطباعة: {printDate}</div>
        </div>
      </div>
      {meta && meta.length > 0 && (
        <div className="stmt-meta">
          {meta.map((item) => (
            <span key={item.label}>
              <span className="stmt-meta-label">{item.label}</span> {item.value}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

function Table({
  columns,
  rows,
}: {
  columns: StatementColumn[];
  rows: StatementRow[];
}) {
  return (
    <table className="stmt-table">
      <thead>
        <tr>
          {columns.map((column, index) => (
            <th key={`${column.label}-${index}`} className={column.numeric ? "stmt-num" : undefined}>
              {column.label}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, index) => (
          <tr key={index} className={`stmt-row stmt-${row.kind ?? "line"}`}>
            {row.cells.map((cell, cellIndex) => (
              <td
                key={cellIndex}
                className={cellIndex > 0 ? "stmt-num" : undefined}
                style={
                  cellIndex === 0 && row.indent ? { paddingInlineStart: `${row.indent}px` } : undefined
                }
              >
                {cell}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/**
 * ورقة قائمة مطبوعة مقسّمة إلى صفحات، بترويسة متكرّرة وتذييل مرقّم.
 *
 * rows تُبنى من بيانات التقرير كما هي (بند + مبلغ لكل عمود)، والورقة لا
 * تحسب أي رقم — التجميعات تصل جاهزة من الخدمة أو تُجمع من إجماليات البنود
 * المعروضة نفسها فلا يظهر في الورق رقم ليس في التقرير.
 */
export function StatementSheet({
  title,
  header,
  period,
  printDate,
  meta,
  columns,
  rows,
  note,
  paper = "a4",
  footerNote,
}: {
  title: string;
  header: StatementHeader;
  /** الفترة أو «في تاريخ …» بالعربي. */
  period?: string;
  printDate: string;
  meta?: { label: string; value: string }[];
  columns: StatementColumn[];
  rows: StatementRow[];
  /** ملاحظة تُطبع أسفل الجدول في آخر صفحة. */
  note?: string;
  paper?: "a4" | "a4-landscape";
  /** سطر إضافي في التذييل (مثل نطاق الفرع). */
  footerNote?: string;
}) {
  const pageHeight = PAGE_HEIGHT[paper];
  const pageWidth = PAGE_WIDTH[paper];
  const measureRef = useRef<HTMLDivElement | null>(null);
  const [pages, setPages] = useState<number[][] | null>(null);

  useLayoutEffect(() => {
    let cancelled = false;
    const run = () => {
      const root = measureRef.current;
      if (!root || cancelled) return;
      const head = root.querySelector<HTMLElement>(".stmt-head");
      const thead = root.querySelector<HTMLElement>(".stmt-table thead");
      const trs = Array.from(root.querySelectorAll<HTMLElement>(".stmt-table tbody tr"));
      const headH = head?.offsetHeight ?? 0;
      const theadH = thead?.offsetHeight ?? 0;
      // هامش أمان 8px: تقريب ارتفاعات الخط بين الشاشة والطباعة لا يقطع سطرًا.
      const footerH = 34;
      const usable = pageHeight - headH - footerH - 8;
      const chunks: number[][] = [];
      let current: number[] = [];
      let used = theadH;
      trs.forEach((tr, index) => {
        const height = tr.offsetHeight;
        // الصفحة الأولى تحمل الترويسة كاملة، فما تبقّى لها هو usable − theadH.
        if (current.length > 0 && used + height > usable) {
          chunks.push(current);
          current = [];
          used = theadH;
        }
        current.push(index);
        used += height;
      });
      if (current.length > 0) chunks.push(current);
      setPages(chunks.length > 0 ? chunks : [[]]);
    };
    // الخطوط تُحمَّل بعد أول رسم؛ القياس قبلها يعطي ارتفاعات مختلفة.
    const fonts = (document as Document & { fonts?: FontFaceSet }).fonts;
    if (fonts?.ready) {
      fonts.ready.then(run).catch(run);
    } else {
      run();
    }
    return () => {
      cancelled = true;
    };
  }, [rows, columns, pageHeight]);

  useEffect(() => {
    // إعادة القياس عند تغيّر عرض النافذة قبل الطباعة (ارتفاعات الأسطر تتغير).
    const onResize = () => setPages(null);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  const head = (
    <Head title={title} header={header} period={period} printDate={printDate} meta={meta} />
  );

  return (
    <div className="stmt-sheet">
      {/* قياس مخفي: نفس عرض الصفحة تمامًا، فلا يختلف ارتفاع السطر عن المطبوع. */}
      <div className="stmt-measure" aria-hidden="true" style={{ width: `${pageWidth}px` }} ref={measureRef}>
        {head}
        <Table columns={columns} rows={rows} />
      </div>

      {pages === null ? (
        <div className="stmt-page" style={{ width: `${pageWidth}px`, minHeight: `${pageHeight}px` }}>
          {head}
          <Table columns={columns} rows={rows} />
        </div>
      ) : (
        pages.map((indexes, pageIndex) => (
          <div
            key={pageIndex}
            className="stmt-page"
            style={{ width: `${pageWidth}px`, minHeight: `${pageHeight}px` }}
          >
            {head}
            <Table columns={columns} rows={indexes.map((index) => rows[index])} />
            {pageIndex === pages.length - 1 && note && <p className="stmt-note">{note}</p>}
            <div className="stmt-foot">
              <span>{header.companyName || "شركتي"}</span>
              <span>{footerNote ?? header.branchName ?? ""}</span>
              <span>تاريخ الطباعة: {printDate}</span>
              <span>
                صفحة {pageIndex + 1} من {pages.length}
              </span>
            </div>
          </div>
        ))
      )}
    </div>
  );
}
