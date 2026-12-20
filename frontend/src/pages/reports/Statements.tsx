// القوائم المالية بسنة المقارنة (المرحلة 7 — من النواة).
// صفحتان في ملف واحد: قائمة الدخل + الميزانية، كل منهما بأعمدة
// الحالي / السابق / الفرق / نسبة التغير.
// ملاحظة: الصفحتان غير موصولتين بالقوائم بعد — التوصيل بعد دفع الطبي.
import { useState } from "react";
import { Link } from "react-router-dom";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { PrintPreview } from "../../components/PrintPreview";
import { monthStart, today } from "../commercial";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { fmtDateDMY } from "../../dates";
import { fmtPct as fmtPctShared } from "./format";

import { fmtDateArLong, fmtPeriodArLong } from "../../datesAr";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
export interface ComparisonLine {
  current: string;
  prior: string;
  variance: string;
  change_pct: string | null;
}

interface IncomeStatementData {
  revenue: string;
  cogs: string;
  gross_profit: string;
  project_costs: string;
  standard_cost_variance: string;
  stock_difference: string;
  other_expenses: string;
  net_income: string;
}

export interface IncomeStatementComparison {
  date_from: string;
  date_to: string;
  compare_year: number;
  prior_date_from: string;
  prior_date_to: string;
  current: IncomeStatementData;
  prior: IncomeStatementData;
  comparison: Record<string, ComparisonLine>;
}

interface BalanceSheetData {
  assets: string;
  liabilities: string;
  equity: string;
  net_income: string;
  total_equity: string;
  balanced: boolean;
  difference: string;
  /** عدد الحسابات التي تصنيفها مستنتج من الاسم ولم يؤكده المستخدم بعد. */
  estimated_class_count?: number;
  estimated_class_accounts?: { code: string; name_ar: string }[];
}

export interface BalanceSheetComparison {
  as_of: string;
  compare_year: number;
  prior_as_of: string;
  current: BalanceSheetData;
  prior: BalanceSheetData;
  comparison: Record<string, ComparisonLine>;
}

function fmtPct(v: string | null): string {
  return fmtPctShared(v);
}

export function ComparisonTable({
  rows,
  showPriorColumns = false,
}: {
  rows: { label: string; line: ComparisonLine; bold?: boolean }[];
  /** المستخدم طلب سنة مقارنة: تظهر الأعمدة حتى لو كانت فارغة. */
  showPriorColumns?: boolean;
}) {
  // عمود كل خلاياه «—» لا يحمل معلومة: بلا سنة مقارنة تصبح أعمدة
  // السابق/الفرق/التغير كلها شرطات فتبدو الشاشة معطلة. نخفيها فقط
  // حين تفرغ بالكامل، وتظهر فورًا حين تصل بيانات سنة المقارنة.
  // الـAPI يرسل «0.00» لا null حين لا توجد سنة مقارنة، فالصفر يعني فراغًا
  // هنا: عمود كله أصفار ياخد نص عرض الجدول بلا معلومة.
  const priorEmpty = !showPriorColumns && rows.every((r) => !Number(r.line.prior ?? 0));
  const varianceEmpty = priorEmpty || rows.every((r) => !Number(r.line.variance ?? 0));
  const changeEmpty = priorEmpty || rows.every((r) => r.line.change_pct == null);
  return (
    <div className="table-wrap">
      {priorEmpty && (
        <p className="muted">
          لا توجد بيانات لسنة المقارنة — أعمدة «السابق» و«الفرق» و«التغير» تظهر
          تلقائيًا عند توفرها.
        </p>
      )}
      <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th>البند</th>
            <th>الحالي</th>
            {!priorEmpty && <th>السابق</th>}
            {!varianceEmpty && <th>الفرق</th>}
            {!changeEmpty && <th>التغير %</th>}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.label}>
              <td>{r.bold ? <strong>{r.label}</strong> : r.label}</td>
              <td className="num">
                {r.bold ? <strong>{fmtMoney(r.line.current)}</strong> : fmtMoney(r.line.current)}
              </td>
              {!priorEmpty && <td className="num">{fmtMoney(r.line.prior)}</td>}
              {!varianceEmpty && <td className="num">{fmtMoney(r.line.variance)}</td>}
              {!changeEmpty && <td className="num">{fmtPct(r.line.change_pct)}</td>}
            </tr>
          ))}
        </tbody>
      </table>
      </div>
    </div>
  );
}

