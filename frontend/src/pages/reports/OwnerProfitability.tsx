// ربحية أصحاب العربيات: إيراد البوالص وربح الشركة، ثم صافي التسوية
// (محتجَز/عهد/مطالبات/دفعات مقدمة/مصروفات) والصافي المدفوع فعليًا.
import { useState, type ReactNode } from "react";
import { apiGet, companyIdOf, fmtMoney, type Partner } from "../../api";
import { useAuth } from "../../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { type DataTableColumn } from "../../components/ui";
import { EmptyState } from "../../components/EmptyState";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";

interface OwnerProfitRow {
  owner_id: number;
  owner_name: string;
  waybills: number;
  client_revenue: string;
  owner_entitlement: string;
  company_profit: string;
  margin_pct: string;
  settlements: number;
  settled_gross: string;
  commission_total: string;
  withholding: string;
  custody: string;
  claims: string;
  advances: string;
  owner_extras: string;
  net_computed: string;
  net_paid: string;
  settlement_difference: string;
  unsettled_waybills: number;
  unsettled_nominal: string;
}

interface OwnerProfitabilityData {
  date_from: string;
  date_to: string;
  count: number;
  rows: OwnerProfitRow[];
  totals: {
    client_revenue: string;
    owner_entitlement: string;
    company_profit: string;
    settled_gross: string;
    commission_total: string;
    withholding: string;
    custody: string;
    claims: string;
    advances: string;
    owner_extras: string;
    net_computed: string;
    net_paid: string;
    settlement_difference: string;
    unsettled_nominal: string;
    waybills: number;
    settlements: number;
    unsettled_waybills: number;
    owners: number;
  };
  total_margin_pct: string;
  loss_owners: number;
  basis_ar: string;
  read_only: boolean;
}

