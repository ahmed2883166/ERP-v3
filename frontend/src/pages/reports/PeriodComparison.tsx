// مقارنة فترة بفترة: بنود قائمة الدخل لفترتين بأي طول، بالفرق ونسبة التغير.
// بلا تواريخ مقارنة يقارن النظام بالفترة السابقة بنفس الطول.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";

interface ComparisonRow {
  section_key?: string;
  section_label?: string;
  code?: string;
  key?: string;
  label_ar: string;
  name?: string;
  period_a: string;
  period_b: string;
  change: string;
  change_pct: string | null;
  note_ar: string | null;
}

interface PeriodComparisonData {
  period_a: { from: string; to: string; days: number };
  period_b: { from: string; to: string; days: number };
  summary: ComparisonRow[];
  rows: ComparisonRow[];
  note_ar: string;
  read_only: boolean;
}

function fmtPct(value: string | null): string {
  if (value == null) return "—";
  return `${Number(value).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}%`;
}

export function PeriodComparisonPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [compareFrom, setCompareFrom] = useState("");
  const [compareTo, setCompareTo] = useState("");
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState({ from: monthStart(), to: today(), cFrom: "", cTo: "" });

  const compareQuery =
    applied.cFrom && applied.cTo ? `&compare_from=${applied.cFrom}&compare_to=${applied.cTo}` : "";
  const rep = useLoad<PeriodComparisonData>(
    () =>
      apiGet<PeriodComparisonData>(
        `/reports/period-comparison/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}${compareQuery}`,
      ),
    [companyId, applied.from, applied.to, applied.cFrom, applied.cTo],
  );
  const report = rep.data;

  return (
    <div>
      <PageHeader
        title="مقارنة فترة بفترة"
        subtitle="بنود قائمة الدخل لفترتين — الفرق ونسبة التغير، بأي طول فترة"
      />
      <Card title="الفترتان">
        <div className="form-grid">
          <label className="field">
            <span>الفترة من</span>
            <DateInput value={dateFrom} onChange={setDateFrom} />
          </label>
          <label className="field">
            <span>الفترة إلى</span>
            <DateInput value={dateTo} onChange={setDateTo} />
          </label>
          <label className="field">
            <span>المقارنة من (اختياري)</span>
            <DateInput value={compareFrom} onChange={setCompareFrom} />
          </label>
          <label className="field">
            <span>المقارنة إلى (اختياري)</span>
            <DateInput value={compareTo} onChange={setCompareTo} />
          </label>
          <div className="form-actions">
            <Button
              variant="primary"
              type="button"
              onClick={() => setApplied({ from: dateFrom, to: dateTo, cFrom: compareFrom, cTo: compareTo })}
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="الملخص">
        <ReportToolbar
          path="/reports/period-comparison/"
          query={`company=${companyId}&date_from=${applied.from}&date_to=${applied.to}${compareQuery}`}
          disabled={!report}
          onPrint={() => setShowPrint(true)}
        />
        {report && <div className="notice-box">{report.note_ar}</div>}
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !report ? (
          <EmptyState title="لا توجد بيانات." />
        ) : (
          <>
            <div className="kpi-row">
              <div className="kpi">
                <span>الفترة</span>
                <strong>
                  {report.period_a.days.toLocaleString("en-US")} يومًا
                </strong>
              </div>
              <div className="kpi">
                <span>فترة المقارنة</span>
                <strong>{report.period_b.days.toLocaleString("en-US")} يومًا</strong>
              </div>
            </div>

            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>البند</th>
                    <th className="num">الفترة</th>
                    <th className="num">فترة المقارنة</th>
                    <th className="num">الفرق</th>
                    <th className="num">نسبة التغير</th>
                    <th>ملاحظة</th>
                  </tr>
                </thead>
                <tbody>
                  {report.summary.map((row) => (
                    <tr key={row.key}>
                      <td>{row.label_ar}</td>
                      <td className="num">{fmtMoney(row.period_a)}</td>
                      <td className="num">{fmtMoney(row.period_b)}</td>
                      <td className="num">{fmtMoney(row.change)}</td>
                      <td className="num">{fmtPct(row.change_pct)}</td>
                      <td>{row.note_ar || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {report.rows.length === 0 ? (
              <p className="muted">لا توجد بيانات بعد.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>القسم</th>
                      <th>الكود</th>
                      <th>الحساب</th>
                      <th className="num">الفترة</th>
                      <th className="num">فترة المقارنة</th>
                      <th className="num">الفرق</th>
                      <th className="num">نسبة التغير</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.rows.map((row) => (
                      <tr key={`${row.section_key}-${row.code}`}>
                        <td>{row.section_label}</td>
                        <td className="nowrap">{row.code}</td>
                        <td>{row.name}</td>
                        <td className="num">{fmtMoney(row.period_a)}</td>
                        <td className="num">{fmtMoney(row.period_b)}</td>
                        <td className="num">{fmtMoney(row.change)}</td>
                        <td className="num">{fmtPct(row.change_pct)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="period_comparison"
          title="مقارنة فترة بفترة"
          period={`${fmtPeriodArLong(report.period_a.from, report.period_a.to)} مقابل ${fmtPeriodArLong(
            report.period_b.from,
            report.period_b.to,
          )}`}
          note={report.note_ar}
          sections={[
            {
              title: "الملخص",
              columns: ["البند", "الفترة", "فترة المقارنة", "الفرق", "نسبة التغير"],
              rows: report.summary.map((row) => [
                row.label_ar,
                fmtMoney(row.period_a),
                fmtMoney(row.period_b),
                fmtMoney(row.change),
                fmtPct(row.change_pct),
              ]),
              numericFrom: 1,
            },
            {
              title: "تفصيل الحسابات",
              columns: ["القسم", "الكود", "الحساب", "الفترة", "فترة المقارنة", "الفرق", "نسبة التغير"],
              rows: report.rows.map((row) => [
                row.section_label || "",
                row.code || "",
                row.name || "",
                fmtMoney(row.period_a),
                fmtMoney(row.period_b),
                fmtMoney(row.change),
                fmtPct(row.change_pct),
              ]),
              numericFrom: 3,
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