function YearInput({
  label,
  value,
  onChange,
}: {
  label: string;
  value: number;
  onChange: (v: number) => void;
}) {
  return (
    <label className="field">
      <span>{label}</span>
      <input
        type="number"
        value={value}
        min={1900}
        max={2100}
        onChange={(e) => onChange(parseInt(e.target.value, 10) || value)}
      />
    </label>
  );
}

export function IncomeStatementComparisonPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const thisYear = new Date().getFullYear();
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [compareYear, setCompareYear] = useState(thisYear - 1);
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState({
    from: monthStart(),
    to: today(),
    year: thisYear - 1,
  });
  const rep = useLoad<IncomeStatementComparison>(
    () =>
      apiGet<IncomeStatementComparison>(
        `/reports/income-statement/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}&compare_year=${applied.year}`,
      ),
    [companyId, applied.from, applied.to, applied.year],
  );
  const rows = rep.data
    ? [
        { label: "الإيرادات", line: rep.data.comparison.revenue },
        { label: "تكلفة البضاعة المباعة", line: rep.data.comparison.cogs },
        { label: "مجمل الربح", line: rep.data.comparison.gross_profit, bold: true },
        { label: "تكاليف المشاريع", line: rep.data.comparison.project_costs },
        { label: "فروق التكلفة المعيارية", line: rep.data.comparison.standard_cost_variance },
        { label: "فروق المخزون", line: rep.data.comparison.stock_difference },
        { label: "مصروفات أخرى", line: rep.data.comparison.other_expenses },
        { label: "صافي الربح", line: rep.data.comparison.net_income, bold: true },
      ]
    : [];
  return (
    <div>
      <PageHeader
        title="قائمة الدخل — مقارنة"
        subtitle="الفترة الحالية مقابل نفس الفترة في سنة المقارنة"
      />
      <Card title="الفترة وسنة المقارنة">
        <div className="form-grid">
          <label className="field">
            <span>من</span>
            <DateInput value={dateFrom} onChange={setDateFrom} />
          </label>
          <label className="field">
            <span>إلى</span>
            <DateInput value={dateTo} onChange={setDateTo} />
          </label>
          <YearInput label="سنة المقارنة" value={compareYear} onChange={setCompareYear} />
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => setApplied({ from: dateFrom, to: dateTo, year: compareYear })}
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="النتيجة">
        <ReportToolbar
          path="/reports/income-statement/"
          query={`company=${companyId}&date_from=${applied.from}&date_to=${applied.to}&compare_year=${applied.year}`}
          disabled={!rep.data}
          onPrint={() => setShowPrint(true)}
        />
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !rep.data ? (
          <EmptyState title="لا توجد بيانات." />
        ) : (
          <>
            <p className="muted">
              الفترة: {fmtDateDMY(rep.data.date_from)} ← {fmtDateDMY(rep.data.date_to)} — تقارن بـ{" "}
              {fmtDateDMY(rep.data.prior_date_from)} ← {fmtDateDMY(rep.data.prior_date_to)}
            </p>
            <ComparisonTable rows={rows} />
          </>
        )}
      </Card>
      {showPrint && rep.data && (
        <PrintPreview
          docType="income_statement"
          title={`قائمة الدخل — ${fmtPeriodArLong(rep.data.date_from, rep.data.date_to)} (مقارنة ${rep.data.compare_year})`}
          companyName={typeof user?.company === "object" ? user.company?.name : ""}
          onClose={() => setShowPrint(false)}
        >
          <ComparisonTable rows={rows} />
        </PrintPreview>
      )}
    </div>
  );
}