export function OwnerProfitabilityPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });
  // فلتر صاحب عربية واحد: الشاشة دي بقت المالك الوحيد لأرباح أصحاب
  // العربيات (٢٧/١٢) بعد ما اتشال جدول الأرصدة من تقارير النقل.
  const [ownerId, setOwnerId] = useState("");
  const [appliedOwner, setAppliedOwner] = useState("");
  const owners = useLoad<Partner[]>(
    () => apiGet<Partner[]>(`/partners/suppliers/?company=${companyId ?? 0}`),
    [companyId],
  );

  const rep = useLoad<OwnerProfitabilityData>(
    () =>
      apiGet<OwnerProfitabilityData>(
        `/reports/owner-profitability/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}${
          appliedOwner ? `&owner=${appliedOwner}` : ""
        }`,
      ),
    [companyId, applied.from, applied.to, appliedOwner],
  );
  const report = rep.data;

  const [wide] = useState(false);
  // القاعدة: «مين / كام / الصافي» على الشاشة، والوسطاء في سطر تفاصيل.
  const keepKeys = ["owner_name", "client_revenue", "net_paid"];
  const allColumns: DataTableColumn<OwnerProfitRow>[] = [
                  { key: "owner_name", header: "صاحب العربية", emphasis: "name", render: (row) => row.owner_name },
                  { key: "waybills", header: "بوالص", numeric: true, render: (row) => row.waybills },
                  {
                    key: "client_revenue",
                    header: "إيراد النقل",
                    numeric: true,
                    render: (row) => fmtMoney(row.client_revenue),
                  },
                  {
                    key: "owner_entitlement",
                    header: "مستحق الصاحب",
                    numeric: true,
                    render: (row) => fmtMoney(row.owner_entitlement),
                  },
                  {
                    key: "company_profit",
                    header: "ربح الشركة",
                    numeric: true,
                    render: (row) => fmtMoney(row.company_profit),
                  },
                  {
                    key: "margin_pct",
                    header: "الهامش %",
                    numeric: true,
                    render: (row) =>
                      `${Number(row.margin_pct).toLocaleString("en-US", {
                        minimumFractionDigits: 2,
                        maximumFractionDigits: 2,
                      })}%`,
                  },
                  { key: "withholding", header: "محتجَز", numeric: true, render: (row) => fmtMoney(row.withholding) },
                  { key: "custody", header: "عهد", numeric: true, render: (row) => fmtMoney(row.custody) },
                  { key: "claims", header: "مطالبات", numeric: true, render: (row) => fmtMoney(row.claims) },
                  { key: "advances", header: "دفعات مقدمة", numeric: true, render: (row) => fmtMoney(row.advances) },
                  { key: "net_paid", header: "صافي مدفوع", numeric: true, render: (row) => fmtMoney(row.net_paid) },
                  {
                    key: "unsettled_waybills",
                    header: "غير مسوّى",
                    numeric: true,
                    render: (row) => row.unsettled_waybills,
                  },
  ];
  const allFooter: ReactNode[] = report ? [
                  "الإجمالي",
                  report.totals.waybills,
                  fmtMoney(report.totals.client_revenue),
                  fmtMoney(report.totals.owner_entitlement),
                  fmtMoney(report.totals.company_profit),
                  `${Number(report.total_margin_pct).toLocaleString("en-US")}%`,
                  fmtMoney(report.totals.withholding),
                  fmtMoney(report.totals.custody),
                  fmtMoney(report.totals.claims),
                  fmtMoney(report.totals.advances),
                  fmtMoney(report.totals.net_paid),
                  report.totals.unsettled_waybills,
  ] : [];
  const columns = wide ? allColumns : allColumns.filter((column) => keepKeys.includes(column.key));
  const footer = wide ? allFooter : allFooter.filter((_, index) => keepKeys.includes(allColumns[index].key));


  return (
    <div>
      <PageHeader
        title="ربحية أصحاب العربيات"
        subtitle="إيراد النقل وربح الشركة لكل صاحب عربية، وصافي تسويته بالخصومات المطبقة"
      />
      <Card title="الفلاتر">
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
            <span>صاحب العربية</span>
            <select value={ownerId} onChange={(e) => setOwnerId(e.target.value)}>
              <option value="">كل أصحاب العربيات</option>
              {(owners.data ?? []).map((owner) => (
                <option key={owner.id} value={String(owner.id)}>
                  {owner.name}
                </option>
              ))}
            </select>
          </label>
          <div className="form-actions">
            <Button
              variant="primary"
              type="button"
              onClick={() => {
                setApplied({ from: dateFrom, to: dateTo });
                setAppliedOwner(ownerId);
              }}
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="ربحية أصحاب العربيات">
        <ReportToolbar
          path="/reports/owner-profitability/"
          query={`company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`}
          disabled={!report}
          onPrint={() => setShowPrint(true)}
        />
        {report?.basis_ar?.trim() ? <div className="notice-box">{report.basis_ar}</div> : null}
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
                <span>عدد الأصحاب</span>
                <strong>{Number(report.count).toLocaleString("en-US")}</strong>
              </div>
              <div className="kpi">
                <span>إيراد النقل</span>
                <strong>{fmtMoney(report.totals.client_revenue)}</strong>
              </div>
              <div className="kpi">
                <span>ربح الشركة</span>
                <strong>{fmtMoney(report.totals.company_profit)}</strong>
              </div>
              <div className="kpi">
                <span>هامش الربح</span>
                <strong>{Number(report.total_margin_pct).toLocaleString("en-US")}%</strong>
              </div>
              <div className="kpi">
                <span>صافي المدفوع</span>
                <strong>{fmtMoney(report.totals.net_paid)}</strong>
              </div>
              <div className="kpi">
                <span>بوالص غير مسوّاة</span>
                <strong>{Number(report.totals.unsettled_waybills).toLocaleString("en-US")}</strong>
              </div>
            </div>

            {report.rows.length === 0 ? (
              <p className="muted">لا توجد حركة في الفترة.</p>
            ) : (
              <DataTable
                searchable={false}
                columns={wide ? allColumns : columns}
                renderDetailRow={
                  wide
                    ? undefined
                    : (row) => (
                        <div className="report-detail-row">
                          <span><span className="muted">مستحق الصاحب: </span>{fmtMoney(row.owner_entitlement)}</span>
                          <span><span className="muted">ربح الشركة: </span>{fmtMoney(row.company_profit)}</span>
                          <span><span className="muted">الهامش: </span>{Number(row.margin_pct).toLocaleString("en-US")}%</span>
                          <span className="report-detail-row__sub">
                            <span>بوالص: {String(row.waybills)}</span>
                            <span>محتجَز: {fmtMoney(row.withholding)}</span>
                            <span>عهد: {fmtMoney(row.custody)}</span>
                            <span>مطالبات: {fmtMoney(row.claims)}</span>
                            <span>دفعات مقدمة: {fmtMoney(row.advances)}</span>
                            <span>غير مسوّى: {String(row.unsettled_waybills)}</span>
                          </span>
                        </div>
                      )
                }
                rows={report.rows}
                rowKey={(row) => row.owner_id}
                footer={wide ? allFooter : footer}
              />
            )}

            <div className="notice-box">
              فرق التسوية المعلن (محسوب − مدفوع): {fmtMoney(report.totals.settlement_difference)} — قيمة البوالص غير
              المسوّاة الاسمية: {fmtMoney(report.totals.unsettled_nominal)} — أصحاب بخسارة:{" "}
              {Number(report.loss_owners).toLocaleString("en-US")}.
            </div>
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="owner_profitability"
          title="ربحية أصحاب العربيات"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note={report.basis_ar}
          sections={[
            {
              columns: [
                "صاحب العربية",
                "بوالص",
                "إيراد النقل",
                "مستحق الصاحب",
                "ربح الشركة",
                "الهامش %",
                "محتجَز",
                "عهد",
                "مطالبات",
                "دفعات مقدمة",
                "صافي مدفوع",
                "غير مسوّى",
              ],
              rows: report.rows.map((row) => [
                row.owner_name,
                String(row.waybills),
                fmtMoney(row.client_revenue),
                fmtMoney(row.owner_entitlement),
                fmtMoney(row.company_profit),
                Number(row.margin_pct).toLocaleString("en-US", {
                  minimumFractionDigits: 2,
                  maximumFractionDigits: 2,
                }),
                fmtMoney(row.withholding),
                fmtMoney(row.custody),
                fmtMoney(row.claims),
                fmtMoney(row.advances),
                fmtMoney(row.net_paid),
                String(row.unsettled_waybills),
              ]),
              totalRow: [
                "الإجمالي",
                String(report.totals.waybills),
                fmtMoney(report.totals.client_revenue),
                fmtMoney(report.totals.owner_entitlement),
                fmtMoney(report.totals.company_profit),
                Number(report.total_margin_pct).toLocaleString("en-US"),
                fmtMoney(report.totals.withholding),
                fmtMoney(report.totals.custody),
                fmtMoney(report.totals.claims),
                fmtMoney(report.totals.advances),
                fmtMoney(report.totals.net_paid),
                String(report.totals.unsettled_waybills),
              ],
              numericFrom: 1,
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
