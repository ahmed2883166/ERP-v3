// Commercial reports (read-only, reports:view). Seven pages sharing one
// filter shell: date range (default current month) or as-of date.
import { Fragment, useState, type ReactElement } from "react";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  type ApAging,
  type ArAging,
  type AsOfSnapshot,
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
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { PrintPreview, useCompanyHeader } from "../components/PrintPreview";
import { StatementSheet, type StatementColumn, type StatementRow } from "../components/StatementSheet";
import { ScreenStatement } from "../components/ScreenStatement";
import { ReportPrintHost, useReportPrint } from "../components/reportPrintHost";
import { ReportPrint } from "../components/ReportPrint";
import { balanceSheetRows, incomeStatementRows, statementColumns } from "../components/statementRows";
import { monthStart, today } from "./commercial";
import type { ReactNode } from "react";
import { ReportToolbar } from "../components/ReportToolbar";
import { ReportEmpty } from "../components/ReportEmpty";
import { fmtDateArLong } from "../datesAr";
import { fmtDateDMY, todayISO } from "../dates";
import { PrintOptionsBar, usePrintOptions, type PrintOptions } from "../components/printOptions";
import { DateInput } from "../components/DateInput";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";

function ReportShell({
  title,
  subtitle,
  children,
  filters,
  exportUrl,
  exportBranch,
  onPrint,
  printDisabled = false,
  options,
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
  /** خيارات العرض (مستوى التفصيل، الحسابات الصفرية…) — على الشاشة لا في
   *  نافذة الطباعة، فتظهر نتيجتها فورًا ويطبع الزر ما هو معروض. */
  options?: ReactNode;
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
        {options && <div className="report-view-options no-print">{options}</div>}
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
  const { options, setOptions, saveDefault } = usePrintOptions("income_statement", user?.id);
  const print = useReportPrint();
  // التقرير يُطلب دائمًا بلا سنة مقارنة: عمود «الفترة السابقة» يُبنى من طلب
  // ثانٍ بنفس المسار ونفس الفلتر، فتقرأ الشاشة والورقة من نفس المصدر.
  const rep = useReport<IncomeStatement>(
    `/reports/income-statement/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}`,
    [companyId, p.applied.from, p.applied.to],
  );
  const priorFrom = p.appliedYear ? p.applied.from.replace(/^\d{4}/, p.appliedYear) : "";
  const priorTo = p.appliedYear ? p.applied.to.replace(/^\d{4}/, p.appliedYear) : "";
  const priorRep = useLoad<IncomeStatement | null>(
    () =>
      priorFrom
        ? apiGet<IncomeStatement>(
            `/reports/income-statement/?company=${companyId}&date_from=${priorFrom}&date_to=${priorTo}`,
          )
        : Promise.resolve(null),
    [companyId, priorFrom, priorTo],
  );
  // ترويسة الورقة من إعدادات الشركة: تُجلب مع فتح الشاشة لا وقت الطباعة،
  // وإلا طبعت الورقة «شركتي» لو ضغط المستخدم «طباعة» قبل وصولها.
  const header = useCompanyHeader(true);
  const rows = rep.data
    ? incomeStatementRows(rep.data, priorRep.data, {
        showCodes: options.detail !== "totals",
        showZeros: options.showZeros,
        detail: options.detail !== "totals",
      })
    : [];
  const columns = statementColumns(Boolean(priorRep.data), "البيان");
  const period = `الفترة من ${fmtDateDMY(p.applied.from)} إلى ${fmtDateDMY(p.applied.to)}`;
  const yearQuery = p.appliedYear ? `&compare_year=${p.appliedYear}` : "";
  return (
    <>
      <ReportShell
        onPrint={print.start}
        printDisabled={!rep.data}
        title="قائمة الدخل"
        exportUrl={`/reports/income-statement/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}${yearQuery}`}
        subtitle="إيرادات − تكلفة البضاعة − مصروفات = صافي الربح"
        options={
          <PrintOptionsBar
            options={options}
            onChange={setOptions}
            onSaveDefault={saveDefault}
            controls={{ columns: false, signatures: false }}
          />
        }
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
        ) : !rep.data ? (
          <EmptyState title="لا توجد بيانات." />
        ) : (
          <ScreenStatement columns={columns} rows={rows} />
        )}
      </ReportShell>
      {print.printing && rep.data && (
        <ReportPrintHost paper="a4" onDone={print.stop}>
          <StatementSheet
            title="قائمة الدخل"
            header={{
              companyName: header?.name,
              logo: header?.logo,
              address: header?.address,
              taxNumber: header?.tax_number,
              phone: header?.phone,
              email: header?.email,
            }}
            period={period}
            printDate={fmtDateArLong(todayISO())}
            columns={columns}
            rows={rows}
            footerNote="قائمة الدخل"
          />
        </ReportPrintHost>
      )}
    </>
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
  // فلتر الفرع: الشاشة والورقة تمشيان على فلتر واحد («كل الفروع» لو مفيش اختيار).
  const [branchId, setBranchId] = useState("");
  const [appliedBranch, setAppliedBranch] = useState("");
  const branches = useLoad(
    () => apiGet<{ id: number; name: string }[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  const { options, setOptions, saveDefault } = usePrintOptions("balance_sheet", user?.id);
  const print = useReportPrint();
  const branchQuery = appliedBranch ? `&branch=${appliedBranch}` : "";
  const branchName =
    (branches.data ?? []).find((branch) => String(branch.id) === appliedBranch)?.name ?? "كل الفروع";
  // الميزانية تُطلب بلا سنة مقارنة؛ عمود المقارنة يُقرأ من نفس المسار في
  // سنة المقارنة (عرض لا حساب: الأرقام من التقرير نفسه).
  const rep = useReport<BalanceSheet>(
    `/reports/balance-sheet/?company=${companyId}&as_of=${applied}${branchQuery}`,
    [companyId, applied, appliedBranch],
  );
  const priorAsOf = appliedYear ? applied.replace(/^\d{4}/, appliedYear) : "";
  const priorRep = useLoad<BalanceSheet | null>(
    () =>
      priorAsOf
        ? apiGet<BalanceSheet>(`/reports/balance-sheet/?company=${companyId}&as_of=${priorAsOf}${branchQuery}`)
        : Promise.resolve(null),
    [companyId, priorAsOf, appliedBranch],
  );
  // لقطة بتاريخ: الميزانية والميزان والأعمار والمخزون والنقدية في ورقة واحدة
  // من endpoint واحد (`as-of-snapshot`) — كل رقم كما هو من الخادم.
  const [snapshot, setSnapshot] = useState<AsOfSnapshot | null>(null);
  const [snapshotLoading, setSnapshotLoading] = useState(false);
  const [snapshotError, setSnapshotError] = useState<string | null>(null);
  const openSnapshot = async () => {
    setSnapshotLoading(true);
    setSnapshotError(null);
    try {
      const data = await apiGet<AsOfSnapshot>(
        `/reports/as-of-snapshot/?company=${companyId}&as_of=${applied}${branchQuery}`,
      );
      setSnapshot(data);
    } catch (err) {
      setSnapshotError(err instanceof Error ? err.message : "تعذّر تجهيز اللقطة");
    } finally {
      setSnapshotLoading(false);
    }
  };
  const header = useCompanyHeader(true);
  const sheet = rep.data;
  const rows = sheet
    ? balanceSheetRows(sheet, priorRep.data, {
        showCodes: options.detail !== "totals",
        showZeros: options.showZeros,
        detail: options.detail !== "totals",
      })
    : [];
  const columns = statementColumns(Boolean(priorRep.data), "البيان");
  const period = `في تاريخ ${fmtDateDMY(applied)}`;
  return (
    <>
      <ReportShell
        title="الميزانية العمومية"
        onPrint={print.start}
        printDisabled={!sheet}
        exportUrl={`/reports/balance-sheet/?company=${companyId}&as_of=${applied}${branchQuery}${
          appliedYear ? `&compare_year=${appliedYear}` : ""
        }`}
        subtitle="الأصول = الخصوم + حقوق الملكية"
        options={
          <PrintOptionsBar
            options={options}
            onChange={setOptions}
            onSaveDefault={saveDefault}
            controls={{ columns: false, signatures: false }}
          />
        }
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
              <Button
                variant="outline-secondary"
                type="button"
                disabled={snapshotLoading}
                onClick={() => void openSnapshot()}
              >
                {snapshotLoading ? "جارٍ تجهيز اللقطة…" : "لقطة بتاريخ"}
              </Button>
              {snapshotError && <span className="muted">{snapshotError}</span>}
            </div>
          </div>
        }
      >
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !sheet ? (
          <EmptyState title="لا توجد بيانات." />
        ) : (
          <>
            {!sheet.balanced ? (
              <ErrorBox message={`الميزانية غير متوازنة — الفرق ${fmtMoney(sheet.difference)}`} />
            ) : (
              <div className="success-box">الميزانية متوازنة.</div>
            )}
            <ScreenStatement columns={columns} rows={rows} />
          </>
        )}
      </ReportShell>
      {print.printing && sheet && (
        <ReportPrintHost paper="a4" onDone={print.stop}>
          <StatementSheet
            title="الميزانية العمومية"
            header={{
              companyName: header?.name,
              logo: header?.logo,
              branchName,
              address: header?.address,
              taxNumber: header?.tax_number,
              phone: header?.phone,
              email: header?.email,
            }}
            period={period}
            printDate={fmtDateArLong(todayISO())}
            columns={columns}
            rows={rows}
            footerNote={`الميزانية — ${branchName}`}
            note={
              sheet.balanced ? undefined : `الميزانية غير متوازنة — الفرق ${fmtMoney(sheet.difference)}`
            }
          />
        </ReportPrintHost>
      )}
      {snapshot && (
        <ReportPrint
          docType="as_of_snapshot"
          title="لقطة بتاريخ"
          period={`في تاريخ ${fmtDateArLong(snapshot.as_of)}`}
          note="كل رقم من تقريره المستقل على نفس تاريخ الفعّالية — قراءة فقط، والفرق في الميزانية معروض ولا يُسوّى."
          sections={[
            {
              title: "الميزانية العمومية",
              columns: ["البيان", "المبلغ"],
              rows: [
                ["إجمالي الأصول", fmtMoney(snapshot.balance_sheet.assets)],
                ["إجمالي الخصوم", fmtMoney(snapshot.balance_sheet.liabilities)],
                // ترتيب شاشة الميزانية نفسها: صافي ربح الفترة سطر «منها» قبل
                // إجمالي حقوق الملكية (والأخير يشمل الأول) — فلا يُحسب مرتين.
                ["منها: صافي ربح الفترة", fmtMoney(snapshot.balance_sheet.net_income)],
                ["إجمالي حقوق الملكية", fmtMoney(snapshot.balance_sheet.total_equity)],
                ["الفرق", fmtMoney(snapshot.balance_sheet.difference)],
                ["متوازنة", snapshot.balance_sheet.balanced ? "نعم" : "لا"],
              ],
              numericFrom: 1,
            },
            {
              title: "ميزان المراجعة",
              columns: ["البيان", "القيمة"],
              rows: [
                ["عدد الحسابات", `${snapshot.trial_balance.account_count}`],
                ["إجمالي مدين", fmtMoney(snapshot.trial_balance.debit_total)],
                ["إجمالي دائن", fmtMoney(snapshot.trial_balance.credit_total)],
                ["متوازن", snapshot.trial_balance.balanced ? "نعم" : "لا"],
              ],
              numericFrom: 1,
            },
            {
              title: "أعمار الذمم",
              columns: ["البيان", "عملاء (مدين)", "موردون (دائن)"],
              rows: [
                ["الإجمالي", fmtMoney(snapshot.receivables.total), fmtMoney(snapshot.payables.total)],
                ["المقدمات / فائض السداد", fmtMoney(snapshot.receivables.advances), fmtMoney(snapshot.payables.advances)],
                ["الصافي", fmtMoney(snapshot.receivables.net_total), fmtMoney(snapshot.payables.net_total)],
                ["المتأخر", fmtMoney(snapshot.receivables.overdue), fmtMoney(snapshot.payables.overdue)],
                ["غير مستحقة", fmtMoney(snapshot.receivables.buckets.current ?? "0"), fmtMoney(snapshot.payables.buckets.current ?? "0")],
                ["من 1 إلى 30", fmtMoney(snapshot.receivables.buckets["1_30"] ?? "0"), fmtMoney(snapshot.payables.buckets["1_30"] ?? "0")],
                ["من 31 إلى 60", fmtMoney(snapshot.receivables.buckets["31_60"] ?? "0"), fmtMoney(snapshot.payables.buckets["31_60"] ?? "0")],
                ["من 61 إلى 90", fmtMoney(snapshot.receivables.buckets["61_90"] ?? "0"), fmtMoney(snapshot.payables.buckets["61_90"] ?? "0")],
                ["أكثر من 90", fmtMoney(snapshot.receivables.buckets.over_90 ?? "0"), fmtMoney(snapshot.payables.buckets.over_90 ?? "0")],
              ],
              numericFrom: 1,
            },
            {
              title: "المخزون والنقدية",
              columns: ["البيان", "القيمة"],
              rows: [
                ["عدد أصناف المخزون", `${snapshot.inventory.row_count}`],
                ["قيمة المخزون", fmtMoney(snapshot.inventory.value)],
                ["رصيد النقدية", fmtMoney(snapshot.cash)],
              ],
              numericFrom: 1,
            },
          ]}
          onClose={() => setSnapshot(null)}
        />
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

/** أعمدة قائمة التغيُّر في حقوق الملكية — واحدة للشاشة والورقة. */
const equityColumns: StatementColumn[] = [
  { label: "المكوّن" },
  { label: "رصيد أول الفترة", numeric: true },
  { label: "صافي ربح الفترة", numeric: true },
  { label: "إقفال الربح", numeric: true },
  { label: "حركات رأس المال", numeric: true },
  { label: "إعادة التقييم", numeric: true },
  { label: "حركات أخرى", numeric: true },
  { label: "إجمالي الحركة", numeric: true },
  { label: "رصيد آخر الفترة", numeric: true },
];

/** سطور القائمة من رد الخادم كما هي — لا حساب ولا تجميع هنا. */
function equityRows(data: EquityStatement): StatementRow[] {
  const movements = (m: EquityMovements): (string | number)[] => [
    fmtMoney(m.period_profit),
    fmtMoney(m.profit_closing),
    fmtMoney(m.capital_movements),
    fmtMoney(m.revaluation_movements),
    fmtMoney(m.other_movements),
  ];
  const rows: StatementRow[] = data.components.map((component) => ({
    cells: [
      component.codes.length > 0 ? `${component.label} (${component.codes.join("، ")})` : component.label,
      fmtMoney(component.opening),
      ...movements(component.movements),
      fmtMoney(component.movement_total),
      fmtMoney(component.closing),
    ],
    kind: "line" as const,
  }));
  rows.push({
    cells: [
      "الإجمالي",
      fmtMoney(data.totals.opening),
      ...movements(data.totals.movements),
      fmtMoney(data.totals.movement_total),
      fmtMoney(data.totals.closing),
    ],
    kind: "total" as const,
  });
  return rows;
}

export function EquityStatementPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const p = usePeriod();
  const rep = useReport<EquityStatement>(
    `/reports/equity-statement/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}`,
    [companyId, p.applied.from, p.applied.to],
  );
  const print = useReportPrint();
  const header = useCompanyHeader(true);
  const rows = rep.data ? equityRows(rep.data) : [];
  return (
    <>
      <ReportShell
        title="قائمة التغيرات في حقوق الملكية"
        onPrint={print.start}
        printDisabled={!rep.data}
        exportUrl={`/reports/equity-statement/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}`}
        subtitle="رصيد أول الفترة + حركات الفترة = رصيد آخر الفترة لكل مكوّن"
        filters={
          <PeriodFilters
            dateFrom={p.dateFrom}
            dateTo={p.dateTo}
            setDateFrom={p.setDateFrom}
            setDateTo={p.setDateTo}
            onApply={p.apply}
          />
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
            {Number(rep.data.check_difference) !== 0 ? (
              <ErrorBox
                message={`إجمالي حقوق الملكية لا يطابق الميزانية — الفرق ${fmtMoney(rep.data.check_difference)}`}
              />
            ) : (
              <div className="success-box">
                إجمالي آخر الفترة يطابق إجمالي حقوق الملكية في الميزانية ({fmtMoney(rep.data.balance_sheet_total_equity)}).
              </div>
            )}
            <ScreenStatement columns={equityColumns} rows={rows} />
          </>
        )}
      </ReportShell>
      {print.printing && rep.data && (
        <ReportPrintHost paper="a4-landscape" onDone={print.stop}>
          <StatementSheet
            title="قائمة التغيرات في حقوق الملكية"
            header={{
              companyName: header?.name,
              logo: header?.logo,
              address: header?.address,
              taxNumber: header?.tax_number,
              phone: header?.phone,
              email: header?.email,
            }}
            period={`الفترة من ${fmtDateDMY(p.applied.from)} إلى ${fmtDateDMY(p.applied.to)}`}
            printDate={fmtDateArLong(todayISO())}
            paper="a4-landscape"
            columns={equityColumns}
            rows={rows}
            footerNote="قائمة التغيرات في حقوق الملكية"
          />
        </ReportPrintHost>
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
                {/* المقدمات غير المستهلكة صارت تُعرض على عمود 2140 وحده: عمود
                    «advances» بقي لنقد الإيصالات غير المخصص. */}
                <MoneyRow label="مقدمات غير مستهلكة (2140)" value={rep.data.advance_2140_total ?? 0} />
                <MoneyRow label="الصافي" value={rep.data.net_total ?? rep.data.total} bold />
              </tbody>
            </table>
          </div>
          <h3 className="sub-title">حسب العميل</h3>
          {(rep.data.customers ?? []).length === 0 ? (
            <EmptyState title="لا توجد مستحقات." />
          ) : (
            <div className="table-wrap">
              <table className="table sticky-first table--aging">
                <thead>
                  <tr>
                    <th>العميل</th><th className="nowrap">غير مستحقة</th><th className="nowrap table__range">1–30</th><th className="nowrap table__range">31–60</th><th className="nowrap table__range">61–90</th><th className="nowrap table__range">+90</th><th className="nowrap">مقدم/فائض</th><th className="nowrap">مقدمات 2140</th><th className="nowrap">الإجمالي</th><th className="col-pin-end">الصافي</th>
                  </tr>
                </thead>
                <tbody>
                  {rep.data.customers.map((c, i) => (
                    <tr key={`${c.customer_name}-${i}`}>
                      <td className="name">{c.customer_name}
                        <span className="cell-sub">متأخر: {fmtMoney(c.overdue ?? 0)}</span>
                      </td>
                      <td className="num">{fmtMoney(c.current)}</td>
                      <td className="num">{fmtMoney(c["1_30"])}</td>
                      <td className="num">{fmtMoney(c["31_60"])}</td>
                      <td className="num">{fmtMoney(c["61_90"])}</td>
                      <td className="num">{fmtMoney(c.over_90)}</td>
                      <td className="num">{fmtMoney(c.advances ?? 0)}</td>
                      <td className="num">{fmtMoney(c.advance_2140 ?? 0)}</td>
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
  // مقدمات 2140 القائمة لكل عميل (عمود مستقل في تقرير الأعمار).
  advance_2140?: string;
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
      <table className="table sticky-first table--aging">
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
  const [showZero, setShowZero] = useState(false);
  const [showPrint, setShowPrint] = useState(false);
  // الفلتر على الخادم: الصفوف الصفرية تُبنى هناك، ولا تُخفي في المتصفح.
  const apUrl = `/reports/ap-aging/?company=${companyId}&as_of=${applied}${showZero ? "&include_zero=1" : ""}`;
  const rep = useReport<ApAging>(apUrl, [companyId, applied, showZero]);
  const companyName = typeof user?.company === "object" ? user.company?.name : "";
  return (
    <>
    <ReportShell
      title="أعمار الذمم الدائنة"
      onPrint={() => setShowPrint(true)}
      printDisabled={!rep.data}
      exportUrl={apUrl}
      subtitle="مستحقات الموردين حسب عمر الفاتورة — مرآة أعمار الذمم المدينة"
      filters={
        <div className="form-grid-inline">
          <label className="field">
            <span>في تاريخ</span>
            <DateInput value={asOf} onChange={setAsOf} />
          </label>
          <label className="field checkbox-field">
            <input type="checkbox" checked={showZero} onChange={(e) => setShowZero(e.target.checked)} />
            <span>إظهار الأرصدة الصفرية</span>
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
              <table className="table sticky-first table--aging">
                <thead>
                  <tr>
                    <th>المورد</th><th className="nowrap">غير مستحقة</th><th className="nowrap table__range">1–30</th><th className="nowrap table__range">31–60</th><th className="nowrap table__range">61–90</th><th className="nowrap table__range">+90</th><th className="nowrap">مقدم/فائض</th><th className="nowrap">الإجمالي</th><th className="col-pin-end">الصافي</th>
                  </tr>
                </thead>
                <tbody>
                  {rep.data.suppliers.map((s, i) => (
                    <tr key={`${s.supplier_name}-${i}`}>
                      <td className="name">{s.supplier_name}
                        {s.zero_balance ? (
                          <span className="badge badge-off" title="الرصيد صفر — لا مستحقات قائمة">
                            رصيد صفر
                          </span>
                        ) : (
                          <span className="cell-sub">متأخر: {fmtMoney(s.overdue ?? 0)}</span>
                        )}
                      </td>
                      <td className="num">{fmtMoney(s.current)}</td>
                      <td className="num">{fmtMoney(s["1_30"])}</td>
                      <td className="num">{fmtMoney(s["31_60"])}</td>
                      <td className="num">{fmtMoney(s["61_90"])}</td>
                      <td className="num">{fmtMoney(s.over_90)}</td>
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
