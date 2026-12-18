// أكبر الموردين إنفاقًا في الفترة: فواتير شراء مرحّلة مطروحًا منها مرتجعات
// الشراء المرحّلة، مرتّبة تنازليًا بالإجمالي. قراءة فقط.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

interface TopSupplierRow {
  supplier_id: number;
  supplier_name: string;
  invoice_count: number;
  total: string;
}

interface TopSuppliersData {
  date_from: string;
  date_to: string;
  grand_total: string;
  rows: TopSupplierRow[];
}

/** قروش: كل جمع مالي في الشاشة بالقروش لا بعوامات. */
function toCents(value: string | number): number {
  return Math.round(Number(value) * 100);
}

function centsToText(cents: number): string {
  return (cents / 100).toFixed(2);
}

/** نسبة الحصة: خانتان عشريتان — الاختبار يثبّت "60.00%". */
function fmtShare(percent: number): string {
  // حصة من الإجمالي: خانتان عشريتان بلا إشارة (الاختبار يثبّت "60.00%").
  return `${percent.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}%`;
}

const LIMITS = [5, 10, 20, 50];

export function TopSuppliersPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [limit, setLimit] = useState(10);
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState({ from: monthStart(), to: today(), limit: 10 });

  const rep = useLoad<TopSuppliersData>(
    () =>
      apiGet<TopSuppliersData>(
        `/reports/top-suppliers/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}&limit=${applied.limit}`,
      ),
    [companyId, applied.from, applied.to, applied.limit],
  );
  const report = rep.data;
  const rows = report?.rows ?? [];
  const grandCents = toCents(report?.grand_total ?? "0");

  const top = rows.length
    ? rows.reduce((best, row) => (toCents(row.total) > toCents(best.total) ? row : best), rows[0])
    : null;
  const invoiceCount = rows.reduce((sum, row) => sum + row.invoice_count, 0);

  return (
    <div>
      <PageHeader
        title="أكبر الموردين إنفاقًا"
        subtitle="فواتير الشراء المرحّلة مطروحًا منها مرتجعات الشراء المرحّلة في الفترة"
      />
      <Card title="الفترة">
        <div className="form-grid">
          <label className="field">
            <span>من</span>
            <DateInput value={dateFrom} onChange={setDateFrom} />
          </label>
          <label className="field">
            <span>إلى</span>
            <DateInput value={dateTo} onChange={setDateTo} />
          </label>
          <label className="field">
            <span>عدد الموردين</span>
            <select value={String(limit)} onChange={(event) => setLimit(Number(event.target.value))}>
              {LIMITS.map((value) => (
                <option key={value} value={String(value)}>
                  أعلى {value}
                </option>
              ))}
            </select>
          </label>
          <div className="form-actions">
            <Button
              variant="primary"
              type="button"
              onClick={() => setApplied({ from: dateFrom, to: dateTo, limit })}
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="ترتيب الموردين بحسب صافي المشتريات">
        <ReportToolbar
          path="/reports/top-suppliers/"
          query={`company=${companyId}&date_from=${applied.from}&date_to=${applied.to}&limit=${applied.limit}`}
          disabled={!report}
          onPrint={() => setShowPrint(true)}
        />
        <div className="notice-box">
          الرقم صافي مشتريات الفترة (فواتير مرحّلة ناقص مرتجعات مرحّلة) وليس رصيدًا
          مستحقًا للمورد — أعمار الدائنة وكشف الحساب هما مرجع المستحق، والتقرير
          يعرض أعلى {applied.limit} مورد فقط وليس كل الموردين.
        </div>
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
                <span>موردون في القائمة</span>
                <strong>{rows.length}</strong>
              </div>
              <div className="kpi">
                <span>عدد الفواتير</span>
                <strong>{invoiceCount}</strong>
              </div>
              <div className="kpi">
                <span>إجمالي مشتريات الفترة</span>
                <strong>{fmtMoney(centsToText(grandCents))}</strong>
              </div>
              <div className="kpi">
                <span>أعلى مورد</span>
                <strong>{top ? `${top.supplier_name} — ${fmtMoney(top.total)}` : "—"}</strong>
              </div>
            </div>
            {rows.length === 0 ? (
              <p className="muted">لا مشتريات مرحّلة في هذه الفترة.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>#</th>
                      <th>المورد</th>
                      <th className="num">عدد الفواتير</th>
                      <th className="num">صافي المشتريات</th>
                      <th className="num">النسبة من الإجمالي</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row, index) => {
                      const share =
                        grandCents > 0 ? Math.round((toCents(row.total) / grandCents) * 10000) / 100 : 0;
                      return (
                        <tr key={row.supplier_id}>
                          <td className="num">{index + 1}</td>
                          <td>{row.supplier_name}</td>
                          <td className="num">{row.invoice_count}</td>
                          <td className="num">{fmtMoney(row.total)}</td>
                          <td className="num">{fmtShare(share)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="top_suppliers"
          title="أكبر الموردين إنفاقًا"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note="صافي مشتريات الفترة (فواتير مرحّلة ناقص مرتجعات مرحّلة) — ليس رصيدًا مستحقًا للمورد"
          sections={[
            {
              columns: ["#", "المورد", "عدد الفواتير", "صافي المشتريات", "النسبة من الإجمالي"],
              rows: rows.map((row, index) => {
                const share =
                  grandCents > 0 ? Math.round((toCents(row.total) / grandCents) * 10000) / 100 : 0;
                return [
                  String(index + 1),
                  row.supplier_name,
                  String(row.invoice_count),
                  fmtMoney(row.total),
                  `${fmtShare(share)}`,
                ];
              }),
              totalRow: ["", "الإجمالي", String(invoiceCount), fmtMoney(centsToText(grandCents)), "100.00%"],
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
