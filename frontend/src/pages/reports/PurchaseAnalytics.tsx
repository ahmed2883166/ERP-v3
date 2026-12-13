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
import { ReportEmpty } from "../../components/ReportEmpty";
import { monthStart, today } from "../commercial";
import { ReportExport } from "../../components/ReportExport";
import { ReportPrint } from "../../components/ReportPrint";
import { fmtPeriodArLong } from "../../datesAr";
import { fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";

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

  // ورقة واحدة بثلاثة أقسام: تُجلب الأقسام الثلاثة عند الطباعة فقط.
  const [printData, setPrintData] = useState<{
    supplier: PurchaseAnalytics;
    product: PurchaseAnalytics;
    ontime: PurchaseAnalytics;
  } | null>(null);
  const [printing, setPrinting] = useState(false);
  const openPrint = async () => {
    setPrinting(true);
    try {
      const query = `company=${companyId}&date_from=${dateFrom}&date_to=${dateTo}`;
      const [supplier, product, ontime] = await Promise.all([
        apiGet<PurchaseAnalytics>(`/reports/purchase-by-supplier/?${query}`),
        apiGet<PurchaseAnalytics>(`/reports/purchase-by-product/?${query}`),
        apiGet<PurchaseAnalytics>(`/reports/purchase-on-time-delivery/?${query}`),
      ]);
      setPrintData({ supplier, product, ontime });
    } finally {
      setPrinting(false);
    }
  };

  return (
    <div>
      <PageHeader
        title="تحليلات المشتريات"
        subtitle="مشتريات الفترة حسب المورّد والمنتج، تباين الأسعار عن آخر سعر شراء، والالتزام بمواعيد التوريد"
      />
      <div className="row-actions no-print" style={{ marginBottom: "0.75rem" }}>
        <button type="button" className="btn btn-outline-secondary" onClick={() => void openPrint()} disabled={printing}>
          {printing ? "جارٍ التجهيز…" : "طباعة التقرير"}
        </button>
      </div>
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
          <SummaryTable data={data.data} tab={tab} from={dateFrom} to={dateTo} />
        )}
      </Card>

      {printData && (
        <ReportPrint
          docType="purchase_analytics"
          title="تحليلات المشتريات"
          period={fmtPeriodArLong(printData.supplier.date_from, printData.supplier.date_to)}
          paper="a4-landscape"
          sections={[
            {
              title: "المشتريات حسب المورّد",
              columns: ["المورّد", "عدد الفواتير", "الإجمالي"],
              rows: printData.supplier.rows.map((r) => [
                r.supplier_name ?? "—",
                r.invoice_count ?? "—",
                fmtMoney(r.total),
              ]),
              totalRow: ["الإجمالي", "", fmtMoney(Number(printData.supplier.grand_total ?? 0))],
              numericFrom: 1,
            },
            {
              title: "المشتريات حسب المنتج",
              columns: ["المنتج", "التصنيف", "الكمية", "الإجمالي"],
              rows: printData.product.rows.map((r) => [
                r.product_name ?? "—",
                r.category ?? "—",
                r.quantity ?? "—",
                fmtMoney(r.total),
              ]),
              totalRow: ["الإجمالي", "", "", fmtMoney(Number(printData.product.grand_total ?? 0))],
              numericFrom: 2,
            },
            {
              title: "الالتزام بمواعيد الاستلام",
              columns: ["الأمر", "التاريخ", "المورّد", "أول استلام", "المدة (يوم)", "الحالة"],
              rows: printData.ontime.rows.map((r) => [
                r.order_number ?? "—",
                fmtDateDMY(r.order_date),
                r.supplier_name ?? "—",
                fmtDateDMY(r.first_receipt_date),
                r.days_to_receive ?? "—",
                r.on_time ? "في الموعد" : "متأخر",
              ]),
              numericFrom: 4,
            },
          ]}
          note={`عدد الأوامر المستلمة: ${printData.ontime.order_count ?? 0} — في الموعد: ${printData.ontime.on_time_count ?? 0} — متأخرة: ${printData.ontime.late_count ?? 0} — متوسط مدة الاستلام: ${printData.ontime.avg_days_to_receive ?? "—"} يوم`}
          onClose={() => setPrintData(null)}
        />
      )}
    </div>
  );
}


function SummaryTable({ data, tab, from, to }: { data?: PurchaseAnalytics | null; tab: Tab; from: string; to: string }) {
  const rows = data?.rows ?? [];
  if (rows.length === 0) return <ReportEmpty from={from} to={to} />;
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
