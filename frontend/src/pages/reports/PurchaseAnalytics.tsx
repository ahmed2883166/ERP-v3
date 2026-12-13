// تحليلات المشتريات (الحزمة ب): حسب المورّد / حسب المنتج والتصنيف /
// تباين الأسعار / الالتزام بالتوريد / أكبر الموردين — من الفواتير
// والأوامر المرحّلة فقط.
import { useState } from "react";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  type PurchaseAnalytics,
} from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { monthStart, today } from "../commercial";
import { ReportExport } from "../../components/ReportExport";
import { DateInput } from "../../components/DateInput";

import { fmtDateDMY } from "../../dates";
type Tab = "supplier" | "product" | "variance" | "ontime" | "top";

const TABS: { key: Tab; label: string; path: string }[] = [
  { key: "supplier", label: "حسب المورّد", path: "purchase-by-supplier" },
  { key: "product", label: "حسب المنتج", path: "purchase-by-product" },
  { key: "variance", label: "تباين الأسعار", path: "purchase-price-variance" },
  { key: "ontime", label: "الالتزام بالتوريد", path: "purchase-on-time-delivery" },
  { key: "top", label: "أكبر الموردين", path: "top-suppliers" },
];

export default function PurchaseAnalyticsPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);

  const [tab, setTab] = useState<Tab>("supplier");
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());

  const path = TABS.find((t) => t.key === tab)!.path;
  const url = `/reports/${path}/?company=${companyId}&date_from=${dateFrom}&date_to=${dateTo}`;
  const data = useLoad<PurchaseAnalytics>(() => apiGet<PurchaseAnalytics>(url), [
    companyId,
    tab,
    dateFrom,
    dateTo,
  ]);

  return (
    <div>
      <PageHeader
        title="تحليلات المشتريات"
        subtitle="مشتريات الفترة حسب المورّد والمنتج، تباين الأسعار عن آخر سعر شراء، والالتزام بمواعيد التوريد"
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
        </div>

        <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", marginTop: "0.75rem" }}>
          <ReportExport
            path={`/reports/${path}/`}
            query={`company=${companyId}&date_from=${dateFrom}&date_to=${dateTo}`}
            disabled={!data.data}
          />
        </div><div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", marginTop: "0.75rem" }}>
          {TABS.map((t) => (
            <button
              key={t.key}
              className={`btn ${tab === t.key ? "btn-primary" : ""}`}
              onClick={() => setTab(t.key)}
            >
              {t.label}
            </button>
          ))}
        </div>
      </Card>

      <Card title={TABS.find((t) => t.key === tab)!.label}>
        {data.loading ? (
          <Loading />
        ) : data.error ? (
          <ErrorBox message={data.error} />
        ) : tab === "variance" ? (
          <VarianceTable data={data.data} />
        ) : tab === "ontime" ? (
          <OnTimeTable data={data.data} />
        ) : (
          <SummaryTable data={data.data} tab={tab} />
        )}
      </Card>
    </div>
  );
}

function SummaryTable({ data, tab }: { data?: PurchaseAnalytics | null; tab: Tab }) {
  const rows = data?.rows ?? [];
  if (rows.length === 0) return <p className="muted">لا توجد بيانات في هذه الفترة.</p>;
  return (
    <>
      <p>
        الإجمالي: <strong>{data?.grand_total ? fmtMoney(Number(data.grand_total)) : "—"}</strong>
      </p>
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              {tab === "supplier" && (
                <>
                  <th>المورّد</th>
                  <th>عدد الفواتير</th>
                </>
              )}
              {tab === "product" && (
                <>
                  <th>المنتج</th>
                  <th>التصنيف</th>
                  <th>الكمية</th>
                </>
              )}
              <th>الإجمالي</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                {tab === "supplier" && (
                  <>
                    <td>{r.supplier_name ?? "—"}</td>
                    <td>{r.invoice_count ?? "—"}</td>
                  </>
                )}
                {tab === "product" && (
                  <>
                    <td>{r.product_name ?? "—"}</td>
                    <td>{r.category ?? "—"}</td>
                    <td>{r.quantity ?? "—"}</td>
                  </>
                )}
                <td>{fmtMoney(Number(r.total))}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function VarianceTable({ data }: { data?: PurchaseAnalytics | null }) {
  const rows = data?.rows ?? [];
  if (rows.length === 0) return <p className="muted">لا توجد بنود أوامر شراء بمرجع سعر سابق في هذه الفترة.</p>;
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th>الأمر</th>
            <th>التاريخ</th>
            <th>المورّد</th>
            <th>المنتج</th>
            <th>السعر السابق</th>
            <th>السعر الجديد</th>
            <th>التباين %</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => {
            const v = Number(r.variance_percent ?? 0);
            return (
              <tr key={i}>
                <td>{r.order_number ?? "—"}</td>
                <td className="nowrap">{fmtDateDMY(r.order_date)}</td>
                <td>{r.supplier_name ?? "—"}</td>
                <td>{r.product_name ?? "—"}</td>
                <td>{fmtMoney(Number(r.old_price ?? 0))}</td>
                <td>{fmtMoney(Number(r.new_price ?? 0))}</td>
                <td style={{ color: v > 0 ? "var(--danger, red)" : v < 0 ? "green" : undefined }}>
                  {v > 0 ? "+" : ""}
                  {v}%
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function OnTimeTable({ data }: { data?: PurchaseAnalytics | null }) {
  const rows = data?.rows ?? [];
  return (
    <>
      <p>
        عدد الأوامر المستلمة: <strong>{data?.order_count ?? 0}</strong> — في الموعد (≤ 7 أيام):{" "}
        <strong>{data?.on_time_count ?? 0}</strong> — متأخرة:{" "}
        <strong>{data?.late_count ?? 0}</strong> — متوسط مدة الاستلام:{" "}
        <strong>{data?.avg_days_to_receive ?? "—"} يوم</strong>
      </p>
      {rows.length === 0 ? (
        <p className="muted">لا توجد أوامر مستلمة في هذه الفترة.</p>
      ) : (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>الأمر</th>
                <th>التاريخ</th>
                <th>المورّد</th>
                <th>تاريخ أول استلام</th>
                <th>مدة الاستلام (يوم)</th>
                <th>الحالة</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  <td>{r.order_number ?? "—"}</td>
                  <td className="nowrap">{fmtDateDMY(r.order_date)}</td>
                  <td>{r.supplier_name ?? "—"}</td>
                  <td className="nowrap">{fmtDateDMY(r.first_receipt_date)}</td>
                  <td>{r.days_to_receive ?? "—"}</td>
                  <td>{r.on_time ? "في الموعد" : "متأخر"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
