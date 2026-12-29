// لوحة الاستحقاقات — «اللي جاي» في بطاقة واحدة على الرئيسية.
//
// الأرقام كلها من `/alerts/dues/`: الخادم يجمعها من مستندات البرنامج نفسها
// (شيكات، أقساط عربيات، أقساط مستحقات، التزامات نقدية، عهد، ضرائب، تأمينات)
// مقسّمة بالاستحقاق. الشاشة لا تحسب مبلغًا ولا تجمّع صفًا — تعرض فقط.
import { Link } from "react-router-dom";
import { apiGet, fmtMoney } from "../api";
import { Card, Loading, useLoad } from "../components/ui";

interface DueRow {
  kind: string;
  kind_label: string;
  title: string;
  detail: string;
  amount: number | string | null;
  due_date: string;
  due_date_ar: string;
  days: number;
  direction: string;
  link: string;
}

interface DueBucket {
  key: "overdue" | "today" | "week" | "month";
  label: string;
  count: number;
  amount: number | string;
  rows: DueRow[];
}

interface DueBoardData {
  as_of: string;
  horizon_days: number;
  total: { count: number; amount: number | string };
  buckets: DueBucket[];
}

/** أقصى صفوف لكل مجموعة في البطاقة — الباقي سطر «+ N» كي تبقى اللوحة نظرة واحدة. */
const MAX_ROWS_PER_BUCKET = 6;

/** نص الأيام تحت التاريخ: متأخر كام يوم / النهاردة / بكرة / بعد كام يوم. */
function daysLabel(days: number): string {
  if (days < 0) return `متأخر ${Math.abs(days)} يوم`;
  if (days === 0) return "النهاردة";
  if (days === 1) return "بكرة";
  return `بعد ${days} يوم`;
}

export function DuesBoardCard({ companyId, branch }: { companyId: number | null; branch?: string | null }) {
  const q = new URLSearchParams();
  if (companyId) q.set("company", String(companyId));
  if (branch) q.set("branch", branch);
  const dues = useLoad<DueBoardData>(() => apiGet<DueBoardData>(`/alerts/dues/?${q.toString()}`), [
    companyId,
    branch,
  ]);

  if (dues.loading) return <Loading />;
  // فشل التحميل لا يُسقط اللوحة كلها: سطر واضح بدل بطاقة فارغة صامتة.
  if (dues.error) {
    return (
      <Card title="الاستحقاقات — اللي جاي">
        <p className="muted">تعذّر تحميل الاستحقاقات لحسابك — قد لا تملك صلاحية عرضها.</p>
      </Card>
    );
  }
  if (!dues.data) return null;
  const data = dues.data;
  const total = data.total ?? { count: 0, amount: 0 };

  return (
    <Card title="الاستحقاقات — اللي جاي">
      <p className="dash-card-sub">
        {total.count === 0
          ? `مفيش حاجة مستحقة خلال ${data.horizon_days} يوم.`
          : `${total.count} مستند بإجمالي ${fmtMoney(total.amount)} خلال ${data.horizon_days} يوم`}
      </p>
      {data.buckets.map((bucket) =>
        bucket.count === 0 ? null : (
          <section key={bucket.key} className={`dues-group dues-group-${bucket.key}`}>
            <header className="dues-group-head">
              <span className="dues-dot" aria-hidden="true" />
              <strong>{bucket.label}</strong>
              <span className="muted">{bucket.count} مستند</span>
              <span className="dues-group-total">{fmtMoney(bucket.amount)}</span>
            </header>
            <div className="table-wrap">
              <table className="table table--dense dues-table">
                <thead>
                  <tr>
                    <th>المستند</th>
                    <th className="dues-col-date">الاستحقاق</th>
                    <th className="dash-num">المبلغ</th>
                  </tr>
                </thead>
                <tbody>
                  {bucket.rows.slice(0, MAX_ROWS_PER_BUCKET).map((row) => (
                    <tr key={`${row.kind}-${row.link}-${row.due_date}-${row.title}`}>
                      <td className="dues-doc">
                        <Link to={row.link} className="dues-doc-link">
                          <span className={`dues-kind dues-kind-${row.direction}`}>{row.kind_label}</span>
                          <span className="dues-doc-title">{row.title}</span>
                        </Link>
                        {row.detail && <div className="dues-doc-detail">{row.detail}</div>}
                      </td>
                      <td className="dues-col-date">
                        <div>{row.due_date_ar}</div>
                        <div className="dues-days">{daysLabel(row.days)}</div>
                      </td>
                      <td className="dash-num dues-amount">
                        {row.amount == null ? "—" : fmtMoney(row.amount)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {bucket.rows.length > MAX_ROWS_PER_BUCKET && (
              <p className="dues-more">
                + {bucket.rows.length - MAX_ROWS_PER_BUCKET} مستند آخر في «{bucket.label}» — الإجمالي فوق
                بالكامل
              </p>
            )}
          </section>
        ),
      )}
    </Card>
  );
}
