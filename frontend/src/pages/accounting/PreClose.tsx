import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { apiGet, companyIdOf, fmtMoney, type FiscalYear } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { Button } from "../../components/Button";
import { PrintPreview } from "../../components/PrintPreview";

/** صف معلّق واحد: نوعه وعدده ومبلغه ومساره في البرنامج. */
export interface PreCloseRow {
  section: string;
  kind: string;
  title: string;
  path: string;
  count: number;
  /** null = بند بطبيعته بلا مبلغ (جلسة جرد، شهر بلا مرتبات). */
  amount: string | null;
  amount_rows: number;
  hint: string;
  items: { label: string; date: string; detail: string }[];
}

export interface PreCloseSection {
  key: string;
  title: string;
  rows: PreCloseRow[];
  count: number;
  amount: string | null;
  ok: boolean;
}

export interface PreCloseBoard {
  fiscal_year: number;
  fiscal_year_name: string;
  start_date: string;
  end_date: string;
  can_close: boolean;
  ready: boolean;
  sections: PreCloseSection[];
  review: PreCloseSection;
  blockers_count: number;
  blockers_total: string | null;
  notices_count: number;
  net_profit: string;
  has_activity: boolean;
}

/**
 * عنوان المجموعة على ورقة الطباعة: مختصر لأن عمود «المجموعة» ضيق،
 * فالعنوان الطويل («بنود الإقفال الناقصة (جرد، إهلاك، مطابقة بنك)») كان
 * يُقطع بـ«…» على الورق. الشاشة تعرض العنوان الكامل كما هو.
 */
const PRINT_SECTION_TITLES: Record<string, string> = {
  closing_items: "بنود الإقفال الناقصة",
};

/**
 * شاشة «قبل ما تقفل السنة»: تجمع كل ما هو معلّق قبل الإقفال في مكان واحد.
 *
 * الأرقام كلها من الخادم (accounting/pre_close_board.py) وهي نفس موانع
 * معاينة الإقفال بالحرف — الشاشة لا تحسب ولا تفحص شيئًا بنفسها، فقط
 * تعرض: صف لكل نوع معلّق بعدده ومبلغه وزر «افتح» ينقل لشاشته.
 */
