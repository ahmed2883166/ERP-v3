// جدول المقارنة (الحالي / السابق / الفرق / التغير %) — كان داخل
// pages/reports/Statements.tsx مع صفحتين غير موصولتين بأي Route؛ نُقل هنا
// وبقيت صفحة واحدة لكل قائمة (Reports.tsx)، فلا تنفيذين لنفس الشاشة.
import { fmtMoney } from "../../api";
import { fmtPct as fmtPctShared } from "./format";

export interface ComparisonLine {
  current: string;
  prior: string;
  variance: string;
  change_pct: string | null;
}

interface IncomeStatementData {
  revenue: string;
  activity_revenue?: string;
  other_revenue?: string;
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
