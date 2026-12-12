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
import { monthStart, today } from "../commercial";
import { ReportExport } from "../../components/ReportExport";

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
            <input
              type="date"
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
            />
          </label>
          <label className="field">
            <span>إلى</span>
            <input
              type="date"
              value={dateTo}
              onChange={(e) => setDateTo(e.target.value)}
            />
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
    </div>
  );
}
