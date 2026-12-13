// المصروفات التحليلية: مصروفات 6xxx مجمّعة حسب مركز التكلفة × الحساب،
// مع سلة «بدون مركز تكلفة» للسطور بلا مركز.
import { useState } from "react";
import {
  apiGet,
  companyIdOf,
  costCentersApi,
  fmtMoney,
  type CostCenter,
} from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";
import { ReportExport } from "../../components/ReportExport";
import { DateInput } from "../../components/DateInput";

interface AnalyticalAccount {
  code: string;
  name: string;
  amount: string;
}

interface AnalyticalCenter {
  id: number | null;
  code: string | null;
  name: string;
  total: string;
  accounts: AnalyticalAccount[];
}

interface AnalyticalExpensesData {
  company: number;
  date_from: string;
  date_to: string;
  cost_center: number | null;
  centers: AnalyticalCenter[];
  grand_total: string;
}

export function AnalyticalExpensesPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [showPrint, setShowPrint] = useState(false);
  const [dateTo, setDateTo] = useState(today());
  const [centerId, setCenterId] = useState("");
  const [applied, setApplied] = useState({
    from: monthStart(),
    to: today(),
    center: "",
  });

  const centers = useLoad<CostCenter[]>(
    () => costCentersApi.list(companyId ?? 0),
    [companyId],
  );
  const rep = useLoad<AnalyticalExpensesData>(
    () =>
      apiGet<AnalyticalExpensesData>(
        `/reports/analytical-expenses/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}${
          applied.center ? `&cost_center=${applied.center}` : ""
        }`,
      ),
    [companyId, applied.from, applied.to, applied.center],
  );
  const report = rep.data;

  return (
    <div>
      <PageHeader
        title="المصروفات التحليلية"
        subtitle="مصروفات 6xxx حسب مركز التكلفة × الحساب"
      />
      <Card title="الفترة ومركز التكلفة">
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
            <span>مركز التكلفة</span>
            <select
              value={centerId}
              onChange={(e) => setCenterId(e.target.value)}
            >
              <option value="">— كل المراكز —</option>
              {(centers.data ?? []).map((c) => (
                <option key={c.id} value={String(c.id)}>
                  {c.code} — {c.name}
                </option>
              ))}
            </select>
          </label>
          <div className="form-actions">
            <ReportExport
              path="/reports/analytical-expenses/"
              query={`company=${companyId}&date_from=${applied.from}&date_to=${applied.to}${
                applied.center ? `&cost_center=${applied.center}` : ""
              }`}
              disabled={!report}
            />
            <button
              className="btn btn-primary"
              type="button"
              onClick={() =>
                setApplied({ from: dateFrom, to: dateTo, center: centerId })
              }
            >
              عرض
            </button>
          </div>
        </div>
      </Card>
      <Card title="المصروفات حسب المركز">
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !report ? (
          <p className="muted">لا توجد بيانات.</p>
        ) : (
          <>
            <div className="kpi-row">
              <div className="kpi">
                <span>إجمالي المصروفات التحليلية</span>
                <strong>{fmtMoney(report.grand_total)}</strong>
              </div>
            </div>
            {report.centers.length === 0 ? (
              <p className="muted">لا مصروفات في هذه الفترة.</p>
            ) : (
              report.centers.map((center) => (
                <div key={center.id ?? "none"} className="sub-block">
                  <h3 className="sub-title">
                    {center.code ? `${center.code} — ${center.name}` : center.name}
                    {" — "}
                    {fmtMoney(center.total)}
                  </h3>
                  <div className="row-actions no-print" style={{ marginBottom: "0.75rem" }}>
                    <button type="button" className="btn btn-outline-secondary" onClick={() => setShowPrint(true)}>
                      طباعة التقرير
                    </button>
                  </div>
                  <div className="table-wrap">
                    <table className="table">
                      <thead>
                        <tr>
                          <th>الحساب</th>
                          <th>المبلغ</th>
                        </tr>
                      </thead>
                      <tbody>
                        {center.accounts.map((a) => (
                          <tr key={a.code}>
                            <td>
                              {a.code} — {a.name}
                            </td>
                            <td>{fmtMoney(a.amount)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              ))
            )}
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="analytical_expenses"
          title="تحليل المصروفات حسب مركز التكلفة"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          sections={[
            {
              columns: ["مركز التكلفة / الحساب", "المبلغ"],
              rows: report.centers.flatMap((c) => [
                [c.name, fmtMoney(c.total)],
                ...c.accounts.map((a) => [`${a.code} — ${a.name}`, fmtMoney(a.amount)]),
              ]),
              totalRow: ["الإجمالي العام", fmtMoney(report.grand_total)],
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}

    </div>
  );
}
