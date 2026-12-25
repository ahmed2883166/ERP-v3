// المخزون الراكد: أصناف برصيد لم تتحرك منذ عدد أيام يختاره المستخدم.
// القراءة من تقرير المخزون نفسه (نفس التكلفة ونفس تعريف آخر حركة) —
// لا تقييم ثانٍ ولا قيد تخفيض: المخصص قرار محاسبي.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { fmtDateDMY } from "../../dates";
import { fmtDateArLong } from "../../datesAr";
import { today } from "../commercial";

interface DeadStockRow {
  product_id: number;
  product_name: string;
  sku: string;
  branch_name: string;
  warehouse_id: number | null;
  warehouse_name: string | null;
  quantity: string;
  unit_cost: string | null;
  value: string | null;
  last_movement_date: string | null;
  days_since_last_movement: number | null;
  age_bucket: string;
}

interface DeadStockBucket {
  key: string;
  label_ar: string;
  count: number;
  quantity: string;
  value: string | null;
}

interface DeadStockData {
  as_of: string | null;
  threshold_days: number;
  count: number;
  inventory_items: number;
  total_quantity: string;
  total_value: string | null;
  inventory_value: string | null;
  share_pct: string | null;
  rows: DeadStockRow[];
  buckets: DeadStockBucket[];
  cost_basis_ar: string;
  note_ar: string;
  read_only: boolean;
}

const THRESHOLDS = [30, 60, 90, 180, 365, 730];

function bucketLabel(row: DeadStockRow): string {
  if (row.days_since_last_movement == null) return "بلا حركة مسجّلة";
  return `${Number(row.days_since_last_movement).toLocaleString("en-US")} يومًا`;
}