export default function PreClosePage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const [yearId, setYearId] = useState<number | null>(null);
  const [showPrint, setShowPrint] = useState(false);
  const canView = hasPerm("accounting:view");

  const years = useLoad<FiscalYear[]>(
    () => (companyId ? apiGet<FiscalYear[]>(`/core/fiscal-years/?company=${companyId}`) : Promise.resolve([])),
    [companyId],
  );

  // السنة الافتراضية: أحدث سنة مفتوحة (هي التي يقفلها العميل الآن).
  const defaultYear = useMemo(() => {
    const list = years.data ?? [];
    const open = list.filter((year) => !year.is_closed);
    const pool = open.length ? open : list;
    return pool.length ? [...pool].sort((a, b) => (a.start_date < b.start_date ? 1 : -1))[0] : null;
  }, [years.data]);
  const selected = years.data?.find((year) => year.id === yearId) ?? defaultYear;

  const board = useLoad<PreCloseBoard | null>(
    () =>
      companyId && selected
        ? apiGet<PreCloseBoard>(`/core/fiscal-years/${selected.id}/pre_close_board/?company=${companyId}`)
        : Promise.resolve(null),
    [companyId, selected?.id],
  );

  const data = board.data;
  const pendingSections = (data?.sections ?? []).filter((section) => !section.ok);

  return (
    <div>
      <PageHeader
        title="قبل ما تقفل السنة"
        subtitle="كل ما هو معلّق قبل الإقفال في شاشة واحدة — الأعداد والمبالغ من مستندات النظام نفسها."
      />

      {!canView && (
        <Card>
          <p className="muted">هذه الشاشة تحتاج صلاحية عرض المحاسبة.</p>
        </Card>
      )}

      {canView && years.error && <ErrorBox message={years.error} />}
      {canView && years.loading && <Loading />}

      {canView && !years.loading && !years.data?.length && (
        <Card>
          <p className="muted">لا توجد سنة مالية على النظام — أنشئ السنة من «السنوات المالية والإقفال» أولًا.</p>
        </Card>
      )}

      {canView && selected && (
        <Card>
          <div className="d-flex flex-wrap align-items-end gap-3 mb-3">
            <label className="d-flex flex-column gap-1">
              <span className="muted small">السنة المالية</span>
              <select
                className="form-select form-select-sm"
                style={{ minWidth: 220 }}
                value={selected.id}
                onChange={(event) => setYearId(Number(event.target.value))}
              >
                {(years.data ?? []).map((year) => (
                  <option key={year.id} value={year.id}>
                    {year.name} ({year.start_date} → {year.end_date}){year.is_closed ? " — مقفلة" : ""}
                  </option>
                ))}
              </select>
            </label>
            <div className="ms-auto d-flex gap-2">
              <Button variant="secondary" onClick={() => setShowPrint(true)} disabled={!data}>
                اطبع
              </Button>
              <Link className="btn btn-sm btn-outline-secondary" to="/accounting/fiscal-years">
                معاينة الإقفال
              </Link>
            </div>
          </div>

          {board.error && <ErrorBox message={board.error} />}
          {board.loading && <Loading />}

          {data && (
            <div>
              <div className={`alert ${data.ready ? "alert-success" : "alert-warning"} d-flex flex-wrap gap-3`}>
                {data.ready ? (
                  <strong>السنة جاهزة للإقفال — مفيش أي بند معلّق على {data.fiscal_year_name}.</strong>
                ) : (
                  <>
                    <strong>
                      {data.blockers_count} بند معلّق يمنع إقفال {data.fiscal_year_name}
                      {data.blockers_total ? ` — بإجمالي ${fmtMoney(data.blockers_total)}` : ""}.
                    </strong>
                    <span className="muted small">افتح كل بند من زر «افتح» وعالجه، ثم حدّث الصفحة.</span>
                  </>
                )}
              </div>

              {data.sections.map((section) => (
                <section key={section.key} className="mb-3">
                  <h3 className="h6 d-flex justify-content-between align-items-center border-bottom pb-1 mb-2">
                    <span>{section.title}</span>
                    {section.ok ? (
                      <span className="badge text-bg-success">سليم</span>
                    ) : (
                      <span className="muted small">
                        {section.count} مستند
                        {section.amount ? ` — ${fmtMoney(section.amount)}` : ""}
                      </span>
                    )}
                  </h3>
                  {section.ok ? (
                    <p className="muted small mb-2">لا يوجد شيء معلّق هنا.</p>
                  ) : (
                    <table className="table table-sm align-middle mb-0">
                      <thead>
                        <tr>
                          <th>البند</th>
                          <th className="text-center text-nowrap">العدد</th>
                          <th className="text-end text-nowrap">المبلغ</th>
                          <th className="text-center no-print">الشاشة</th>
                        </tr>
                      </thead>
                      <tbody>
                        {section.rows.map((row) => (
                          <tr key={row.kind}>
                            <td>
                              <div>{row.title}</div>
                              {row.hint && <div className="muted small">{row.hint}</div>}
                              {row.items.length > 0 && (
                                <details className="small no-print">
                                  <summary className="muted">أول {row.items.length} مستند</summary>
                                  <ul className="mb-0">
                                    {row.items.map((item, index) => (
                                      <li key={`${row.kind}-${index}`}>
                                        {item.label} — {item.date}
                                        {item.detail ? ` — ${item.detail}` : ""}
                                      </li>
                                    ))}
                                  </ul>
                                </details>
                              )}
                            </td>
                            <td className="text-center text-nowrap">{row.count}</td>
                            <td className="text-end text-nowrap">{row.amount ? fmtMoney(row.amount) : "—"}</td>
                            <td className="text-center no-print">
                              <Link className="btn btn-sm btn-outline-primary" to={row.path}>
                                افتح
                              </Link>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </section>
              ))}

              {!data.review.ok && (
                <section className="mb-3">
                  <h3 className="h6 d-flex justify-content-between align-items-center border-bottom pb-1 mb-2">
                    <span>{data.review.title}</span>
                    <span className="muted small">
                      {data.review.count} مستند{data.review.amount ? ` — ${fmtMoney(data.review.amount)}` : ""}
                    </span>
                  </h3>
                  <table className="table table-sm align-middle mb-0">
                    <thead>
                      <tr>
                        <th>البند</th>
                        <th className="text-center text-nowrap">العدد</th>
                        <th className="text-end text-nowrap">المبلغ</th>
                        <th className="text-center no-print">الشاشة</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.review.rows.map((row) => (
                        <tr key={row.kind}>
                          <td>
                            <div>{row.title}</div>
                            {row.hint && <div className="muted small">{row.hint}</div>}
                          </td>
                          <td className="text-center text-nowrap">{row.count}</td>
                          <td className="text-end text-nowrap">{row.amount ? fmtMoney(row.amount) : "—"}</td>
                          <td className="text-center no-print">
                            <Link className="btn btn-sm btn-outline-secondary" to={row.path}>
                              افتح
                            </Link>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </section>
              )}

              <p className="muted small mb-0">
                بنود معلّقة: {data.blockers_count} — تنبيهات غير مانعة: {data.notices_count} — صافي ربح السنة حتى
                الآن: {fmtMoney(data.net_profit)}
                {pendingSections.length === 0 && data.ready ? " — لا شيء يمنع الإقفال." : ""}
              </p>
            </div>
          )}
        </Card>
      )}

      {/* ورقة الطباعة تُبنى من نفس بيانات اللوحة، بلا عناصر الشاشة التفاعلية:
          جدول واحد بأربعة أعمدة (المجموعة، البند، العدد، المبلغ) وصف إجمالي،
          فلا تخرج ورقة بأعمدة فاضية أو صفوف مقسومة بين صفحتين. */}
      {showPrint && data && (
        <PrintPreview
          docType="pre_close_board"
          title={`قبل ما تقفل السنة — ${data.fiscal_year_name}`}
          meta={[
            { label: "السنة المالية", value: `${data.start_date} → ${data.end_date}` },
            { label: "حالة الإقفال", value: data.ready ? "جاهزة للإقفال" : `${data.blockers_count} بند معلّق` },
          ]}
          onClose={() => setShowPrint(false)}
        >
          <p>
            {data.ready
              ? `السنة جاهزة للإقفال — مفيش أي بند معلّق على ${data.fiscal_year_name}.`
              : `${data.blockers_count} بند معلّق يمنع إقفال ${data.fiscal_year_name}${
                  data.blockers_total ? ` — بإجمالي ${fmtMoney(data.blockers_total)}` : ""
                }.`}
          </p>
          <table className="table table-sm align-middle">
            <thead>
              <tr>
                <th style={{ width: "16%" }}>المجموعة</th>
                <th>البند</th>
                <th className="text-center text-nowrap">العدد</th>
                <th className="text-end text-nowrap">المبلغ</th>
              </tr>
            </thead>
            <tbody>
              {pendingSections.flatMap((section) =>
                section.rows.map((row) => (
                  <tr key={`${section.key}-${row.kind}`}>
                    <td>{PRINT_SECTION_TITLES[section.key] ?? section.title}</td>
                    <td>
                      {row.title}
                      {row.hint && <div className="muted small">{row.hint}</div>}
                    </td>
                    <td className="text-center text-nowrap">{row.count}</td>
                    <td className="text-end text-nowrap">{row.amount ? fmtMoney(row.amount) : "—"}</td>
                  </tr>
                )),
              )}
              {pendingSections.length === 0 && (
                <tr>
                  <td colSpan={4} className="text-center muted">
                    لا يوجد بند معلّق.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
          {data.blockers_total && (
            // الإجمالي سطر مستقل تحت الجدول: داخل tfoot بعمود colSpan كان
            // يُضغط عمود المبلغ فيُطبع «…11.57» بدل الرقم كاملًا.
            <p className="print-total-row">
              إجمالي المبالغ المعلّقة: <strong>{fmtMoney(data.blockers_total)}</strong>
            </p>
          )}

          {!data.review.ok && (
            <>
              <h3 className="h6 mt-3">{data.review.title}</h3>
              <table className="table table-sm align-middle">
                <thead>
                  <tr>
                    <th>البند</th>
                    <th className="text-center text-nowrap">العدد</th>
                    <th className="text-end text-nowrap">المبلغ</th>
                  </tr>
                </thead>
                <tbody>
                  {data.review.rows.map((row) => (
                    <tr key={`review-${row.kind}`}>
                      <td>
                        {row.title}
                        {row.hint && <div className="muted small">{row.hint}</div>}
                      </td>
                      <td className="text-center text-nowrap">{row.count}</td>
                      <td className="text-end text-nowrap">{row.amount ? fmtMoney(row.amount) : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}

          <p className="muted small">
            بنود معلّقة: {data.blockers_count} — تنبيهات غير مانعة: {data.notices_count} — صافي ربح السنة حتى الآن:{" "}
            {fmtMoney(data.net_profit)}
          </p>
        </PrintPreview>
      )}
    </div>
  );
}