export function BalanceSheetComparisonPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const thisYear = new Date().getFullYear();
  const [asOf, setAsOf] = useState(today());
  const [compareYear, setCompareYear] = useState(thisYear - 1);
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState({ asOf: today(), year: thisYear - 1 });
  const rep = useLoad<BalanceSheetComparison>(
    () =>
      apiGet<BalanceSheetComparison>(
        `/reports/balance-sheet/?company=${companyId}&as_of=${applied.asOf}&compare_year=${applied.year}`,
      ),
    [companyId, applied.asOf, applied.year],
  );
  const rows = rep.data
    ? [
        { label: "الأصول", line: rep.data.comparison.assets },
        { label: "الخصوم", line: rep.data.comparison.liabilities },
        { label: "حقوق الملكية", line: rep.data.comparison.equity },
        { label: "صافي ربح الفترات", line: rep.data.comparison.net_income },
        { label: "إجمالي حقوق الملكية", line: rep.data.comparison.total_equity, bold: true },
        { label: "الفرق (يجب أن يكون صفرًا)", line: rep.data.comparison.difference },
      ]
    : [];
  return (
    <div>
      <PageHeader
        title="الميزانية العمومية — مقارنة"
        subtitle="في تاريخ محدد مقابل نفس التاريخ في سنة المقارنة"
      />
      <Card title="التاريخ وسنة المقارنة">
        <div className="form-grid">
          <label className="field">
            <span>في تاريخ</span>
            <DateInput value={asOf} onChange={setAsOf} />
          </label>
          <YearInput label="سنة المقارنة" value={compareYear} onChange={setCompareYear} />
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => setApplied({ asOf, year: compareYear })}
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="النتيجة">
        <ReportToolbar
          path="/reports/balance-sheet/"
          query={`company=${companyId}&as_of=${applied.asOf}&compare_year=${applied.year}`}
          disabled={!rep.data}
          onPrint={() => setShowPrint(true)}
        />
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !rep.data ? (
          <EmptyState title="لا توجد بيانات." />
        ) : (
          <>
            {!rep.data.current.balanced && (
              <ErrorBox message={`الميزانية الحالية غير متوازنة — الفرق ${fmtMoney(rep.data.current.difference)}`} />
            )}
            {!rep.data.prior.balanced && (
              <ErrorBox message={`ميزانية سنة المقارنة غير متوازنة — الفرق ${fmtMoney(rep.data.prior.difference)}`} />
            )}
            {rep.data.current.balanced && rep.data.prior.balanced && (
              <div className="success-box">الميزانيتان متوازنتان.</div>
            )}
            {(rep.data.current.estimated_class_count ?? 0) > 0 && (
              <div className="alert alert-warning">
                فيه {rep.data.current.estimated_class_count} حساب تصنيفه (متداول/غير متداول) مستنتج من اسمه ومحتاج تأكيدك —
                الأرقام محسوبة على تصنيفه الحالي. راجعها من <Link to="/accounting/accounts">دليل الحسابات</Link>:
                <ul className="mb-0 mt-1">
                  {rep.data.current.estimated_class_accounts?.map((a) => (
                    <li key={a.code}>
                      <strong>{a.code}</strong> — {a.name_ar}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <p className="muted">
              في تاريخ: {fmtDateDMY(rep.data.as_of)} — تقارن بـ {fmtDateDMY(rep.data.prior_as_of)}
            </p>
            <ComparisonTable rows={rows} />
          </>
        )}
      </Card>
      {showPrint && rep.data && (
        <PrintPreview
          docType="balance_sheet"
          title={`الميزانية العمومية — في ${fmtDateArLong(rep.data.as_of)} (مقارنة ${rep.data.compare_year})`}
          companyName={typeof user?.company === "object" ? user.company?.name : ""}
          onClose={() => setShowPrint(false)}
        >
          <ComparisonTable rows={rows} />
        </PrintPreview>
      )}
    </div>
  );
}
