// Commercial reports (read-only, reports:view). Seven pages sharing one
// filter shell: date range (default current month) or as-of date.
import { Fragment, useState, type ReactElement } from "react";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  type ApAging,
  type ArAging,
  type BalanceSheet,
  type BalanceSheetLine,
  type BalanceSheetSection,
  type IncomeStatement,
  type SalesByCustomerRow,
  type SalesByPeriodRow,
  type SalesByProductRow,
  type StockReportRow,
} from "../api";
import { useAuth } from "../auth";
import {
  ComparisonTable,
  type BalanceSheetComparison,
  type IncomeStatementComparison,
} from "./reports/ComparisonTable";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { PrintPreview } from "../components/PrintPreview";
import { monthStart, today } from "./commercial";
import type { ReactNode } from "react";
import { ReportToolbar } from "../components/ReportToolbar";
import { ReportEmpty } from "../components/ReportEmpty";
import { ReportPrint } from "../components/ReportPrint";
import { fmtPeriodArLong } from "../datesAr";
import { fmtDateDMY } from "../dates";
import { PrintOptionsBar, usePrintOptions, type PrintOptions } from "../components/printOptions";
import { DateInput } from "../components/DateInput";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { fmtPct } from "./reports/format";

function ReportShell({
  title,
  subtitle,
  children,
  filters,
  exportUrl,
  exportBranch,
  onPrint,
  printDisabled = false,
}: {
  title: string;
  subtitle: string;
  children: ReactNode;
  filters: ReactNode;
  /** مسار التقرير مع فلاتر الشاشة المطبَّقة — لأزرار التصدير. */
  exportUrl: string;
  exportBranch?: string;
  /** زر الطباعة/PDF — يظهر في التولبار الموحّد فوق النتيجة. */
  onPrint?: () => void;
  printDisabled?: boolean;
}) {
  const [exportPath, exportQuery] = exportUrl.split("?");
  return (
    <div>
      <PageHeader title={title} subtitle={subtitle} />
      <Card title="الفترة">
        <div className="form-grid-inline">{filters}</div>
      </Card>
      <Card title="النتيجة">
        <ReportToolbar
          path={exportPath}
          query={exportQuery ?? ""}
          branch={exportBranch}
          onPrint={onPrint}
          disabled={printDisabled}
        />
        {children}
      </Card>
    </div>
  );
}

function useReport<T>(
  path: string,
  deps: unknown[],
  opts?: { branch?: string | null },
) {
  // eslint-disable-next-line react-hooks/rules-of-hooks
  return useLoad<T>(() => apiGet<T>(path, opts), deps);
}

function PeriodFilters({
  dateFrom,
  dateTo,
  setDateFrom,
  setDateTo,
  onApply,
  compareYear,
  setCompareYear,
}: {
  dateFrom: string;
  dateTo: string;
  setDateFrom: (v: string) => void;
  setDateTo: (v: string) => void;
  onApply: () => void;
  /** سنة المقارنة الاختيارية: فارغة = بلا مقارنة. */
  compareYear?: string;
  setCompareYear?: (v: string) => void;
}) {
  const reversed = Boolean(dateFrom && dateTo && dateFrom > dateTo);
  const badYear = Boolean(
    compareYear && (!/^\d{4}$/.test(compareYear.trim()) || Number(compareYear) < 1900 || Number(compareYear) > 2100),
  );
  return (
    <div className="form-grid-inline">
      <label className="field">
        <span>من</span>
        <DateInput value={dateFrom} onChange={setDateFrom} />
      </label>
      <label className="field">
        <span>إلى</span>
        <DateInput value={dateTo} onChange={setDateTo} />
      </label>
      {setCompareYear && (
        <label className="field">
          <span>سنة مقارنة (اختياري)</span>
          <input
            type="number"
            min={1900}
            max={2100}
            placeholder="بلا مقارنة"
            value={compareYear ?? ""}
            onChange={(e) => setCompareYear(e.target.value)}
          />
        </label>
      )}
      <div className="form-actions">
        <Button variant="primary" type="button" onClick={onApply} disabled={reversed || badYear}>
          عرض
        </Button>
      </div>
      {reversed && (
        <span className="error-box" role="alert">
          الفترة معكوسة: تاريخ البداية بعد تاريخ النهاية.
        </span>
      )}
      {badYear && (
        <span className="error-box" role="alert">
          سنة المقارنة يجب أن تكون بين 1900 و2100.
        </span>
      )}
    </div>
  );
}

function usePeriod() {
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [compareYear, setCompareYear] = useState("");
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });
  const [appliedYear, setAppliedYear] = useState("");
  return {
    dateFrom,
    dateTo,
    setDateFrom,
    setDateTo,
    compareYear,
    setCompareYear,
    applied,
    appliedYear,
    apply: () => {
      setApplied({ from: dateFrom, to: dateTo });
      setAppliedYear(compareYear.trim());
    },
  };
}

function MoneyRow({ label, value, bold }: { label: string; value: number; bold?: boolean }) {
  return (
    <tr>
      <td>{label}</td>
      <td className="num col-pin-end">{bold ? <strong>{fmtMoney(value)}</strong> : fmtMoney(value)}</td>
    </tr>
  );
}

