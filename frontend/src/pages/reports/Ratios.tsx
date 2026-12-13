// لوحة النسب المالية (المرحلة 7 — من النواة).
// سيولة وربحية ومديونية وكفاءة — الحالية مقابل سنة المقارنة، مع صيغة كل نسبة.
// الصفحة موصولة بالخادم عبر /reports/financial-ratios/ (مسار URL مباشر).
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";
import { ReportExport } from "../../components/ReportExport";
import { DateInput } from "../../components/DateInput";
import { fmtDateDMY } from "../../dates";

interface RatioItem {
  key: string;
  label_ar: string;
  category_ar: string;
  formula_ar: string;
  value: string | null;
  prior_value: string | null;
  change: string | null;
}

interface RatiosData {
  date_from: string;
  date_to: string;
  compare_year: number;
  prior_date_from: string;
  prior_date_to: string;
  days: number;
  components: Record<string, string>;
  prior_components: Record<string, string>;
  ratios: RatioItem[];
}

const COMPONENT_LABELS: Record<string, string> = {
  current_assets: "الأصول المتداولة",
  inventory: "المخزون",
  current_liabilities: "الخصوم المتداولة",
  total_assets: "إجمالي الأصول",
  total_liabilities: "إجمالي الخصوم",
  total_equity: "إجمالي حقوق الملكية",
  revenue: "الإيرادات",
  gross_profit: "مجمل الربح",
  net_income: "صافي الربح",
  cogs: "تكلفة البضاعة المباعة",
  receivables: "العملاء",
  payables: "الموردون",
};

function fmtRatio(v: string | null): string {
  if (v == null) return "—";
  const n = parseFloat(v);
  if (Number.isNaN(n)) return "—";
  return n.toFixed(4);
}

function fmtChange(v: string | null): string {
  if (v == null) return "—";
  const n = parseFloat(v);
  if (Number.isNaN(n)) return "—";
  return `${n > 0 ? "+" : ""}${n.toFixed(4)}`;
}

export default function RatiosPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const thisYear = new Date().getFullYear();
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [showPrint, setShowPrint] = useState(false);
  const [dateTo, setDateTo] = useState(today());
  const [compareYear, setCompareYear] = useState(thisYear - 1);
  const [applied, setApplied] = useState({
    from: monthStart(),
    to: today(),
    year: thisYear - 1,
  });
  const rep = useLoad<RatiosData>(
    () =>
      apiGet<RatiosData>(
        `/reports/ratios/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}&compare_year=${applied.year}`,
      ),
    [companyId, applied.from, applied.to, applied.year],
  );
  const categories = ["سيولة", "ربحية", "مديونية", "كفاءة"];
  return (
    <div>
      <PageHeader
        title="النسب المالية"
        subtitle="سيولة وربحية ومديونية وكفاءة — مقابل سنة المقارنة"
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
          <label className="field">
            <span>سنة المقارنة</span>
            <input
              type="number"
              value={compareYear}
              min={1900}
              max={2100}
              onChange={(e) => setCompareYear(parseInt(e.target.value, 10) || compareYear)}
            />
          </label>
          <div className="form-actions">
            <ReportExport
              path="/reports/ratios/"
              query={`company=${companyId}&date_from=${applied.from}&date_to=${applied.to}&compare_year=${applied.year}`}
              disabled={!rep.data}
            />
            <button
              className="btn btn-primary"
              type="button"
              onClick={() => setApplied({ from: dateFrom, to: dateTo, year: compareYear })}
            >
              عرض
            </button>
          </div>
        </div>
      </Card>
      <Card title="النسب">
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !rep.data ? (
          <p className="muted">لا توجد بيانات.</p>
        ) : (
          <>
            <p className="muted">
              الفترة: {fmtDateDMY(rep.data.date_from)} ← {fmtDateDMY(rep.data.date_to)} ({rep.data.days} يوم) — تقارن بـ{" "}
              {fmtDateDMY(rep.data.prior_date_from)} ← {fmtDateDMY(rep.data.prior_date_to)}
            </p>
            {categories.map((cat) => {
              const items = rep.data!.ratios.filter((r) => r.category_ar === cat);
              if (items.length === 0) return null;
              return (
                <div key={cat}>
                  <h3>{cat}</h3>
                  <div className="row-actions no-print" style={{ marginBottom: "0.75rem" }}>
                    <button type="button" className="btn btn-outline-secondary" onClick={() => setShowPrint(true)}>
                      طباعة التقرير
                    </button>
                  </div>
                  <div className="table-wrap">
                    <table className="table">
                      <thead>
                        <tr>
                          <th>النسبة</th>
                          <th>الصيغة</th>
                          <th>الحالية</th>
                          <th>السابقة</th>
                          <th>التغير</th>
                        </tr>
                      </thead>
                      <tbody>
                        {items.map((r) => (
                          <tr key={r.key}>
                            <td>
                              <strong>{r.label_ar}</strong>
                            </td>
                            <td className="muted">{r.formula_ar}</td>
                            <td>{fmtRatio(r.value)}</td>
                            <td>{fmtRatio(r.prior_value)}</td>
                            <td>{fmtChange(r.change)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              );
            })}
            <h3>المكوّنات</h3>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>البند</th>
                    <th>الحالي</th>
                    <th>السابق</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(COMPONENT_LABELS).map(([key, label]) => (
                    <tr key={key}>
                      <td>{label}</td>
                      <td>{fmtMoney(rep.data!.components[key])}</td>
                      <td>{fmtMoney(rep.data!.prior_components[key])}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="muted">
              «—» تعني أن النسبة غير محسوبة (المقام صفر — مثلًا لا خصوم متداولة أو لا إيرادات في الفترة).
            </p>
          </>
        )}
      </Card>
      {showPrint && rep.data && (
        <ReportPrint
          docType="ratios"
          title="النسب المالية التحليلية"
          period={fmtPeriodArLong(rep.data.date_from, rep.data.date_to)}
          note={`المقارنة مع سنة ${rep.data.compare_year}`}
          paper="a4-landscape"
          sections={[
            {
              columns: ["النسبة", "الصيغة", "القيمة الحالية", "القيمة السابقة", "التغير"],
              rows: rep.data.ratios.map((r) => [
                r.label_ar,
                r.formula_ar,
                r.value == null ? "—" : r.value,
                r.prior_value == null ? "—" : r.prior_value,
                r.change == null ? "—" : r.change,
              ]),
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}

    </div>
  );
}
