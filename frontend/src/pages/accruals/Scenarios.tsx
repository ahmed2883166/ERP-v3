/**
 * سيناريوهات المقدم والمستحق — تقريران من الخادم بلا أي بيانات محلية:
 *   1) مطابقة المقدمات: المدفوع/المستهلك/المتبقي مقابل رصيد حساب الأصل 1300.
 *   2) أعمار المقدمات وفصل المتداول/غير المتداول.
 * التقريران على مستوى الشركة (تقارير شركة لا تقرير فرع)، فالوصول لمن يرى
 * كل الفروع — ومن لا يملكها يحصل على رسالة واضحة لا شاشة فاضية.
 */
import { accrualsApi, fmtMoney, type PrepaymentAging, type PrepaymentReconciliation } from "../../api";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad } from "../../components/ui";

function isForbidden(message: string | null): boolean {
  if (!message) return false;
  return /403|صلاحي|مصرَّح|مصرح|فروع/i.test(message);
}

const STATUS_LABELS: Record<string, string> = {
  ACTIVE: "نشط",
  COMPLETED: "مكتمل",
  REVERSED: "معكوس",
};

export default function Scenarios() {
  const rec = useLoad<PrepaymentReconciliation>(() => accrualsApi.prepayments.reconciliation(), []);
  const age = useLoad<PrepaymentAging>(() => accrualsApi.prepayments.aging(), []);

  const recForbidden = isForbidden(rec.error);
  const ageForbidden = isForbidden(age.error);

  return (
    <div className="page">
      <PageHeader
        title="سيناريوهات المقدم والمستحق"
        subtitle="مطابقة المقدمات مع دفتر الأصل، وأعمارها مع فصل المتداول عن غير المتداول — أرقام الخادم كما هي."
      />

      <Card title="مطابقة المقدمات مقابل حساب الأصل 1300">
        {rec.loading && <Loading />}
        {rec.error && !recForbidden && <ErrorBox message={rec.error} />}
        {recForbidden && (
          <div className="error-box">
            تقرير المطابقة على مستوى الشركة ويحتاج صلاحية «كل الفروع» (branch:all). اطلب من مدير
            النظام منحك إياها لعرضه.
          </div>
        )}
        {rec.data && (
          <>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>المقدم</th>
                    <th>تاريخ الدفع</th>
                    <th>الشهور</th>
                    <th>الإجمالي</th>
                    <th>المستهلك</th>
                    <th>المتبقي</th>
                    <th>الحالة</th>
                  </tr>
                </thead>
                <tbody>
                  {rec.data.rows.map((row) => (
                    <tr key={row.id}>
                      <td>{row.description}</td>
                      <td>{row.record_date}</td>
                      <td>
                        {row.months_amortized}/{row.months}
                      </td>
                      <td className="num">{fmtMoney(row.total_amount)}</td>
                      <td className="num">{fmtMoney(row.amortized_amount)}</td>
                      <td className="num">{fmtMoney(row.remaining_balance)}</td>
                      <td>{STATUS_LABELS[row.status] ?? row.status}</td>
                    </tr>
                  ))}
                  {rec.data.rows.length === 0 && (
                    <tr>
                      <td colSpan={7}>لا مقدمات مسجلة على هذه الشركة.</td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>

            <div className="kpi-row">
              <div className="kpi">
                <span>إجمالي المقدمات</span>
                <strong className="num">{fmtMoney(rec.data.totals.total_amount)}</strong>
              </div>
              <div className="kpi">
                <span>المستهلك</span>
                <strong className="num">{fmtMoney(rec.data.totals.amortized_amount)}</strong>
              </div>
              <div className="kpi">
                <span>المتبقي على المقدمات المفتوحة</span>
                <strong className="num">{fmtMoney(rec.data.totals.remaining_balance)}</strong>
              </div>
              <div className="kpi">
                <span>المعكوس (خارج المتبقي)</span>
                <strong className="num">{fmtMoney(rec.data.totals.reversed_amount)}</strong>
              </div>
              <div className="kpi">
                <span>رصيد دفتر الأصل 1300 (من ميزان المراجعة)</span>
                <strong className="num">{fmtMoney(rec.data.ledger_balance)}</strong>
              </div>
              <div className="kpi">
                <span>الفرق</span>
                <strong className="num">{fmtMoney(rec.data.difference)}</strong>
              </div>
              <div className="kpi">
                <span>المطابقة</span>
                <strong>
                  <StatusBadge tone={rec.data.balanced ? "green" : "red"}>
                    {rec.data.balanced ? "مطابق" : "غير مطابق"}
                  </StatusBadge>
                </strong>
              </div>
            </div>
            <p className="muted">{rec.data.note_ar}</p>
          </>
        )}
      </Card>

      <Card title="أعمار المقدمات — متداول وغير متداول">
        {age.loading && <Loading />}
        {age.error && !ageForbidden && <ErrorBox message={age.error} />}
        {ageForbidden && (
          <div className="error-box">
            تقرير الأعمار على مستوى الشركة ويحتاج صلاحية «كل الفروع» (branch:all). اطلب من مدير
            النظام منحك إياها لعرضه.
          </div>
        )}
        {age.data && (
          <>
            <p className="muted">تاريخ التقرير: {age.data.as_of}</p>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>المقدم</th>
                    <th>شهر البداية</th>
                    <th>شهور متبقية</th>
                    <th>المتبقي</th>
                    <th>متداول (خلال ١٢ شهرًا)</th>
                    <th>غير متداول</th>
                  </tr>
                </thead>
                <tbody>
                  {age.data.rows.map((row) => (
                    <tr key={row.id}>
                      <td>{row.description}</td>
                      <td>{row.start_month}</td>
                      <td>{row.months_left}</td>
                      <td className="num">{fmtMoney(row.remaining_balance)}</td>
                      <td className="num">{fmtMoney(row.current_amount)}</td>
                      <td className="num">{fmtMoney(row.non_current_amount)}</td>
                    </tr>
                  ))}
                  {age.data.rows.length === 0 && (
                    <tr>
                      <td colSpan={6}>لا مقدمات نشطة على هذه الشركة.</td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>

            <div className="kpi-row">
              <div className="kpi">
                <span>المتبقي</span>
                <strong className="num">{fmtMoney(age.data.totals.remaining_balance)}</strong>
              </div>
              <div className="kpi">
                <span>متداول</span>
                <strong className="num">{fmtMoney(age.data.totals.current_amount)}</strong>
              </div>
              <div className="kpi">
                <span>غير متداول</span>
                <strong className="num">{fmtMoney(age.data.totals.non_current_amount)}</strong>
              </div>
              <div className="kpi">
                <span>٠–٣ شهور</span>
                <strong className="num">{fmtMoney(age.data.buckets["0_3"])}</strong>
              </div>
              <div className="kpi">
                <span>٣–٦ شهور</span>
                <strong className="num">{fmtMoney(age.data.buckets["3_6"])}</strong>
              </div>
              <div className="kpi">
                <span>٦–١٢ شهرًا</span>
                <strong className="num">{fmtMoney(age.data.buckets["6_12"])}</strong>
              </div>
              <div className="kpi">
                <span>أكثر من ١٢ شهرًا</span>
                <strong className="num">{fmtMoney(age.data.buckets.over_12)}</strong>
              </div>
            </div>
            <p className="muted">{age.data.note_ar}</p>
          </>
        )}
      </Card>
    </div>
  );
}
