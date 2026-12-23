// جدول المقارنة (الحالي / السابق / الفرق / التغير %) — كان داخل
// pages/reports/Statements.tsx مع صفحتين غير موصولتين بأي Route؛ نُقل هنا
// وبقيت صفحة واحدة لكل قائمة (Reports.tsx)، فلا تنفيذين لنفس الشاشة.
import { fmtMoney } from "../../api";
import { DataTable, type DataTableColumn } from "../../components/ui";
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

type ComparisonRow = { label: string; line: ComparisonLine; bold?: boolean };

export function ComparisonTable({
  rows,
  showPriorColumns = false,
}: {
  rows: ComparisonRow[];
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
  // نفس أعمدة المقارنة وبنفس الترتيب، عبر الجدول الموحّد DataTable.
  const columns: DataTableColumn<ComparisonRow>[] = [
    {
      key: "label",
      header: "البند",
      text: true,
      render: (r) => (r.bold ? <strong>{r.label}</strong> : r.label),
    },
    {
      key: "current",
      header: "الحالي",
      numeric: true,
      render: (r) =>
        r.bold ? <strong>{fmtMoney(r.line.current)}</strong> : fmtMoney(r.line.current),
    },
    ...(priorEmpty
      ? []
      : [
          {
            key: "prior",
            header: "السابق",
            numeric: true,
            render: (r: ComparisonRow) => fmtMoney(r.line.prior),
          },
        ]),
    ...(varianceEmpty
      ? []
      : [
          {
            key: "variance",
            header: "الفرق",
            numeric: true,
            render: (r: ComparisonRow) => fmtMoney(r.line.variance),
          },
        ]),
    ...(changeEmpty
      ? []
      : [
          {
            key: "change_pct",
            header: "التغير %",
            numeric: true,
            render: (r: ComparisonRow) => fmtPct(r.line.change_pct),
          },
        ]),
  ];
  return (
    <div>
      {priorEmpty && (
        <p className="muted">
          لا توجد بيانات لسنة المقارنة — أعمدة «السابق» و«الفرق» و«التغير» تظهر
          تلقائيًا عند توفرها.
        </p>
      )}
      <DataTable columns={columns} rows={rows} rowKey={(r) => r.label} searchable={false} />
    </div>
  );
}