export function DeadStockPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [asOf, setAsOf] = useState(today());
  const [days, setDays] = useState(90);
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState({ asOf: today(), days: 90 });

  const rep = useLoad<DeadStockData>(
    () =>
      apiGet<DeadStockData>(
        `/reports/dead-stock/?company=${companyId}&as_of=${applied.asOf}&days=${applied.days}`,
      ),
    [companyId, applied.asOf, applied.days],
  );
  const report = rep.data;

  return (
    <div>
      <PageHeader
        title="المخزون الراكد"
        subtitle="أصناف برصيد لم تتحرك منذ المدة المختارة — بقيمتها ونسبتها من المخزون"
      />
      <Card title="الفلاتر">
        <div className="form-grid">
          <label className="field">
            <span>تاريخ التقرير</span>
            <DateInput value={asOf} onChange={setAsOf} />
          </label>
          <label className="field">
            <span>بلا حركة منذ</span>
            <select value={days} onChange={(event) => setDays(Number(event.target.value))}>
              {THRESHOLDS.map((value) => (
                <option key={value} value={value}>
                  {value.toLocaleString("en-US")} يومًا
                </option>
              ))}
            </select>
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => setApplied({ asOf, days })}>
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="الأصناف الراكدة">
        <ReportToolbar
          path="/reports/dead-stock/"
          query={`company=${companyId}&as_of=${applied.asOf}&days=${applied.days}`}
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
                <span>عدد الأصناف الراكدة</span>
                <strong>{Number(report.count).toLocaleString("en-US")}</strong>
              </div>
              <div className="kpi">
                <span>قيمة المخزون الراكد</span>
                <strong>{report.total_value == null ? "—" : fmtMoney(report.total_value)}</strong>
              </div>
              <div className="kpi">
                <span>نسبة الراكد من المخزون</span>
                <strong>{report.share_pct == null ? "—" : `${report.share_pct}%`}</strong>
              </div>
              <div className="kpi">
                <span>قيمة المخزون كله</span>
                <strong>{report.inventory_value == null ? "—" : fmtMoney(report.inventory_value)}</strong>
              </div>
            </div>

            <div className="sub-block">
              <h3 className="sub-title">توزيع الفئات العمرية</h3>
              <DataTable
                columns={[
                  {
                    key: "label_ar",
                    header: "الفئة العمرية",
                    text: true,
                    render: (bucket) => bucket.label_ar,
                  },
                  {
                    key: "count",
                    header: "عدد الأصناف",
                    numeric: true,
                    render: (bucket) => Number(bucket.count).toLocaleString("en-US"),
                  },
                  {
                    key: "quantity",
                    header: "الكمية",
                    numeric: true,
                    render: (bucket) => Number(bucket.quantity).toLocaleString("en-US"),
                  },
                  {
                    key: "value",
                    header: "القيمة",
                    numeric: true,
                    render: (bucket) => (bucket.value == null ? "—" : fmtMoney(bucket.value)),
                  },
                ]}
                rows={report.buckets}
                rowKey={(bucket) => bucket.key}
                searchable={false}
              />
            </div>

            {report.rows.length === 0 ? (
              <p className="muted">لا توجد بيانات بعد.</p>
            ) : (
              <div className="sub-block">
                <h3 className="sub-title">تفاصيل الأصناف الراكدة</h3>
                <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>الصنف</th>
                      <th>الكود</th>
                      <th>الفرع</th>
                      <th>المخزن</th>
                      <th className="num">الكمية</th>
                      <th className="num">تكلفة الوحدة</th>
                      <th className="num">القيمة</th>
                      <th>آخر حركة</th>
                      <th className="num">مدة الركود</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.rows.map((row) => (
                      <tr key={`${row.product_id}-${row.warehouse_id ?? "none"}`}>
                        <td>{row.product_name}</td>
                        <td className="nowrap">{row.sku || "—"}</td>
                        <td>{row.branch_name}</td>
                        <td>{row.warehouse_name || "—"}</td>
                        <td className="num">{Number(row.quantity).toLocaleString("en-US")}</td>
                        <td className="num">{row.unit_cost == null ? "—" : fmtMoney(row.unit_cost)}</td>
                        <td className="num">{row.value == null ? "—" : fmtMoney(row.value)}</td>
                        <td className="nowrap">
                          {row.last_movement_date ? fmtDateDMY(row.last_movement_date) : "—"}
                        </td>
                        <td className="num">{bucketLabel(row)}</td>
                      </tr>
                    ))}
                  </tbody>
                  <tfoot>
                    <tr>
                      <td>الإجمالي</td>
                      <td />
                      <td />
                      <td />
                      <td className="num">{Number(report.total_quantity).toLocaleString("en-US")}</td>
                      <td />
                      <td className="num">
                        {report.total_value == null ? "—" : fmtMoney(report.total_value)}
                      </td>
                      <td />
                      <td />
                    </tr>
                  </tfoot>
                </table>
                </div>
              </div>
            )}
            <p className="muted">{report.cost_basis_ar}</p>
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="dead_stock"
          title="المخزون الراكد"
          period={report.as_of ? fmtDateArLong(report.as_of) : undefined}
          note={report.note_ar}
          sections={[
            {
              title: `بلا حركة منذ ${report.threshold_days} يومًا`,
              columns: [
                "الصنف",
                "الكود",
                "الفرع",
                "المخزن",
                "الكمية",
                "تكلفة الوحدة",
                "القيمة",
                "آخر حركة",
                "مدة الركود",
              ],
              rows: report.rows.map((row) => [
                row.product_name,
                row.sku || "—",
                row.branch_name,
                row.warehouse_name || "—",
                Number(row.quantity).toLocaleString("en-US"),
                row.unit_cost == null ? "—" : fmtMoney(row.unit_cost),
                row.value == null ? "—" : fmtMoney(row.value),
                row.last_movement_date ? fmtDateDMY(row.last_movement_date) : "—",
                bucketLabel(row),
              ]),
              totalRow: [
                "الإجمالي",
                "",
                "",
                "",
                Number(report.total_quantity).toLocaleString("en-US"),
                "",
                report.total_value == null ? "—" : fmtMoney(report.total_value),
                "",
                "",
              ],
              numericFrom: 4,
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
