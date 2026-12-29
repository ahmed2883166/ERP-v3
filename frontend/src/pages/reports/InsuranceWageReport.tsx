// ══ النسخة النهائية الكاملة (٢٨/١٢/٢٠٢٦) ══
// تقرير الأجر التأميني الجديد: الأساسي · بدلات ثابتة · المكافآت · بدل العطلات ·
// بنود متغيرة أخرى · الإجمالي · عدد الشهور · ÷ ١٢ · الأجر التأميني الجديد.
// الخاضعون للتأمينات فقط · عمود الأجر التأميني قابل للتعديل باليد ·
// «تطبيق على الكل» بتاريخ المراجعة (حدث تأميني + تدقيق) · طباعة + تصدير
// بنفس الأرقام المعدّلة (التصدير يمرّر التعديلات للخادم).
// تقرير الأجر التأميني الجديد (قرار أحمد ٢٨/١٢/٢٠٢٦).
// الأساسي + بنود الأجر المتغير التي دخلت دورات مرتبات مرحّلة داخل الفترة
// (مكافآت · بدل عطلات · علاوات غير مضمومة · بنود متغيرة أخرى) ÷ ١٢ دايمًا.
// الموظفون الخاضعون للتأمينات فقط. عمود «الأجر التأميني الجديد» قابل
// للتعديل باليد، وزر «تطبيق على الكل» ينقله لملفات الموظفين بتاريخ المراجعة
// (حدث تأميني + قيد في سجل التدقيق) — الاتنين متاحين، مش واحد بدل التاني.
import { useEffect, useMemo, useState } from "react";
import { apiGet, apiPost, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { EmptyState } from "../../components/EmptyState";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { fmtPeriodArLong } from "../../datesAr";

interface WageRow {
  employee: number;
  employee_code: string;
  employee_name: string;
  basic: string;
  fixed: string;
  bonus: string;
  holiday: string;
  other: string;
  total: string;
  months: number;
  divisor: number;
  computed_insurance_wage: string;
  insurance_wage: string;
  edited: boolean;
}

interface WageReport {
  date_from: string;
  date_to: string;
  divisor: number;
  cycles: { id: number; period_start: string; period_end: string; status: string }[];
  rows: WageRow[];
  totals: {
    basic: string;
    fixed: string;
    bonus: string;
    holiday: string;
    other: string;
    total: string;
    insurance_wage: string;
    employee_count: number;
  };
  notes: string[];
}

function yearStart(): string {
  return `${new Date().getFullYear()}-01-01`;
}
function yearEnd(): string {
  return `${new Date().getFullYear()}-12-31`;
}
// تاريخ المراجعة الافتراضي: ١ يناير من السنة التالية لنهاية الفترة.
function defaultReviewDate(dateTo: string): string {
  const year = Number(dateTo.slice(0, 4)) + 1;
  return `${Number.isFinite(year) ? year : new Date().getFullYear() + 1}-01-01`;
}

export default function InsuranceWageReportPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);

  const [dateFrom, setDateFrom] = useState(yearStart());
  const [dateTo, setDateTo] = useState(yearEnd());
  const [applied, setApplied] = useState({ from: yearStart(), to: yearEnd() });
  const [reviewDate, setReviewDate] = useState(defaultReviewDate(yearEnd()));
  const [edits, setEdits] = useState<Record<number, string>>({});
  const [showPrint, setShowPrint] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const query = `company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`;
  // التصدير يمشي بنفس التعديلات اليدوية: نفس الأرقام في الشاشة والطباعة والإكسل.
  const exportQuery = useMemo(() => {
    const edited = Object.entries(edits).filter(([, value]) => value !== "");
    if (edited.length === 0) return query;
    const wages = edited.map(([employeeId, value]) => `${employeeId}:${value}`).join(",");
    return `${query}&wages=${encodeURIComponent(wages)}`;
  }, [query, edits]);
  const rep = useLoad<WageReport>(() => apiGet<WageReport>(`/reports/insurance-wage-report/?${query}`), [query]);
  const report = rep.data;

  useEffect(() => {
    // تعديلات اليد تُصفَّر عند تغيير الفترة: رقم قديم لفترة أخرى يضلّل.
    setEdits({});
  }, [query]);

  const rows = useMemo(() => {
    return (report?.rows ?? []).map((row) => ({
      ...row,
      // القيمة المعروضة = تعديل اليد إن وجد، وإلا المحسوبة.
      newWage: edits[row.employee] !== undefined ? edits[row.employee] : row.insurance_wage,
    }));
  }, [report?.rows, edits]);

  const canEdit = hasPerm("hr:edit");

  function setRow(employeeId: number, value: string) {
    setEdits((prev) => ({ ...prev, [employeeId]: value }));
  }

  async function applyAll() {
    const payloadRows = rows
      .filter((row) => row.newWage !== "" && Number(row.newWage) >= 0)
      .map((row) => ({ employee: row.employee, wage: row.newWage }));
    if (payloadRows.length === 0) {
      setError("لا صفوف بأجر صالح للتطبيق.");
      return;
    }
    const confirmed = window.confirm(
      `هيتم تحديث الأجر التأميني لـ${payloadRows.length} موظف بتاريخ ${reviewDate}، ويتسجّل حدث تأميني لكل واحد في سجل التدقيق. تكمل؟`,
    );
    if (!confirmed) return;
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const result = await apiPost<{ applied_count: number; event_date: string }>(
        `/reports/insurance-wage-report/apply/?company=${companyId}`,
        { rows: payloadRows, event_date: reviewDate },
      );
      setNotice(`تم تطبيق الأجر التأميني على ${result.applied_count} موظف بتاريخ ${result.event_date}.`);
      setEdits({});
      rep.reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <PageHeader
        title="الأجر التأميني الجديد"
        subtitle="الأساسي + بنود الأجر المتغير في الدورات المرحّلة ÷ ١٢ — للموظفين الخاضعين للتأمينات، وقابل للتعديل قبل التطبيق"
      />

      <Card title="الفترة">
        <div className="form-grid">
          <label className="field">
            <span>من تاريخ</span>
            <DateInput value={dateFrom} onChange={setDateFrom} />
          </label>
          <label className="field">
            <span>إلى تاريخ</span>
            <DateInput value={dateTo} onChange={setDateTo} />
          </label>
          <label className="field">
            <span>تاريخ المراجعة (تاريخ سريان الأجر الجديد)</span>
            <DateInput value={reviewDate} onChange={setReviewDate} />
          </label>
          <div style={{ display: "flex", alignItems: "end", gap: "0.5rem" }}>
            <Button type="button" onClick={() => setApplied({ from: dateFrom, to: dateTo })}>
              عرض
            </Button>
          </div>
        </div>
      </Card>

      <Card title="النتيجة">
        {error && <ErrorBox message={error} />}
        {notice && <p>{notice}</p>}
        <ReportToolbar
          path="/reports/insurance-wage-report/"
          query={exportQuery}
          disabled={!report || rows.length === 0}
          onPrint={() => setShowPrint(true)}
        />
        {canEdit && rows.length > 0 && (
          <div className="row-actions" style={{ marginBottom: "0.75rem" }}>
            <Button type="button" disabled={busy} onClick={applyAll}>
              تطبيق على الكل بتاريخ المراجعة
            </Button>
            <span>أو عدّل الأجر التأميني الجديد لأي صف بيدك قبل الطباعة/التطبيق.</span>
          </div>
        )}
        {rep.loading ? (
          <Loading />
        ) : !report ? null : rows.length === 0 ? (
          <EmptyState title="لا موظفين خاضعين للتأمينات بدورات مرحّلة في هذه الفترة." />
        ) : (
          <DataTable
            columns={[
              // الكود تحت الاسم بدل عمود مستقل: الجدول كان بيخرج بره الشاشة
              // عند ١٢٨٠ (عمود «الأجر التأميني الجديد» كان مقصوصًا).
              {
                key: "name",
                header: "اسم الموظف",
                text: true,
                render: (r: (typeof rows)[number]) => (
                  <span>
                    {r.employee_name}
                    <span className="muted"> · {r.employee_code}</span>
                  </span>
                ),
              },
              { key: "basic", header: "الأساسي", numeric: true, render: (r: (typeof rows)[number]) => fmtMoney(r.basic) },
              { key: "fixed", header: "بدلات ثابتة", numeric: true, render: (r: (typeof rows)[number]) => fmtMoney(r.fixed) },
              { key: "bonus", header: "المكافآت", numeric: true, render: (r: (typeof rows)[number]) => fmtMoney(r.bonus) },
              { key: "holiday", header: "بدل العطلات", numeric: true, render: (r: (typeof rows)[number]) => fmtMoney(r.holiday) },
              { key: "other", header: "بنود متغيرة أخرى", numeric: true, render: (r: (typeof rows)[number]) => fmtMoney(r.other) },
              { key: "total", header: "الإجمالي", numeric: true, render: (r: (typeof rows)[number]) => fmtMoney(r.total) },
              { key: "divisor", header: "÷ ١٢", numeric: true, render: (r: (typeof rows)[number]) => r.divisor },
              {
                key: "newWage",
                header: "الأجر التأميني الجديد",
                numeric: true,
                render: (r: (typeof rows)[number]) =>
                  canEdit ? (
                    <input
                      type="number"
                      step="0.01"
                      min="0"
                      value={r.newWage}
                      onChange={(e) => setRow(r.employee, e.target.value)}
                      style={{ width: "7rem" }}
                    />
                  ) : (
                    fmtMoney(r.newWage)
                  ),
              },
            ]}
            rows={rows}
            rowKey={(r) => r.employee}
            searchable={false}
            tableClassName="table--excel"
            footer={[
              `الإجمالي (${report.totals.employee_count} موظف)`,
              fmtMoney(report.totals.basic),
              fmtMoney(report.totals.fixed),
              fmtMoney(report.totals.bonus),
              fmtMoney(report.totals.holiday),
              fmtMoney(report.totals.other),
              fmtMoney(report.totals.total),
              "١٢",
              fmtMoney(report.totals.insurance_wage),
            ]}
          />
        )}
      </Card>

      {showPrint && report && rows.length > 0 && (
        <ReportPrint
          docType="insurance_wage_report"
          title="الأجر التأميني الجديد"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note={report.notes.join(" ")}
          sections={[
            {
              columns: [
                "اسم الموظف",
                "الأساسي",
                "بدلات ثابتة",
                "المكافآت",
                "بدل العطلات",
                "بنود متغيرة أخرى",
                "الإجمالي",
                "الأجر التأميني الجديد",
              ],
              rows: rows.map((r) => [
                r.employee_name,
                fmtMoney(r.basic),
                fmtMoney(r.fixed),
                fmtMoney(r.bonus),
                fmtMoney(r.holiday),
                fmtMoney(r.other),
                fmtMoney(r.total),
                fmtMoney(r.newWage || "0"),
              ]),
              totalRow: [
                "الإجمالي",
                fmtMoney(report.totals.basic),
                fmtMoney(report.totals.fixed),
                fmtMoney(report.totals.bonus),
                fmtMoney(report.totals.holiday),
                fmtMoney(report.totals.other),
                fmtMoney(report.totals.total),
                fmtMoney(report.totals.insurance_wage),
              ],
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