export function IncomeStatementPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const p = usePeriod();
  const [showPrint, setShowPrint] = useState(false);
  const { options: printOptions, setOptions: setPrintOptions, saveDefault: savePrintDefault } = usePrintOptions(
    "income_statement",
    user?.id,
  );
  // سنة المقارنة اختيارية: حين تُملأ يرجع الخادم أعمدة السابق والفرق والتغير.
  const yearQuery = p.appliedYear ? `&compare_year=${p.appliedYear}` : "";
  const rep = useReport<IncomeStatement | IncomeStatementComparison>(
    `/reports/income-statement/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}${yearQuery}`,
    [companyId, p.applied.from, p.applied.to, p.appliedYear],
  );
  const cmp = rep.data && "comparison" in rep.data ? rep.data : null;
  const cmpRows = cmp
    ? [
        { label: "إيرادات النشاط", line: cmp.comparison.activity_revenue ?? cmp.comparison.revenue },
        { label: "تكلفة البضاعة المباعة", line: cmp.comparison.cogs },
        { label: "تكاليف المشاريع", line: cmp.comparison.project_costs },
        { label: "مجمل ربح النشاط", line: cmp.comparison.gross_profit, bold: true },
        ...(cmp.comparison.other_revenue
          ? [{ label: "إيرادات أخرى", line: cmp.comparison.other_revenue }]
          : []),
        { label: "فروق التكلفة المعيارية", line: cmp.comparison.standard_cost_variance },
        { label: "فروق المخزون", line: cmp.comparison.stock_difference },
        { label: "مصروفات أخرى", line: cmp.comparison.other_expenses },
        { label: "صافي الربح", line: cmp.comparison.net_income, bold: true },
      ]
    : [];
  const single = cmp ? null : (rep.data as IncomeStatement | null);
  return (
    <>
    <ReportShell
      onPrint={() => setShowPrint(true)}
      printDisabled={!rep.data}
      title="قائمة الدخل"
      exportUrl={`/reports/income-statement/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}${yearQuery}`}
      subtitle="إيرادات − تكلفة البضاعة − مصروفات = صافي الربح"
      filters={
        <PeriodFilters
          dateFrom={p.dateFrom}
          dateTo={p.dateTo}
          setDateFrom={p.setDateFrom}
          setDateTo={p.setDateTo}
          onApply={p.apply}
          compareYear={p.compareYear}
          setCompareYear={p.setCompareYear}
        />
      }
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : cmp ? (
        <ComparisonTable rows={cmpRows} showPriorColumns />
      ) : !single ? (
        <EmptyState title="لا توجد بيانات." />
      ) : (
        <div className="table-wrap">
          <table className="table table--statement">
            <tbody>
              <MoneyRow label="إيرادات النشاط" value={single.activity_revenue ?? single.revenue} />
              <MoneyRow label="تكلفة البضاعة المباعة" value={single.cogs} />
              {/* تكاليف المشاريع داخل مجمل الربح (تقابل إيراد المقاولات):
                  صفها قبل المجمل حتى تجمع الصفوف إلى الصافي المعروض. */}
              <MoneyRow label="تكاليف المشاريع" value={single.project_costs} />
              <MoneyRow label="مجمل ربح النشاط" value={single.gross_profit} bold />
              <MoneyRow label="إيرادات أخرى" value={single.other_revenue ?? 0} />
              <MoneyRow label="فروق التكلفة المعيارية" value={single.standard_cost_variance} />
              <MoneyRow label="فروق المخزون" value={single.stock_difference} />
              <MoneyRow label="مصروفات أخرى" value={single.other_expenses} />
              <MoneyRow label="صافي الربح" value={single.net_income} bold />
            </tbody>
          </table>
        </div>
      )}
    </ReportShell>
    {showPrint && (cmp ? (
      <ReportPrint
        docType="income_statement"
        title="قائمة الدخل"
        period={fmtPeriodArLong(p.applied.from, p.applied.to)}
        sections={[
          {
            columns: ["البند", "الحالي", "السابق", "الفرق", "التغير %"],
            numericFrom: 1,
            rows: cmpRows.map((r) => [
              r.label,
              fmtMoney(r.line.current),
              fmtMoney(r.line.prior),
              fmtMoney(r.line.variance),
              r.line.change_pct == null ? "—" : fmtPct(r.line.change_pct),
            ]),
          },
        ]}
        onClose={() => setShowPrint(false)}
      />
    ) : single ? (
      // بلا سنة مقارنة: الورقة تعرض بنود القائمة سطرًا لكل حساب (مدين/
      // دائن/رصيد) تحت بنودها، ثم مجمل الربح وصافي الربح.
      single.sections && single.sections.length > 0 ? (
        <PrintPreview
          docType="income_statement"
          title="قائمة الدخل"
          showSignatures={printOptions.signatures}
          optionsBar={
            <PrintOptionsBar
              options={printOptions}
              onChange={setPrintOptions}
              onSaveDefault={savePrintDefault}
            />
          }
          meta={[
            { label: "الفترة", value: `${fmtDateDMY(p.applied.from)} ← ${fmtDateDMY(p.applied.to)}` },
          ]}
          onClose={() => setShowPrint(false)}
        >
          <LineSectionsPaper
            options={printOptions}
            sections={single.sections}
            footer={[
              { label: "مجمل الربح", value: fmtMoney(single.gross_profit) },
              { label: "صافي الربح", value: fmtMoney(single.net_income) },
            ]}
          />
        </PrintPreview>
      ) : (
        <ReportPrint
          docType="income_statement"
          title="قائمة الدخل"
          period={fmtPeriodArLong(p.applied.from, p.applied.to)}
          sections={[
            {
              columns: ["البند", "القيمة"],
              numericFrom: 1,
              rows: [
                ["إيرادات النشاط", fmtMoney(single.activity_revenue ?? single.revenue)],
                ["تكلفة البضاعة المباعة", fmtMoney(single.cogs)],
                ["تكاليف المشاريع", fmtMoney(single.project_costs)],
                ["مجمل ربح النشاط", fmtMoney(single.gross_profit)],
                ["إيرادات أخرى", fmtMoney(single.other_revenue ?? 0)],
                ["فروق التكلفة المعيارية", fmtMoney(single.standard_cost_variance)],
                ["فروق المخزون", fmtMoney(single.stock_difference)],
                ["مصروفات أخرى", fmtMoney(single.other_expenses)],
              ],
              totalRow: ["صافي الربح", fmtMoney(single.net_income)],
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )
    ) : null)}
    </>
  );
}

/** ورقة بنود موحّدة: كل حساب بسطر (مدين/دائن/رصيد) تحت بنده، وإجمالي
 *  كل بند، ثم إجماليات القائمة في الآخر — تُستخدم في الدخل والميزانية. */
function LineSectionsPaper({
  sections,
  footer,
  options = { detail: "lines_codes", columns: "debit_credit", showZeros: false, signatures: true },
}: {
  sections: BalanceSheetSection[];
  footer?: { label: string; value: string }[];
  options?: PrintOptions;
}) {
  const colSpan = options.columns === "balance" ? 2 : 4;
  return (
    <table className="table dense">
      <thead>
        <tr>
          <th>البيان</th>
          {options.columns === "debit_credit" && (
            <>
              <th className="num">مدين</th>
              <th className="num">دائن</th>
            </>
          )}
          <th className="num">الرصيد</th>
        </tr>
      </thead>
      <tbody>
        {sections.map((section) => {
          const lines = options.showZeros ? section.lines : section.lines.filter((line) => !line.is_zero);
          if (options.detail !== "totals" && lines.length === 0 && Number(section.total) === 0) return null;
          return (
            <Fragment key={section.key}>
              <tr className="print-bs-group">
                <td colSpan={colSpan}>{section.label}</td>
              </tr>
              {options.detail !== "totals" &&
                lines.map((line) => (
                  <tr key={`${section.key}-${line.code}`}>
                    <td style={{ paddingRight: `${(line.level ?? 0) * 12}px` }}>
                      {options.detail === "lines_codes" ? `${line.code} — ${line.name}` : line.name}
                    </td>
                    {options.columns === "debit_credit" && (
                      <>
                        <td className="num">{fmtMoney(line.debit)}</td>
                        <td className="num">{fmtMoney(line.credit)}</td>
                      </>
                    )}
                    <td className="num">{fmtMoney(line.balance)}</td>
                  </tr>
                ))}
              <tr className="print-bs-total">
                <td>إجمالي {section.label}</td>
                <td colSpan={colSpan - 1} />
                <td className="num">{fmtMoney(section.total)}</td>
              </tr>
            </Fragment>
          );
        })}
      </tbody>
      {footer && footer.length > 0 && (
        <tfoot>
          {footer.map((row) => (
            <tr key={row.label}>
              <td>
                <strong>{row.label}</strong>
              </td>
              <td colSpan={colSpan - 1} />
              <td className="num">
                <strong>{row.value}</strong>
              </td>
            </tr>
          ))}
        </tfoot>
      )}
    </table>
  );
}

/** ورقة الميزانية المطبوعة: عمودان — الأصول | الخصوم وحقوق الملكية.
 *  البنود من شجرة الحسابات: كل حساب بسطر بمستواه، والمجموعة بإجماليها
 *  قبل المجمعات ثم المجمعات ثم صافي المجموعة، والإجماليان في الآخر. */
export function BalanceSheetPaper({
  data,
  options = { detail: "lines_codes", columns: "debit_credit", showZeros: false, signatures: true },
}: {
  data: BalanceSheet;
  options?: PrintOptions;
}) {
  const sections = data.sections ?? [];
  // المجموعات من تصنيف الشجرة: غير المصنّف له قسمه فلا يضيع رقم.
  const assetKeys = ["current_assets", "non_current_assets", "assets", "unclassified_assets"];
  const liabilityKeys = [
    "current_liabilities",
    "non_current_liabilities",
    "liabilities",
    "unclassified_liabilities",
  ];
  const visible = (lines: BalanceSheetLine[]) =>
    options.showZeros ? lines : lines.filter((line) => !line.is_zero);
  const assetSections = sections.filter((section) => assetKeys.includes(section.key));
  const liabilitySections = sections.filter((section) => liabilityKeys.includes(section.key));
  const equitySection = sections.find((section) => section.key === "equity");
  const totalLiabilitiesAndEquity = Number(data.liabilities) + Number(data.total_equity);
  const colSpan = options.columns === "balance" ? 2 : 4;
  const groupRow = (label: string, key: string) => (
    <tr className="print-bs-group" key={key}>
      <td colSpan={colSpan}>{label}</td>
    </tr>
  );
  const lineRows = (lines: BalanceSheetLine[]) =>
    lines.map((line) => (
      <tr key={line.code}>
        <td style={{ paddingRight: `${(line.level ?? 0) * 12}px` }}>
          {options.detail === "lines_codes" ? `${line.code} — ${line.name}` : line.name}
        </td>
        {options.columns === "debit_credit" && (
          <>
            <td className="num">{fmtMoney(line.debit)}</td>
            <td className="num">{fmtMoney(line.credit)}</td>
          </>
        )}
        <td className="num">{fmtMoney(line.balance)}</td>
      </tr>
    ));
  const subtotalRow = (label: string, value: string, key: string) => (
    <tr className="print-bs-total" key={key}>
      <td>{label}</td>
      <td colSpan={colSpan - 1} />
      <td className="num">{fmtMoney(value)}</td>
    </tr>
  );
  // سطور المجموعة بترتيب أحمد: كل أصل، تحته مجمعه بالسالب، تحته صافي
  // الأصل؛ والمجمع لا يُطبع مرتين (يُتخطى حين يُطبع تحت أصله).
  const orderedRows = (lines: BalanceSheetLine[]) => {
    const byCode = new Map(lines.map((line) => [line.code, line]));
    const rendered = new Set<string>();
    const rows: ReactElement[] = [];
    for (const line of lines) {
      if (rendered.has(line.code) || line.contra_of) continue;
      rows.push(...lineRows([line]));
      rendered.add(line.code);
      const contras = (line.contra_codes ?? [])
        .map((code) => byCode.get(code))
        .filter((contra): contra is BalanceSheetLine => Boolean(contra));
      let net = Number(line.balance);
      for (const contra of contras) {
        rows.push(
          ...lineRows([{ ...contra, level: (line.level ?? 0) + 1 }]),
        );
        rendered.add(contra.code);
        net += Number(contra.balance);
      }
      if (contras.length > 0) {
        rows.push(subtotalRow(`صافي ${line.name}`, String(net), `asset-net-${line.code}`));
      }
    }
    // مجمعات بلا أصل مربوط داخل نفس المجموعة تبقى سطورًا مستقلة.
    for (const line of lines) {
      if (!rendered.has(line.code)) rows.push(...lineRows([line]));
    }
    return rows;
  };
  const sectionBlock = (section: BalanceSheetSection) => {
    const lines = visible(section.lines);
    // مجموعة كل سطورها صفرية ومخفية لا تُطبع كعنوان بإجمالي صفر.
    if (options.detail !== "totals" && lines.length === 0 && Number(section.total) === 0) return null;
    const hasContra = Number(section.contra_total ?? 0) !== 0;
    return (
      <Fragment key={section.key}>
        {groupRow(section.label, `group-${section.key}`)}
        {options.detail !== "totals" && orderedRows(lines)}
        {hasContra
          ? subtotalRow(`صافي ${section.label}`, section.net_total ?? section.total, `net-${section.key}`)
          : subtotalRow(`إجمالي ${section.label}`, section.total, `total-${section.key}`)}
      </Fragment>
    );
  };
  const headRow = (
    <thead>
      <tr>
        <th>البيان</th>
        {options.columns === "debit_credit" && (
          <>
            <th className="num">مدين</th>
            <th className="num">دائن</th>
          </>
        )}
        <th className="num">الرصيد</th>
      </tr>
    </thead>
  );
  return (
    <div>
      <div className="print-bs-grid">
        <table>
          {headRow}
          <tbody>
            {assetSections.map(sectionBlock)}
            {subtotalRow("إجمالي الأصول", String(data.assets), "assets-total")}
          </tbody>
        </table>
        <table>
          {headRow}
          <tbody>
            {liabilitySections.map(sectionBlock)}
            {subtotalRow("إجمالي الخصوم", String(data.liabilities), "liabilities-total")}
            {groupRow("حقوق الملكية", "group-equity")}
            {options.detail !== "totals" && equitySection && lineRows(visible(equitySection.lines))}
            {Number(data.net_income) !== 0 &&
              subtotalRow("صافي ربح الفترات", String(data.net_income), "net-income")}
            {subtotalRow("إجمالي حقوق الملكية", String(data.total_equity), "equity-total")}
            {subtotalRow("إجمالي الخصوم وحقوق الملكية", String(totalLiabilitiesAndEquity), "total-both")}
          </tbody>
        </table>
      </div>
      <p className="print-bs-equal">
        إجمالي الأصول {fmtMoney(data.assets)} = إجمالي الخصوم وحقوق الملكية{" "}
        {fmtMoney(totalLiabilitiesAndEquity)} — الفرق {fmtMoney(data.difference)}
      </p>
    </div>
  );
}

export function BalanceSheetPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [asOf, setAsOf] = useState(today());
  const [applied, setApplied] = useState(today());
  const [compareYear, setCompareYear] = useState("");
  const [appliedYear, setAppliedYear] = useState("");
  const [showPrint, setShowPrint] = useState(false);
  // فلتر الفرع: الورقة تمشي على فلتر الشاشة («كل الفروع» لو مفيش اختيار).
  const [branchId, setBranchId] = useState("");
  const [appliedBranch, setAppliedBranch] = useState("");
  const branches = useLoad(
    () => apiGet<{ id: number; name: string }[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  const { options, setOptions, saveDefault } = usePrintOptions("balance_sheet", user?.id);
  const yearQuery = appliedYear ? `&compare_year=${appliedYear}` : "";
  const branchQuery = appliedBranch ? `&branch=${appliedBranch}` : "";
  const branchName =
    (branches.data ?? []).find((branch) => String(branch.id) === appliedBranch)?.name ?? "كل الفروع";
  const rep = useReport<BalanceSheet | BalanceSheetComparison>(
    `/reports/balance-sheet/?company=${companyId}&as_of=${applied}${yearQuery}${branchQuery}`,
    [companyId, applied, appliedYear, appliedBranch],
  );
  const cmp = rep.data && "comparison" in rep.data ? rep.data : null;
  const single = cmp ? null : (rep.data as BalanceSheet | null);
  const cmpRows = cmp
    ? [
        { label: "الأصول", line: cmp.comparison.assets },
        { label: "الخصوم", line: cmp.comparison.liabilities },
        { label: "حقوق الملكية", line: cmp.comparison.equity },
        { label: "صافي ربح الفترات", line: cmp.comparison.net_income },
        ...(cmp.comparison.year_result
          ? [{ label: "نتيجة السنة (مقفلة/فترة)", line: cmp.comparison.year_result }]
          : []),
        { label: "إجمالي حقوق الملكية", line: cmp.comparison.total_equity, bold: true },
        { label: "الفرق", line: cmp.comparison.difference },
      ]
    : [];
  return (
    <>
    <ReportShell
      title="الميزانية العمومية"
      onPrint={() => setShowPrint(true)}
      printDisabled={!rep.data}
      exportUrl={`/reports/balance-sheet/?company=${companyId}&as_of=${applied}${yearQuery}`}
      subtitle="الأصول = الخصوم + حقوق الملكية"
      filters={
        <div className="form-grid-inline">
          <label className="field">
            <span>في تاريخ</span>
            <DateInput value={asOf} onChange={setAsOf} />
          </label>
          <label className="field">
            <span>سنة مقارنة (اختياري)</span>
            <input
              type="number"
              min={1900}
              max={2100}
              placeholder="بلا مقارنة"
              value={compareYear}
              onChange={(e) => setCompareYear(e.target.value)}
            />
          </label>
          <label className="field">
            <span>الفرع</span>
            <select value={branchId} onChange={(e) => setBranchId(e.target.value)}>
              <option value="">كل الفروع</option>
              {(branches.data ?? []).map((branch) => (
                <option key={branch.id} value={branch.id}>
                  {branch.name}
                </option>
              ))}
            </select>
          </label>
          <div className="form-actions">
            <Button
              variant="primary"
              type="button"
              onClick={() => {
                setApplied(asOf);
                setAppliedYear(compareYear.trim());
                setAppliedBranch(branchId);
              }}
            >
              عرض
            </Button>
          </div>
        </div>
      }
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : cmp ? (
        <ComparisonTable rows={cmpRows} showPriorColumns />
      ) : !single ? (
        <EmptyState title="لا توجد بيانات." />
      ) : (
        <>
          {!single.balanced && (
            <ErrorBox message={`الميزانية غير متوازنة — الفرق ${fmtMoney(single.difference)}`} />
          )}
          {single.balanced && <div className="success-box">الميزانية متوازنة.</div>}
          <div className="table-wrap">
            <table className="table table--statement">
              <tbody>
                <MoneyRow label="الأصول" value={single.assets} />
                <MoneyRow label="الخصوم" value={single.liabilities} />
                <MoneyRow label="حقوق الملكية" value={single.equity} />
                <MoneyRow label="صافي ربح الفترات" value={single.net_income} />
                <MoneyRow label="إجمالي حقوق الملكية" value={single.total_equity} bold />
                <MoneyRow label="الفرق" value={single.difference} />
              </tbody>
            </table>
          </div>
        </>
      )}
    </ReportShell>
    {showPrint && single && (
      <PrintPreview
        docType="balance_sheet"
        paper="a4-landscape"
        title="الميزانية العمومية"
        branchName={branchName}
        showSignatures={options.signatures}
        optionsBar={<PrintOptionsBar options={options} onChange={setOptions} onSaveDefault={saveDefault} />}
        meta={[
          { label: "في تاريخ", value: fmtDateDMY(applied) },
          {
            label: "حالة الميزانية",
            value: single.balanced ? "متوازنة" : `غير متوازنة — الفرق ${fmtMoney(single.difference)}`,
          },
        ]}
        onClose={() => setShowPrint(false)}
      >
        <BalanceSheetPaper data={single} options={options} />
      </PrintPreview>
    )}
    </>
  );
}

interface EquityMovements {
  period_profit: number;
  profit_closing: number;
  capital_movements: number;
  revaluation_movements: number;
  other_movements: number;
}

interface EquityComponent {
  key: string;
  label: string;
  codes: string[];
  opening: number;
  movements: EquityMovements;
  movement_total: number;
  closing: number;
}

interface EquityStatement {
  components: EquityComponent[];
  totals: {
    opening: number;
    movements: EquityMovements;
    movement_total: number;
    closing: number;
  };
  total_equity: number;
  balance_sheet_total_equity: number;
  check_difference: number;
}

export function EquityStatementPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const p = usePeriod();
  const rep = useReport<EquityStatement>(
    `/reports/equity-statement/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}`,
    [companyId, p.applied.from, p.applied.to],
  );
  const [showPrint, setShowPrint] = useState(false);
  const { options: equityOptions, setOptions: setEquityOptions, saveDefault: saveEquityDefault } = usePrintOptions(
    "equity_statement",
    user?.id,
  );
  const movementCells = (m: EquityMovements) => (
    <>
      <td className="num">{fmtMoney(m.period_profit)}</td>
      <td className="num">{fmtMoney(m.profit_closing)}</td>
      <td className="num">{fmtMoney(m.capital_movements)}</td>
      <td className="num">{fmtMoney(m.revaluation_movements)}</td>
      <td className="num">{fmtMoney(m.other_movements)}</td>
    </>
  );
  return (
    <>
    <ReportShell
      title="قائمة التغيرات في حقوق الملكية"
      onPrint={() => setShowPrint(true)}
      printDisabled={!rep.data}
      exportUrl={`/reports/equity-statement/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}`}
      subtitle="رصيد أول الفترة + حركات الفترة = رصيد آخر الفترة لكل مكوّن"
      filters={<PeriodFilters dateFrom={p.dateFrom} dateTo={p.dateTo} setDateFrom={p.setDateFrom} setDateTo={p.setDateTo} onApply={p.apply} />}
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : !rep.data ? (
        <EmptyState title="لا توجد بيانات." />
      ) : (
        <>
          {Number(rep.data.check_difference) !== 0 ? (
            <ErrorBox
              message={`إجمالي حقوق الملكية لا يطابق الميزانية — الفرق ${fmtMoney(rep.data.check_difference)}`}
            />
          ) : (
            <div className="success-box">
              إجمالي آخر الفترة يطابق إجمالي حقوق الملكية في الميزانية ({fmtMoney(rep.data.balance_sheet_total_equity)}).
            </div>
          )}
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>المكوّن</th>
                  <th>رصيد أول الفترة</th>
                  <th>صافي ربح الفترة</th>
                  <th>إقفال الربح في الأرباح المرحلة</th>
                  <th>حركات رأس المال</th>
                  <th>حركات إعادة التقييم</th>
                  <th>حركات أخرى</th>
                  <th>إجمالي الحركة</th>
                  <th>رصيد آخر الفترة</th>
                </tr>
              </thead>
              <tbody>
                {rep.data.components.map((c) => (
                  <tr key={c.key}>
                    <td>
                      {c.label}
                      {c.codes.length > 0 ? ` (${c.codes.join("، ")})` : ""}
                    </td>
                    <td className="num">{fmtMoney(c.opening)}</td>
                    {movementCells(c.movements)}
                    <td className="num">{fmtMoney(c.movement_total)}</td>
                    <td className="num"><strong>{fmtMoney(c.closing)}</strong></td>
                  </tr>
                ))}
                <tr>
                  <td><strong>الإجمالي</strong></td>
                  <td className="num"><strong>{fmtMoney(rep.data.totals.opening)}</strong></td>
                  {movementCells(rep.data.totals.movements)}
                  <td className="num"><strong>{fmtMoney(rep.data.totals.movement_total)}</strong></td>
                  <td className="num"><strong>{fmtMoney(rep.data.totals.closing)}</strong></td>
                </tr>
              </tbody>
            </table>
          </div>
        </>
      )}
    </ReportShell>
    {showPrint && rep.data && (
      <PrintPreview
        docType="equity_statement"
        paper="a4-landscape"
        title="قائمة التغيرات في حقوق الملكية"
        showSignatures={equityOptions.signatures}
        optionsBar={
          <PrintOptionsBar
            options={equityOptions}
            onChange={setEquityOptions}
            onSaveDefault={saveEquityDefault}
          />
        }
        meta={[
          { label: "الفترة", value: `${fmtDateDMY(p.applied.from)} ← ${fmtDateDMY(p.applied.to)}` },
        ]}
        onClose={() => setShowPrint(false)}
      >
        <table className="table dense">
          <thead>
            <tr>
              <th>المكوّن</th>
              <th className="num">رصيد أول الفترة</th>
              <th className="num">صافي ربح الفترة</th>
              <th className="num">إقفال الربح</th>
              <th className="num">حركات رأس المال</th>
              <th className="num">إعادة التقييم</th>
              <th className="num">حركات أخرى</th>
              <th className="num">إجمالي الحركة</th>
              <th className="num">رصيد آخر الفترة</th>
            </tr>
          </thead>
          <tbody>
            {rep.data.components.map((c) => (
              <tr key={c.key}>
                <td>
                  {c.label}
                  {c.codes.length > 0 ? ` (${c.codes.join("، ")})` : ""}
                </td>
                <td className="num">{fmtMoney(c.opening)}</td>
                <td className="num">{fmtMoney(c.movements.period_profit)}</td>
                <td className="num">{fmtMoney(c.movements.profit_closing)}</td>
                <td className="num">{fmtMoney(c.movements.capital_movements)}</td>
                <td className="num">{fmtMoney(c.movements.revaluation_movements)}</td>
                <td className="num">{fmtMoney(c.movements.other_movements)}</td>
                <td className="num">{fmtMoney(c.movement_total)}</td>
                <td className="num">{fmtMoney(c.closing)}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <td>
                <strong>الإجمالي</strong>
              </td>
              <td className="num">
                <strong>{fmtMoney(rep.data.totals.opening)}</strong>
              </td>
              <td className="num">
                <strong>{fmtMoney(rep.data.totals.movements.period_profit)}</strong>
              </td>
              <td className="num">
                <strong>{fmtMoney(rep.data.totals.movements.profit_closing)}</strong>
              </td>
              <td className="num">
                <strong>{fmtMoney(rep.data.totals.movements.capital_movements)}</strong>
              </td>
              <td className="num">
                <strong>{fmtMoney(rep.data.totals.movements.revaluation_movements)}</strong>
              </td>
              <td className="num">
                <strong>{fmtMoney(rep.data.totals.movements.other_movements)}</strong>
              </td>
              <td className="num">
                <strong>{fmtMoney(rep.data.totals.movement_total)}</strong>
              </td>
              <td className="num">
                <strong>{fmtMoney(rep.data.totals.closing)}</strong>
              </td>
            </tr>
          </tfoot>
        </table>
      </PrintPreview>
    )}
    </>
  );
}

export function ArAgingPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [asOf, setAsOf] = useState(today());
  const [applied, setApplied] = useState(today());
  const [showPrint, setShowPrint] = useState(false);
  const rep = useReport<ArAging>(
    `/reports/ar-aging/?company=${companyId}&as_of=${applied}`,
    [companyId, applied],
  );
  const companyName = typeof user?.company === "object" ? user.company?.name : "";
  return (
    <>
    <ReportShell
      title="أعمار الذمم المدينة"
      onPrint={() => setShowPrint(true)}
      printDisabled={!rep.data}
      exportUrl={`/reports/ar-aging/?company=${companyId}&as_of=${applied}`}
      subtitle="مستحقات العملاء حسب عمر الفاتورة"
      filters={
        <div className="form-grid-inline">
          <label className="field">
            <span>في تاريخ</span>
            <DateInput value={asOf} onChange={setAsOf} />
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => setApplied(asOf)}>
              عرض
            </Button>
          </div>
        </div>
      }
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : !rep.data ? (
        <EmptyState title="لا توجد بيانات." />
      ) : (
        <>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الشريحة</th><th className="col-pin-end">المبلغ</th>
                </tr>
              </thead>
              <tbody>
                <MoneyRow label="غير مستحقة بعد" value={rep.data.buckets.current} />
                <MoneyRow label="من 1 إلى 30 يومًا" value={rep.data.buckets["1_30"]} />
                <MoneyRow label="من 31 إلى 60 يومًا" value={rep.data.buckets["31_60"]} />
                <MoneyRow label="من 61 إلى 90 يومًا" value={rep.data.buckets["61_90"]} />
                <MoneyRow label="أكثر من 90 يومًا" value={rep.data.buckets.over_90} />
                <MoneyRow label="الإجمالي" value={rep.data.total} bold />
                <MoneyRow label="مقدمات/فائض سداد العملاء (مستندية)" value={rep.data.advances ?? 0} />
                <MoneyRow label="رصيد مقدمات العملاء في الدفتر (2140)" value={rep.data.ledger_advance_balance_2140 ?? 0} />
                <MoneyRow label="الصافي" value={rep.data.net_total ?? rep.data.total} bold />
              </tbody>
            </table>
          </div>
          <h3 className="sub-title">حسب العميل</h3>
          {(rep.data.customers ?? []).length === 0 ? (
            <EmptyState title="لا توجد مستحقات." />
          ) : (
            <div className="table-wrap">
              <table className="table sticky-first">
                <thead>
                  <tr>
                    <th>العميل</th><th>غير مستحقة</th><th>من 1 إلى 30</th><th>من 31 إلى 60</th><th>من 61 إلى 90</th><th>أكثر من 90</th><th>متأخر</th><th>مقدم/فائض</th><th>الإجمالي</th><th className="col-pin-end">الصافي</th>
                  </tr>
                </thead>
                <tbody>
                  {rep.data.customers.map((c, i) => (
                    <tr key={`${c.customer_name}-${i}`}>
                      <td>{c.customer_name}</td>
                      <td className="num">{fmtMoney(c.current)}</td>
                      <td className="num">{fmtMoney(c["1_30"])}</td>
                      <td className="num">{fmtMoney(c["31_60"])}</td>
                      <td className="num">{fmtMoney(c["61_90"])}</td>
                      <td className="num">{fmtMoney(c.over_90)}</td>
                      <td className="num">{fmtMoney(c.overdue ?? 0)}</td>
                      <td className="num">{fmtMoney(c.advances ?? 0)}</td>
                      <td className="num">{fmtMoney(c.total)}</td>
                      <td className="num col-pin-end"><strong>{fmtMoney(c.net_total ?? c.total)}</strong></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {rep.data.overdue != null && (
            <p className="muted">
              المتأخر عن تاريخ الاستحقاق: <strong>{fmtMoney(rep.data.overdue)}</strong>
            </p>
          )}
          {rep.data.branchless_opening_excluded && (
            <p className="muted" role="note">{rep.data.branchless_opening_excluded.note_ar}</p>
          )}
        </>
      )}
    </ReportShell>
    {showPrint && rep.data && (
      <PrintPreview
        docType="ar_aging"
        title={`أعمار الذمم المدينة — في ${applied}`}
        companyName={companyName}
        totals={[
          { label: "غير مستحقة بعد", value: fmtMoney(rep.data.buckets.current) },
          { label: "من 1 إلى 30 يومًا", value: fmtMoney(rep.data.buckets["1_30"]) },
          { label: "من 31 إلى 60 يومًا", value: fmtMoney(rep.data.buckets["31_60"]) },
          { label: "من 61 إلى 90 يومًا", value: fmtMoney(rep.data.buckets["61_90"]) },
          { label: "أكثر من 90 يومًا", value: fmtMoney(rep.data.buckets.over_90) },
          { label: "الإجمالي", value: fmtMoney(rep.data.total), strong: true },
        ]}
        onClose={() => setShowPrint(false)}
      >
        <table>
          <thead>
            <tr>
              <th>العميل</th><th>غير مستحقة</th><th>من 1 إلى 30</th><th>من 31 إلى 60</th><th>من 61 إلى 90</th><th>أكثر من 90</th><th>متأخر</th><th>الإجمالي</th>
            </tr>
          </thead>
          <tbody>
            {rep.data.customers.map((c, i) => (
              <tr key={`${c.customer_name}-${i}`}>
                <td>{c.customer_name}</td>
                <td className="num">{fmtMoney(c.current)}</td>
                      <td className="num">{fmtMoney(c["1_30"])}</td>
                <td className="num">{fmtMoney(c["31_60"])}</td>
                <td className="num">{fmtMoney(c["61_90"])}</td>
                <td className="num">{fmtMoney(c.over_90)}</td>
                <td className="num">{fmtMoney(c.overdue ?? 0)}</td>
                <td className="num"><strong>{fmtMoney(c.total)}</strong></td>
              </tr>
            ))}
          </tbody>
        </table>
      </PrintPreview>
    )}
    </>
  );
}


type MedicalAgingRow = {
  partner_id: number | string;
  partner_name: string;
  current: string;
  "1_30": string;
  "31_60": string;
  "61_90": string;
  over_90: string;
  total: string;
  overdue: string;
  advances?: string;
  net_total?: string;
};

type MedicalReceivablesAging = {
  as_of: string;
  buckets: { current: string; "1_30": string; "31_60": string; "61_90": string; over_90: string };
  total: string;
  patient_total: string;
  insurance_total: string;
  overdue: string;
  advances?: string;
  patient_advances?: string;
  insurance_advances?: string;
  net_total?: string;
  patients: MedicalAgingRow[];
  insurers: MedicalAgingRow[];
};

function MedicalAgingTable({ rows, label }: { rows: MedicalAgingRow[]; label: string }) {
  if (!rows || rows.length === 0) return <EmptyState title="لا توجد مستحقات." />;
  return (
    <div className="table-wrap">
      <table className="table sticky-first">
        <thead>
          <tr>
            <th>{label}</th><th>غير مستحقة</th><th>من 1 إلى 30 يومًا</th><th>من 31 إلى 60 يومًا</th><th>من 61 إلى 90 يومًا</th><th>أكثر من 90 يومًا</th><th>متأخر</th><th>فائض سداد</th><th>الإجمالي</th><th className="col-pin-end">الصافي</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={`${r.partner_name}-${i}`}>
              <td>{r.partner_name}</td>
              <td className="num">{fmtMoney(r.current)}</td>
              <td className="num">{fmtMoney(r["1_30"])}</td>
              <td className="num">{fmtMoney(r["31_60"])}</td>
              <td className="num">{fmtMoney(r["61_90"])}</td>
              <td className="num">{fmtMoney(r.over_90)}</td>
              <td className="num">{fmtMoney(r.overdue)}</td>
              <td className="num">{fmtMoney(r.advances ?? 0)}</td>
              <td className="num">{fmtMoney(r.total)}</td>
              <td className="num col-pin-end"><strong>{fmtMoney(r.net_total ?? r.total)}</strong></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function MedicalReceivablesAgingPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [asOf, setAsOf] = useState(today());
  const [applied, setApplied] = useState(today());
  const rep = useReport<MedicalReceivablesAging>(
    `/reports/medical-receivables-aging/?company=${companyId}&as_of=${applied}`,
    [companyId, applied],
  );
  return (
    <ReportShell
      title="أعمار ذمم المرضى والتأمين"
      subtitle="حصة المريض (1100) وحصة شركات التأمين (1120) حسب عمر الفاتورة"
      exportUrl={`/reports/medical-receivables-aging/?company=${companyId}&as_of=${applied}`}
      filters={
        <div className="form-grid-inline">
          <label className="field">
            <span>في تاريخ</span>
            <DateInput value={asOf} onChange={setAsOf} />
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => setApplied(asOf)}>
              عرض
            </Button>
          </div>
        </div>
      }
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : !rep.data ? (
        <EmptyState title="لا توجد بيانات." />
      ) : (
        <>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الشريحة</th><th className="col-pin-end">المبلغ</th>
                </tr>
              </thead>
              <tbody>
                <MoneyRow label="غير مستحقة بعد" value={Number(rep.data.buckets.current)} />
                <MoneyRow label="من 1 إلى 30 يومًا" value={Number(rep.data.buckets["1_30"])} />
                <MoneyRow label="من 31 إلى 60 يومًا" value={Number(rep.data.buckets["31_60"])} />
                <MoneyRow label="من 61 إلى 90 يومًا" value={Number(rep.data.buckets["61_90"])} />
                <MoneyRow label="أكثر من 90 يومًا" value={Number(rep.data.buckets.over_90)} />
                <MoneyRow label="الإجمالي" value={Number(rep.data.total)} bold />
                <MoneyRow label="منها: المرضى" value={Number(rep.data.patient_total)} />
                <MoneyRow label="منها: شركات التأمين" value={Number(rep.data.insurance_total)} />
                <MoneyRow label="فائض سداد" value={Number(rep.data.advances ?? 0)} />
                <MoneyRow label="الصافي" value={Number(rep.data.net_total ?? rep.data.total)} bold />
              </tbody>
            </table>
          </div>
          <h3 className="sub-title">حسب المريض</h3>
          <MedicalAgingTable rows={rep.data.patients} label="المريض" />
          <h3 className="sub-title">حسب شركة التأمين</h3>
          <MedicalAgingTable rows={rep.data.insurers} label="شركة التأمين" />
          <p className="muted">
            المتأخر عن تاريخ الفاتورة: <strong>{fmtMoney(rep.data.overdue)}</strong>
          </p>
        </>
      )}
    </ReportShell>
  );
}

export function ApAgingPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [asOf, setAsOf] = useState(today());
  const [applied, setApplied] = useState(today());
  const [showPrint, setShowPrint] = useState(false);
  const rep = useReport<ApAging>(
    `/reports/ap-aging/?company=${companyId}&as_of=${applied}`,
    [companyId, applied],
  );
  const companyName = typeof user?.company === "object" ? user.company?.name : "";
  return (
    <>
    <ReportShell
      title="أعمار الذمم الدائنة"
      onPrint={() => setShowPrint(true)}
      printDisabled={!rep.data}
      exportUrl={`/reports/ap-aging/?company=${companyId}&as_of=${applied}`}
      subtitle="مستحقات الموردين حسب عمر الفاتورة — مرآة أعمار الذمم المدينة"
      filters={
        <div className="form-grid-inline">
          <label className="field">
            <span>في تاريخ</span>
            <DateInput value={asOf} onChange={setAsOf} />
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => setApplied(asOf)}>
              عرض
            </Button>
          </div>
        </div>
      }
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : !rep.data ? (
        <EmptyState title="لا توجد بيانات." />
      ) : (
        <>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الشريحة</th><th className="col-pin-end">المبلغ</th>
                </tr>
              </thead>
              <tbody>
                <MoneyRow label="غير مستحقة بعد" value={rep.data.buckets.current} />
                <MoneyRow label="من 1 إلى 30 يومًا" value={rep.data.buckets["1_30"]} />
                <MoneyRow label="من 31 إلى 60 يومًا" value={rep.data.buckets["31_60"]} />
                <MoneyRow label="من 61 إلى 90 يومًا" value={rep.data.buckets["61_90"]} />
                <MoneyRow label="أكثر من 90 يومًا" value={rep.data.buckets.over_90} />
                <MoneyRow label="المتأخر عن الاستحقاق" value={rep.data.overdue} />
                <MoneyRow label="الإجمالي" value={rep.data.total} bold />
                <MoneyRow label="مقدمات/فائض سداد للموردين (مستندية)" value={rep.data.advances ?? 0} />
                <MoneyRow label="رصيد مقدمات الموردين في الدفتر (1190)" value={rep.data.ledger_advance_balance_1190 ?? 0} />
                <MoneyRow label="الصافي" value={rep.data.net_total ?? rep.data.total} bold />
              </tbody>
            </table>
          </div>
          <h3 className="sub-title">حسب المورد</h3>
          {(rep.data.suppliers ?? []).length === 0 ? (
            <EmptyState title="لا توجد مستحقات." />
          ) : (
            <div className="table-wrap">
              <table className="table sticky-first">
                <thead>
                  <tr>
                    <th>المورد</th><th>غير مستحقة</th><th>من 1 إلى 30</th><th>من 31 إلى 60</th><th>من 61 إلى 90</th><th>أكثر من 90</th><th>متأخر</th><th>مقدم/فائض</th><th>الإجمالي</th><th className="col-pin-end">الصافي</th>
                  </tr>
                </thead>
                <tbody>
                  {rep.data.suppliers.map((s, i) => (
                    <tr key={`${s.supplier_name}-${i}`}>
                      <td>{s.supplier_name}</td>
                      <td className="num">{fmtMoney(s.current)}</td>
                      <td className="num">{fmtMoney(s["1_30"])}</td>
                      <td className="num">{fmtMoney(s["31_60"])}</td>
                      <td className="num">{fmtMoney(s["61_90"])}</td>
                      <td className="num">{fmtMoney(s.over_90)}</td>
                      <td className="num">{fmtMoney(s.overdue ?? 0)}</td>
                      <td className="num">{fmtMoney(s.advances ?? 0)}</td>
                      <td className="num">{fmtMoney(s.total)}</td>
                      <td className="num col-pin-end"><strong>{fmtMoney(s.net_total ?? s.total)}</strong></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {rep.data.branchless_opening_excluded && (
            <p className="muted" role="note">{rep.data.branchless_opening_excluded.note_ar}</p>
          )}
        </>
      )}
    </ReportShell>
    {showPrint && rep.data && (
      <PrintPreview
        docType="ap_aging"
        title={`أعمار الذمم الدائنة — في ${applied}`}
        companyName={companyName}
        totals={[
          { label: "غير مستحقة بعد", value: fmtMoney(rep.data.buckets.current) },
          { label: "من 1 إلى 30 يومًا", value: fmtMoney(rep.data.buckets["1_30"]) },
          { label: "من 31 إلى 60 يومًا", value: fmtMoney(rep.data.buckets["31_60"]) },
          { label: "من 61 إلى 90 يومًا", value: fmtMoney(rep.data.buckets["61_90"]) },
          { label: "أكثر من 90 يومًا", value: fmtMoney(rep.data.buckets.over_90) },
          { label: "المتأخر عن الاستحقاق", value: fmtMoney(rep.data.overdue) },
          { label: "الإجمالي", value: fmtMoney(rep.data.total), strong: true },
        ]}
        onClose={() => setShowPrint(false)}
      >
        <table>
          <thead>
            <tr>
              <th>المورد</th><th>غير مستحقة</th><th>من 1 إلى 30</th><th>من 31 إلى 60</th><th>من 61 إلى 90</th><th>أكثر من 90</th><th>متأخر</th><th>الإجمالي</th>
            </tr>
          </thead>
          <tbody>
            {rep.data.suppliers.map((s, i) => (
              <tr key={`${s.supplier_name}-${i}`}>
                <td>{s.supplier_name}</td>
                <td className="num">{fmtMoney(s.current)}</td>
                      <td className="num">{fmtMoney(s["1_30"])}</td>
                <td className="num">{fmtMoney(s["31_60"])}</td>
                <td className="num">{fmtMoney(s["61_90"])}</td>
                <td className="num">{fmtMoney(s.over_90)}</td>
                <td className="num">{fmtMoney(s.overdue ?? 0)}</td>
                <td className="num"><strong>{fmtMoney(s.total)}</strong></td>
              </tr>
            ))}
          </tbody>
        </table>
      </PrintPreview>
    )}
    </>
  );
}

export function SalesByProductPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const p = usePeriod();
  const rep = useReport<{ rows: SalesByProductRow[]; total_revenue: number }>(
    `/reports/sales-by-product/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}`,
    [companyId, p.applied.from, p.applied.to],
  );
  return (
    <ReportShell
      title="المبيعات حسب المنتج"
      exportUrl={`/reports/sales-by-product/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}`}
      subtitle="الإيراد وتكلفة البضاعة ومجمل الربح لكل منتج"
      filters={<PeriodFilters dateFrom={p.dateFrom} dateTo={p.dateTo} setDateFrom={p.setDateFrom} setDateTo={p.setDateTo} onApply={p.apply} />}
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : (rep.data?.rows ?? []).length === 0 ? (
        <ReportEmpty from={p.applied.from} to={p.applied.to} />
      ) : (
        <>
          <div className="total-bar">
            إجمالي الإيراد: <strong>{fmtMoney(rep.data?.total_revenue ?? 0)}</strong>
          </div>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>المنتج</th><th>الكود</th><th>الكمية</th><th>الإيراد</th><th>التكلفة</th><th>مجمل الربح</th>
                </tr>
              </thead>
              <tbody>
                {(rep.data?.rows ?? []).map((r, i) => (
                  <tr key={`${r.product_name}-${i}`}>
                    <td>{r.product_name}</td>
                    <td>{r.sku ?? "—"}</td>
                    <td>{r.quantity}</td>
                    <td className="num">{fmtMoney(r.revenue)}</td>
                    <td className="num">{fmtMoney(r.cogs)}</td>
                    <td className="num">{fmtMoney(r.gross_profit)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </ReportShell>
  );
}

export function SalesByCustomerPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const p = usePeriod();
  const rep = useReport<{ rows: SalesByCustomerRow[]; total_net_sales: number }>(
    `/reports/sales-by-customer/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}`,
    [companyId, p.applied.from, p.applied.to],
  );
  return (
    <ReportShell
      title="المبيعات حسب العميل"
      exportUrl={`/reports/sales-by-customer/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}`}
      subtitle="مبيعات كل عميل مطروحًا منها المرتجعات"
      filters={<PeriodFilters dateFrom={p.dateFrom} dateTo={p.dateTo} setDateFrom={p.setDateFrom} setDateTo={p.setDateTo} onApply={p.apply} />}
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : (rep.data?.rows ?? []).length === 0 ? (
        <ReportEmpty from={p.applied.from} to={p.applied.to} />
      ) : (
        <>
          <div className="total-bar">
            إجمالي صافي المبيعات: <strong>{fmtMoney(rep.data?.total_net_sales ?? 0)}</strong>
          </div>
          <div className="table-wrap">
            <table className="table sticky-first">
              <thead>
                <tr>
                  <th>العميل</th><th className="num">عدد الفواتير</th><th className="num">المبيعات</th><th className="num">المرتجعات</th><th className="num">صافي المبيعات</th>
                </tr>
              </thead>
              <tbody>
                {(rep.data?.rows ?? []).map((r, i) => (
                  <tr key={`${r.customer_name}-${i}`}>
                    <td>{r.customer_name}</td>
                    <td className="num">{r.invoices_count}</td>
                    <td className="num">{fmtMoney(r.sales)}</td>
                    <td className="num">{fmtMoney(r.returns)}</td>
                    <td className="num"><strong>{fmtMoney(r.net_sales)}</strong></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </ReportShell>
  );
}

export function SalesByPeriodPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const p = usePeriod();
  const [group, setGroup] = useState("month");
  const [appliedGroup, setAppliedGroup] = useState("month");
  const rep = useReport<{ rows: SalesByPeriodRow[]; total: number }>(
    `/reports/sales-by-period/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}&group=${appliedGroup}`,
    [companyId, p.applied.from, p.applied.to, appliedGroup],
  );
  return (
    <ReportShell
      title="المبيعات حسب الفترة"
      exportUrl={`/reports/sales-by-period/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}&group=${appliedGroup}`}
      subtitle="إجمالي المبيعات مجمّعة بالشهر أو باليوم"
      filters={
        <div className="form-grid-inline">
          <label className="field">
            <span>من</span>
            <DateInput value={p.dateFrom} onChange={p.setDateFrom} />
          </label>
          <label className="field">
            <span>إلى</span>
            <DateInput value={p.dateTo} onChange={p.setDateTo} />
          </label>
          <label className="field">
            <span>تجميع كل</span>
            <select value={group} onChange={(e) => setGroup(e.target.value)}>
              <option value="month">شهري</option>
              <option value="day">يومي</option>
            </select>
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => { p.apply(); setAppliedGroup(group); }}>
              عرض
            </Button>
          </div>
        </div>
      }
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : (rep.data?.rows ?? []).length === 0 ? (
        <ReportEmpty from={p.applied.from} to={p.applied.to} />
      ) : (
        <>
          <div className="total-bar">
            الإجمالي: <strong>{fmtMoney(rep.data?.total ?? 0)}</strong>
          </div>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الفترة</th><th>عدد الفواتير</th><th>الإجمالي</th>
                </tr>
              </thead>
              <tbody>
                {(rep.data?.rows ?? []).map((r) => (
                  <tr key={r.period}>
                    <td>{r.period}</td>
                    <td>{r.count}</td>
                    <td className="num">{fmtMoney(r.total)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </ReportShell>
  );
}

export function StockReportPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [branch, setBranch] = useState("");
  const [appliedBranch, setAppliedBranch] = useState("");
  const [asOf, setAsOf] = useState(today());
  const [appliedAsOf, setAppliedAsOf] = useState(today());
  const branches = useLoad<{ id: number; name: string }[]>(
    () => apiGet<{ id: number; name: string }[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  const rep = useReport<{
    rows: StockReportRow[];
    total_value: number;
    slow_moving_count?: number;
    reorder_rows?: {
      product_id: number;
      product_name: string;
      sku?: string;
      branch_id: number;
      branch_name: string;
      branch_quantity: string;
      reorder_level: string;
      suggested_quantity: string;
      incoming_quantity: string | null;
      net_suggested_quantity: string | null;
    }[];
  }>(
    `/reports/stock/?company=${companyId}&as_of=${appliedAsOf}${appliedBranch ? `&branch=${appliedBranch}` : ""}`,
    [companyId, appliedBranch, appliedAsOf],
    // منتقي الفرع في التقرير كان بلا أثر: ترويسة X-Branch (الفرع النشط)
    // تغلب ?branch= في الخادم. نرسل اختيار الشاشة في الترويسة نفسها،
    // و«كل الفروع» تعني all.
    { branch: appliedBranch || "all" },
  );
  // عمود كل خلاياه «—» لا يحمل معلومة (مخزن غير مسند، حد إعادة طلب غير
  // مضبوط، منتج غير منخفض): نخفيه بدل صفوف شرطات بلا معنى.
  const stockRows = rep.data?.rows ?? [];
  const stockCols = {
    sku: stockRows.some((r) => Boolean(r.sku)),
    branch: stockRows.some((r) => Boolean(r.branch_name)),
    warehouse: stockRows.some((r) => Boolean(r.warehouse_name)),
    reorder: stockRows.some((r) => r.reorder_level != null),
    low: stockRows.some((r) => Boolean(r.low_stock)),
  };
  return (
    <ReportShell
      title="تقرير المخزون"
      exportUrl={`/reports/stock/?company=${companyId}&as_of=${appliedAsOf}${appliedBranch ? `&branch=${appliedBranch}` : ""}`}
      exportBranch={appliedBranch || "all"}
      subtitle="قيمة المخزون حسب المنتج والفرع والمخزن"
      filters={
        <div className="form-grid-inline">
          <label className="field">
            <span>الفرع</span>
            <select value={branch} onChange={(e) => setBranch(e.target.value)}>
              <option value="">— كل الفروع —</option>
              {(branches.data ?? []).map((b) => (
                <option key={b.id} value={String(b.id)}>{b.name}</option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>في تاريخ</span>
            <DateInput value={asOf} onChange={setAsOf} />
          </label>
          <div className="form-actions">
            <Button
              variant="primary"
              type="button"
              onClick={() => {
                setAppliedBranch(branch);
                setAppliedAsOf(asOf);
              }}
            >
              عرض
            </Button>
          </div>
        </div>
      }
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : (rep.data?.rows ?? []).length === 0 ? (
        <EmptyState title="لا توجد أرصدة مخزون." />
      ) : (
        <>
          <div className="total-bar">
            إجمالي قيمة المخزون: <strong>{rep.data?.total_value == null ? "— (تحتاج صلاحية عرض التكلفة)" : fmtMoney(rep.data.total_value)}</strong>
          </div>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>المنتج</th>
                  {stockCols.sku && <th>الكود</th>}
                  {stockCols.branch && <th>الفرع</th>}
                  {stockCols.warehouse && <th>المخزن</th>}
                  <th>كمية المخزن</th><th>إجمالي الفرع</th><th>التكلفة</th><th>القيمة</th>
                  {stockCols.reorder && <th>حد إعادة الطلب</th>}
                  {stockCols.low && <th>الحالة</th>}
                  <th>آخر حركة</th><th>الركود</th>
                </tr>
              </thead>
              <tbody>
                {(rep.data?.rows ?? []).map((r, i) => (
                  <tr key={`${r.product_id ?? r.product_name}-${r.branch_id ?? ""}-${r.warehouse_id ?? "none"}-${i}`}>
                    <td>{r.product_name}</td>
                    {stockCols.sku && <td>{r.sku ?? "—"}</td>}
                    {stockCols.branch && <td>{r.branch_name ?? "—"}</td>}
                    {stockCols.warehouse && (
                      <td>{r.warehouse_name ? `${r.warehouse_name}${r.warehouse_code ? ` (${r.warehouse_code})` : ""}` : "—"}</td>
                    )}
                    <td>{r.quantity}</td>
                    <td>{r.branch_quantity ?? r.quantity}</td>
                    <td className="num">{r.unit_cost == null ? "—" : fmtMoney(r.unit_cost)}</td>
                    <td className="num">{r.value == null ? "—" : fmtMoney(r.value)}</td>
                    {stockCols.reorder && <td>{r.reorder_level ?? "—"}</td>}
                    {stockCols.low && <td>{r.low_stock ? <span className="badge badge-off">منخفض</span> : "—"}</td>}
                    <td>{r.last_movement_date ?? "—"}</td>
                    <td>{r.slow_moving ? <span className="badge badge-off">راكد {r.days_since_last_movement} يومًا</span> : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {(rep.data?.reorder_rows ?? []).length > 0 && (
            <>
              <h3 className="sub-title">أصناف عند حد الطلب أو دونه (صف لكل صنف وفرع)</h3>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>المنتج</th><th>الفرع</th><th>رصيد الفرع</th><th>حد الطلب</th>
                      <th>الكمية المقترحة</th><th>الوارد بأوامر شراء</th><th>الصافي المقترح</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(rep.data?.reorder_rows ?? []).map((r) => (
                      <tr key={`${r.branch_id}-${r.product_id}`}>
                        <td>{r.product_name}{r.sku ? ` (${r.sku})` : ""}</td>
                        <td>{r.branch_name}</td>
                        <td className="num">{r.branch_quantity}</td>
                        <td className="num">{r.reorder_level}</td>
                        <td className="num">{r.suggested_quantity}</td>
                        <td className="num">{r.incoming_quantity ?? "—"}</td>
                        <td className="num"><strong>{r.net_suggested_quantity ?? "—"}</strong></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="muted">المقترح ما يرفع رصيد الفرع إلى حد الطلب، والصافي بعد خصم الوارد من أوامر شراء معتمدة أو جزئية الاستلام.</p>
            </>
          )}
        </>
      )}
    </ReportShell>
  );
}


/** مطابقة رصيد المخزون مع مجموع أرصدة التشغيلات (أصناف متتبعة بالتشغيلة).
 *  أي فرق يعني حركة حرّكت المخزون العام ولم تمسّ رصيد التشغيلة أو العكس —
 *  وهو ما يوقف البيع/الصرف المحدد بالتشغيلة لاحقًا. */
export function BatchReconciliationPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [branch, setBranch] = useState("");
  const [appliedBranch, setAppliedBranch] = useState("");
  const branches = useLoad<{ id: number; name: string }[]>(
    () => apiGet<{ id: number; name: string }[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  const rep = useReport<{
    rows: {
      product_id: number;
      product_name: string;
      sku?: string | null;
      branch_name?: string | null;
      stock_quantity: string;
      batch_quantity: string;
      difference: string;
      matched: boolean;
    }[];
    mismatch_count: number;
    checked_count: number;
  }>(
    `/reports/batch-reconciliation/?company=${companyId}${appliedBranch ? `&branch=${appliedBranch}` : ""}`,
    [companyId, appliedBranch],
    { branch: appliedBranch || "all" },
  );
  const rows = rep.data?.rows ?? [];
  return (
    <ReportShell
      title="مطابقة المخزون والتشغيلات"
      exportUrl={`/reports/batch-reconciliation/?company=${companyId}${appliedBranch ? `&branch=${appliedBranch}` : ""}`}
      exportBranch={appliedBranch || "all"}
      subtitle="رصيد المخزون مقابل مجموع أرصدة التشغيلات — للأصناف المتتبعة بالتشغيلة"
      filters={
        <div className="form-grid-inline">
          <label className="field">
            <span>الفرع</span>
            <select value={branch} onChange={(e) => setBranch(e.target.value)}>
              <option value="">— كل الفروع —</option>
              {(branches.data ?? []).map((b) => (
                <option key={b.id} value={String(b.id)}>{b.name}</option>
              ))}
            </select>
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => setAppliedBranch(branch)}>
              عرض
            </Button>
          </div>
        </div>
      }
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : rows.length === 0 ? (
        <EmptyState title="لا توجد أصناف متتبعة بالتشغيلة." />
      ) : (
        <>
          <div className="total-bar">
            {rep.data?.mismatch_count ? (
              <span className="badge badge-off">{rep.data.mismatch_count} صنف/فرع برصيد غير مطابق</span>
            ) : (
              <span className="badge badge-on">كل الأرصدة مطابقة ({rep.data?.checked_count} صنف/فرع)</span>
            )}
          </div>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>المنتج</th><th>الكود</th><th>الفرع</th>
                  <th>رصيد المخزون</th><th>مجموع التشغيلات</th><th>الفرق</th><th>الحالة</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={`${r.product_id}-${r.branch_name ?? ""}-${i}`}>
                    <td>{r.product_name}</td>
                    <td>{r.sku ?? "—"}</td>
                    <td>{r.branch_name ?? "—"}</td>
                    <td className="num">{r.stock_quantity}</td>
                    <td className="num">{r.batch_quantity}</td>
                    <td className="num">{r.difference}</td>
                    <td>
                      {r.matched ? <span className="badge badge-on">مطابق</span> : <span className="badge badge-off">فرق</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </ReportShell>
  );
}
