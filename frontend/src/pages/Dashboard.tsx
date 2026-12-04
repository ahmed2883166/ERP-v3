import { useEffect, useState, type CSSProperties, type ReactNode } from "react";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  type AlertsResponse,
  type ArAging,
  type Invoice,
  type MedicalAppointment,
  type MenuItem,
  type Partner,
  type Product,
  type ProgressBilling,
  type SalesByPeriodRow,
  type SalesByProductRow,
  type StockReportRow,
  type TreasuryAccount,
  type TrialBalance,
  type VisitInvoice,
} from "../api";
import { useAuth } from "../auth";
import { Link } from "react-router-dom";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";

/** قائمة الدخل كما ترجعها الـ API فعلًا (الأرقام نصوص). */
interface IncomeStmt {
  revenue: number | string;
  cogs: number | string;
  project_costs?: number | string;
  standard_cost_variance: number | string;
  stock_difference: number | string;
  other_expenses: number | string;
  net_income: number | string;
}

interface SalesByPeriod {
  rows: SalesByPeriodRow[];
  total: number | string;
}

interface SalesByProduct {
  rows: SalesByProductRow[];
  total_revenue: number | string;
}

interface StockReport {
  rows: StockReportRow[];
  total_value: number | string;
}

interface MonthPoint {
  key: string;
  label: string;
  revenue: number;
  expenses: number;
}

interface DashData {
  counts: { products: number; customers: number; invoices: number };
  treasuryTotal: number;
  tbTotals: { debit: number; credit: number } | null;
  todayRevenue: number | null;
  monthRevenue: number | null;
  monthExpenses: number | null;
  monthNet: number | null;
  arTotal: number | null;
  arBuckets: ArAging["buckets"] | null;
  chart: MonthPoint[];
  active: { retail: boolean; medical: boolean; contracting: boolean };
  topProducts: SalesByProductRow[] | null;
  lowStock: StockReportRow[] | null;
  todayRetailSales: { total: number; count: number } | null;
  medicalToday: { appointments: number; visitRevenue: number } | null;
  contractingMonth: {
    billings: number;
    openAmount: number;
    openCount: number;
  } | null;
}

const AR_MONTHS = [
  "يناير",
  "فبراير",
  "مارس",
  "أبريل",
  "مايو",
  "يونيو",
  "يوليو",
  "أغسطس",
  "سبتمبر",
  "أكتوبر",
  "نوفمبر",
  "ديسمبر",
];

/** رقم من قيمة قد تكون نصًا (الـ API يرجع المبالغ نصوصًا). */
function num(v: number | string | null | undefined): number {
  const n = typeof v === "string" ? parseFloat(v) : v;
  return n == null || Number.isNaN(n) ? 0 : n;
}

/** تاريخ YYYY-MM-DD بمكوّنات محلية (بلا إزاحة UTC). */
function isoLocal(d: Date): string {
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${d.getFullYear()}-${m}-${day}`;
}

/** آخر 6 أشهر: 5 أشهر كاملة + الشهر الحالي حتى اليوم. */
function last6Months(): { key: string; label: string; from: string; to: string }[] {
  const now = new Date();
  const out: { key: string; label: string; from: string; to: string }[] = [];
  for (let i = 5; i >= 0; i--) {
    const first = new Date(now.getFullYear(), now.getMonth() - i, 1);
    const last =
      i === 0
        ? now
        : new Date(now.getFullYear(), now.getMonth() - i + 1, 0);
    out.push({
      key: `${first.getFullYear()}-${String(first.getMonth() + 1).padStart(2, "0")}`,
      label: `${AR_MONTHS[first.getMonth()]} ${first.getFullYear()}`,
      from: isoLocal(first),
      to: isoLocal(last),
    });
  }
  return out;
}

/** إجمالي المصروفات من قائمة دخل شهر: تكلفة + تكاليف مشاريع + فروق + مصروفات أخرى. */
function expensesOf(s: IncomeStmt | null): number {
  if (!s) return 0;
  return (
    num(s.cogs) +
    num(s.project_costs) +
    num(s.standard_cost_variance) +
    num(s.stock_difference) +
    num(s.other_expenses)
  );
}

/** أي فشل في طلب واحد لا يوقف باقي اللوحة — يرجع null لذلك القسم. */
async function safe<T>(p: Promise<T>): Promise<T | null> {
  try {
    return await p;
  } catch {
    return null;
  }
}

/** بطاقة التنبيهات — جرس الالتزامات: أهم 3 تنبيهات + رابط للمركز. */
function AlertsCard({ companyId }: { companyId: number }) {
  const alerts = useLoad<AlertsResponse>(
    () => apiGet<AlertsResponse>(`/alerts/list/?company=${companyId}`),
    [companyId],
  );
  if (alerts.loading) return null;
  if (alerts.error || !alerts.data) return null;
  const top = alerts.data.alerts.slice(0, 3);
  return (
    <Card title={`التنبيهات (${alerts.data.total})`}>
      {alerts.data.total === 0 ? (
        <p className="muted">لا تنبيهات مفتوحة — كل الالتزامات مسددة أو غير مستحقة بعد.</p>
      ) : (
        <>
          <p className="muted">
            عاجل: {alerts.data.counts.danger} — تحذير:{" "}
            {alerts.data.counts.warning} — معلومة:{" "}
            {alerts.data.counts.info}
          </p>
          <ul style={{ margin: "0 0 0.75rem", paddingInlineStart: "1.2rem" }}>
            {top.map((item, i) => (
              <li key={i}>
                <Link to={item.link}>{item.title}</Link>
                <span className="muted"> — {item.detail}</span>
              </li>
            ))}
          </ul>
          <Link className="btn btn-sm btn-outline-secondary" to="/alerts">
            فتح مركز التنبيهات
          </Link>
        </>
      )}
    </Card>
  );
}

const GRID2: CSSProperties = {
  display: "grid",
  gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))",
  gap: "1.25rem",
  marginBottom: "1.5rem",
};

/** رسم بياني خفيف (SVG يدوي — بلا مكتبة): أعمدة مجمّعة إيراد/مصروفات. */
function MonthlyChart({ months }: { months: MonthPoint[] }) {
  const totals = months.reduce(
    (s, m) => ({ revenue: s.revenue + m.revenue, expenses: s.expenses + m.expenses }),
    { revenue: 0, expenses: 0 },
  );
  const max = Math.max(1, ...months.flatMap((m) => [m.revenue, m.expenses]));
  const W = 680;
  const H = 280;
  const PAD_T = 26;
  const PAD_B = 30;
  const plotH = H - PAD_T - PAD_B;
  const plotW = W - 20;
  const groupW = plotW / months.length;
  const barW = 30;
  const axis = (f: number) =>
    (max * f).toLocaleString("en-US", { maximumFractionDigits: 0 });
  const compact = (v: number) =>
    v.toLocaleString("en-US", { maximumFractionDigits: 0 });
  const allZero = months.every((m) => m.revenue === 0 && m.expenses === 0);
  return (
    <div>
      <div
        style={{
          display: "flex",
          gap: "1.25rem",
          alignItems: "center",
          marginBottom: "1rem",
          flexWrap: "wrap",
        }}
      >
        <span style={{ display: "inline-flex", alignItems: "center" }}>
          <span
            style={{
              display: "inline-block",
              width: 12,
              height: 12,
              background: "#4f46e5",
              borderRadius: 3,
              marginInlineEnd: 6,
            }}
          />
          الإيراد
        </span>
        <span style={{ display: "inline-flex", alignItems: "center" }}>
          <span
            style={{
              display: "inline-block",
              width: 12,
              height: 12,
              background: "#dc2626",
              borderRadius: 3,
              marginInlineEnd: 6,
            }}
          />
          المصروفات
        </span>
        <span className="muted">
          إجمالي 6 أشهر: إيراد {fmtMoney(totals.revenue)} — مصروفات{" "}
          {fmtMoney(totals.expenses)} — صافي {fmtMoney(totals.revenue - totals.expenses)}
        </span>
      </div>
      {allZero ? (
        <p className="muted">لا توجد بيانات في آخر 6 أشهر.</p>
      ) : (
        <div className="dash-chart-scroll">
          <svg
            viewBox={`0 0 ${W} ${H}`}
            style={{ width: "100%", height: "auto", display: "block" }}
            role="img"
            aria-label="الإيراد مقابل المصروفات في آخر 6 أشهر"
          >
            {[0, 0.25, 0.5, 0.75, 1].map((f) => {
              const y = PAD_T + plotH * (1 - f);
              return (
                <g key={f}>
                  <line x1={10} x2={W - 10} y1={y} y2={y} stroke="#eef1f6" />
                  <text x={W - 12} y={y - 4} fontSize={11} fill="#64748b" textAnchor="end">
                    {axis(f)}
                  </text>
                </g>
              );
            })}
            <line
              x1={10}
              x2={W - 10}
              y1={PAD_T + plotH}
              y2={PAD_T + plotH}
              stroke="#d3dae6"
            />
            {months.map((m, i) => {
              const cx = 10 + groupW * i + groupW / 2;
              const revH = (m.revenue / max) * plotH;
              const expH = (m.expenses / max) * plotH;
              const revX = cx - barW - 3;
              return (
                <g key={m.key}>
                  <rect
                    x={revX}
                    y={PAD_T + plotH - revH}
                    width={barW}
                    height={Math.max(revH, 0)}
                    rx={4}
                    fill="#4f46e5"
                  >
                    <title>
                      {m.label} — الإيراد: {fmtMoney(m.revenue)}
                    </title>
                  </rect>
                  <rect
                    x={cx + 3}
                    y={PAD_T + plotH - expH}
                    width={barW}
                    height={Math.max(expH, 0)}
                    rx={4}
                    fill="#dc2626"
                  >
                    <title>
                      {m.label} — المصروفات: {fmtMoney(m.expenses)}
                    </title>
                  </rect>
                  {m.revenue > 0 && (
                    <text
                      x={revX + barW / 2}
                      y={PAD_T + plotH - revH - 7}
                      fontSize={11}
                      fill="#475569"
                      textAnchor="middle"
                    >
                      {compact(m.revenue)}
                    </text>
                  )}
                  <text
                    x={cx}
                    y={H - 8}
                    fontSize={12}
                    fill="#1e293b"
                    textAnchor="middle"
                  >
                    {m.label}
                  </text>
                </g>
              );
            })}
          </svg>
        </div>
      )}
    </div>
  );
}

const AR_BUCKETS: {
  key: keyof ArAging["buckets"];
  label: string;
  color: string;
}[] = [
  { key: "current", label: "جارية (حتى 30 يومًا)", color: "#4f46e5" },
  { key: "31_60", label: "31 – 60 يومًا", color: "#6366f1" },
  { key: "61_90", label: "61 – 90 يومًا", color: "#a5b4fc" },
  { key: "over_90", label: "أكثر من 90 يومًا", color: "#dc2626" },
];

/** أيقونات خطية رفيعة (SVG يدوي — بلا مكتبة) لشرائح بطاقات المؤشرات. */
const ICON_PROPS = {
  width: 22,
  height: 22,
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.8,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
};

function IconCalendar() {
  return (
    <svg {...ICON_PROPS} aria-hidden="true">
      <rect x="3" y="5" width="18" height="16" rx="2" />
      <path d="M3 10h18M8 3v4M16 3v4" />
    </svg>
  );
}
function IconChart() {
  return (
    <svg {...ICON_PROPS} aria-hidden="true">
      <path d="M3 20h18" />
      <path d="M6 20v-6M11 20V6M16 20v-9" />
    </svg>
  );
}
function IconDown() {
  return (
    <svg {...ICON_PROPS} aria-hidden="true">
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v10M8 13l4 4 4-4" />
    </svg>
  );
}
function IconPercent() {
  return (
    <svg {...ICON_PROPS} aria-hidden="true">
      <path d="M19 5L5 19" />
      <circle cx="7" cy="7" r="2.5" />
      <circle cx="17" cy="17" r="2.5" />
    </svg>
  );
}
function IconWallet() {
  return (
    <svg {...ICON_PROPS} aria-hidden="true">
      <rect x="3" y="6" width="18" height="14" rx="2" />
      <path d="M3 10h18M16 15h2" />
    </svg>
  );
}
function IconUsers() {
  return (
    <svg {...ICON_PROPS} aria-hidden="true">
      <circle cx="9" cy="8" r="3.5" />
      <path d="M2.5 20a6.5 6.5 0 0 1 13 0" />
      <path d="M16.5 4.6a3.5 3.5 0 0 1 0 6.8M17.5 14.6a6.5 6.5 0 0 1 4 5.4" />
    </svg>
  );
}

/** بطاقة مؤشر: شريحة أيقونة ملوّنة + تسمية صغيرة + قيمة كبيرة + سطر فرعي. */
function KpiCard({
  icon,
  label,
  value,
  sub,
  tone,
  valueTone,
}: {
  icon: ReactNode;
  label: string;
  value: string;
  sub: string;
  tone?: "accent" | "danger" | "success";
  valueTone?: "pos" | "neg";
}) {
  const cls = `card dash-kpi${
    tone === "danger"
      ? " dash-kpi-danger"
      : tone === "success"
        ? " dash-kpi-success"
        : ""
  }`;
  const valCls = `dash-kpi-value${
    valueTone === "pos"
      ? " dash-kpi-value-pos"
      : valueTone === "neg"
        ? " dash-kpi-value-neg"
        : ""
  }`;
  return (
    <section className={cls}>
      <span className="dash-kpi-icon" aria-hidden="true">
        {icon}
      </span>
      <span className="dash-kpi-label">{label}</span>
      <span className={valCls}>{value}</span>
      <span className="dash-kpi-sub">{sub}</span>
    </section>
  );
}

export default function DashboardPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [data, setData] = useState<DashData | null>(null);

  useEffect(() => {
    if (!companyId) return;
    let alive = true;
    const todayStr = isoLocal(new Date());
    const monthStartStr = isoLocal(
      new Date(new Date().getFullYear(), new Date().getMonth(), 1),
    );
    const months = last6Months();
    const stmt = (from: string, to: string) =>
      apiGet<IncomeStmt>(
        `/reports/income-statement/?company=${companyId}&date_from=${from}&date_to=${to}`,
      );
    (async () => {
      setLoading(true);
      setError(null);
      try {
        // المرحلة 1 — كلها بالتوازي: النواة + ما يحدد الأنشطة المفعّلة.
        const [
          products,
          customers,
          invoices,
          accounts,
          tb,
          menus,
          aging,
          todayStmt,
          ...monthStmts
        ] = await Promise.all([
          safe(apiGet<Product[]>(`/retail/products/?company=${companyId}`)),
          safe(apiGet<Partner[]>(`/partners/customers/?company=${companyId}`)),
          safe(apiGet<Invoice[]>(`/retail/invoices/?company=${companyId}`)),
          safe(
            apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
          ),
          safe(
            apiGet<TrialBalance>(`/accounting/trial-balance/?company=${companyId}`),
          ),
          safe(apiGet<MenuItem[]>(`/modules/my-menus/?company=${companyId}`)),
          safe(apiGet<ArAging>(`/reports/ar-aging/?company=${companyId}`)),
          safe(stmt(todayStr, todayStr)),
          ...months.map((m) => safe(stmt(m.from, m.to))),
        ]);
        if (!alive) return;
        const active = new Set((menus ?? []).map((m) => m.module ?? ""));
        const isRetail = active.has("retail");
        const isMedical = active.has("medical");
        const isContracting = active.has("contracting");

        // المرحلة 2 — فقط للأنشطة المفعّلة فعلًا، بالتوازي.
        const [stockRep, topProd, todaySales, appts, visitInvs, billings] =
          await Promise.all([
            isRetail
              ? safe(apiGet<StockReport>(`/reports/stock/?company=${companyId}`))
              : Promise.resolve(null),
            isRetail
              ? safe(
                  apiGet<SalesByProduct>(
                    `/reports/sales-by-product/?company=${companyId}&date_from=${monthStartStr}&date_to=${todayStr}`,
                  ),
                )
              : Promise.resolve(null),
            isRetail
              ? safe(
                  apiGet<SalesByPeriod>(
                    `/reports/sales-by-period/?company=${companyId}&group=day&date_from=${todayStr}&date_to=${todayStr}`,
                  ),
                )
              : Promise.resolve(null),
            isMedical
              ? safe(
                  apiGet<MedicalAppointment[]>(
                    `/medical/appointments/?company=${companyId}`,
                  ),
                )
              : Promise.resolve(null),
            isMedical
              ? safe(
                  apiGet<VisitInvoice[]>(
                    `/medical/visit-invoices/?company=${companyId}`,
                  ),
                )
              : Promise.resolve(null),
            isContracting
              ? safe(
                  apiGet<ProgressBilling[]>(
                    `/contracting/billings/?company=${companyId}`,
                  ),
                )
              : Promise.resolve(null),
          ]);
        if (!alive) return;

        const monthStmt = monthStmts[months.length - 1] ?? null;
        const chart: MonthPoint[] = months.map((m, i) => ({
          key: m.key,
          label: m.label,
          revenue: num(monthStmts[i]?.revenue),
          expenses: expensesOf(monthStmts[i] ?? null),
        }));
        const lowStock = stockRep
          ? stockRep.rows.filter((r) => r.low_stock)
          : null;
        const medicalToday =
          isMedical && appts !== null && visitInvs !== null
            ? {
                appointments: appts.filter(
                  (a) =>
                    a.appointment_date.slice(0, 10) === todayStr &&
                    a.status !== "CANCELLED",
                ).length,
                visitRevenue: visitInvs
                  .filter(
                    (v) =>
                      v.invoice_date === todayStr && v.status === "POSTED",
                  )
                  .reduce((s, v) => s + num(v.total_amount), 0),
              }
            : null;
        const contractingMonth =
          isContracting && billings !== null
            ? {
                billings: billings
                  .filter(
                    (b) =>
                      b.billing_date >= monthStartStr &&
                      b.billing_date <= todayStr &&
                      ["SUBMITTED", "APPROVED", "PAID"].includes(b.status ?? ""),
                  )
                  .reduce((s, b) => s + num(b.amount), 0),
                openAmount: billings
                  .filter((b) => ["SUBMITTED", "APPROVED"].includes(b.status ?? ""))
                  .reduce((s, b) => s + num(b.outstanding), 0),
                openCount: billings.filter(
                  (b) =>
                    ["SUBMITTED", "APPROVED"].includes(b.status ?? "") &&
                    num(b.outstanding) > 0,
                ).length,
              }
            : null;

        setData({
          counts: {
            products: products?.length ?? 0,
            customers: customers?.length ?? 0,
            invoices: invoices?.length ?? 0,
          },
          treasuryTotal: (accounts ?? []).reduce(
            (s, a) => s + num(a.current_balance ?? 0),
            0,
          ),
          tbTotals: tb ? tb.totals : null,
          todayRevenue: todayStmt ? num(todayStmt.revenue) : null,
          monthRevenue: monthStmt ? num(monthStmt.revenue) : null,
          monthExpenses: monthStmt ? expensesOf(monthStmt) : null,
          monthNet: monthStmt ? num(monthStmt.net_income) : null,
          arTotal: aging ? num(aging.total) : null,
          arBuckets: aging ? aging.buckets : null,
          chart,
          active: { retail: isRetail, medical: isMedical, contracting: isContracting },
          topProducts: topProd ? topProd.rows.slice(0, 5) : null,
          lowStock,
          todayRetailSales: todaySales
            ? {
                total: num(todaySales.total),
                count: todaySales.rows.reduce((s, r) => s + num(r.count), 0),
              }
            : null,
          medicalToday,
          contractingMonth,
        });
      } catch (e) {
        if (alive)
          setError(e instanceof Error ? e.message : "تعذّر تحميل لوحة التحكم");
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, [companyId]);

  const money = (v: number | null) => (v == null ? "—" : fmtMoney(v));

  return (
    <div>
      <PageHeader
        title="لوحة التحكم"
        subtitle={`مرحبًا ${user?.first_name || user?.username || ""} — نظرة عامة على نشاط الشركة`}
      />
      <ErrorBox message={error} />
      {loading || !data ? (
        <Loading />
      ) : (
        <>
          {/* مؤشرات رئيسية */}
          <div className="stat-grid dash-kpis" style={{ marginBottom: "1.5rem" }}>
            <KpiCard
              icon={<IconCalendar />}
              label="إيراد اليوم"
              value={money(data.todayRevenue)}
              sub="من كل الأنشطة (قيود مرحّلة)"
            />
            <KpiCard
              icon={<IconChart />}
              label="إيراد الشهر"
              value={money(data.monthRevenue)}
              sub="من أول الشهر حتى اليوم"
            />
            <KpiCard
              icon={<IconDown />}
              label="مصروفات الشهر"
              value={money(data.monthExpenses)}
              sub="تكلفة + مصروفات أخرى"
              tone="danger"
            />
            <KpiCard
              icon={<IconPercent />}
              label="صافي ربح الشهر"
              value={money(data.monthNet)}
              sub="إيراد الشهر − مصروفاته"
              tone={
                data.monthNet != null && data.monthNet < 0 ? "danger" : "success"
              }
              valueTone={
                data.monthNet == null
                  ? undefined
                  : data.monthNet < 0
                    ? "neg"
                    : "pos"
              }
            />
            <KpiCard
              icon={<IconWallet />}
              label="رصيد النقدية"
              value={money(data.treasuryTotal)}
              sub="الخزينة والبنوك"
            />
            <KpiCard
              icon={<IconUsers />}
              label="إجمالي الذمم المدينة"
              value={money(data.arTotal)}
              sub="مستحق على العملاء"
            />
          </div>

          {/* الإيراد مقابل المصروفات — آخر 6 أشهر */}
          <AlertsCard companyId={companyId ?? 0} />
          <Card title="الإيراد مقابل المصروفات — آخر 6 أشهر">
            <p className="dash-card-sub">مقارنة شهرية بين الإيراد والمصروفات</p>
            <MonthlyChart months={data.chart} />
          </Card>

          {/* الأكثر مبيعًا + أعمار الذمم */}
          <div style={GRID2}>
            {data.active.retail && (
              <Card title="الأكثر مبيعًا هذا الشهر">
                <p className="dash-card-sub">حسب إيراد الشهر الحالي — أعلى 5 منتجات</p>
                {data.topProducts === null ? (
                  <p className="muted">تعذّر تحميل المبيعات.</p>
                ) : data.topProducts.length === 0 ? (
                  <p className="muted">لا توجد مبيعات مرحّلة في هذا الشهر.</p>
                ) : (
                  <div className="table-wrap">
                    <table className="table">
                      <thead>
                        <tr>
                          <th>المنتج</th>
                          <th className="dash-num">الكمية</th>
                          <th className="dash-num">الإيراد</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.topProducts.map((r) => (
                          <tr key={r.product_name}>
                            <td style={{ fontWeight: 600 }}>{r.product_name}</td>
                            <td className="dash-num">
                              {num(r.quantity).toLocaleString("en-US")}
                            </td>
                            <td className="dash-num">{fmtMoney(r.revenue)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </Card>
            )}
            <Card title="أعمار الذمم المدينة">
              <p className="dash-card-sub">توزيع المستحق على العملاء حسب قِدم الدين</p>
              {data.arBuckets === null || data.arTotal === null ? (
                <p className="muted">تعذّر تحميل أعمار الذمم.</p>
              ) : data.arTotal === 0 ? (
                <p className="muted">لا توجد ذمم مدينة مستحقة.</p>
              ) : (
                <div>
                  {AR_BUCKETS.map((b) => {
                    const v = num(data.arBuckets?.[b.key]);
                    const pct = data.arTotal ? (v / data.arTotal) * 100 : 0;
                    return (
                      <div key={b.key} style={{ marginBottom: "0.9rem" }}>
                        <div
                          style={{
                            display: "flex",
                            justifyContent: "space-between",
                            alignItems: "baseline",
                            gap: "0.75rem",
                            marginBottom: "0.35rem",
                          }}
                        >
                          <span>{b.label}</span>
                          <span style={{ whiteSpace: "nowrap" }}>
                            <strong>{fmtMoney(v)}</strong>{" "}
                            <span className="muted">({pct.toFixed(0)}%)</span>
                          </span>
                        </div>
                        <div className="dash-bar">
                          <div
                            style={{
                              width: `${v > 0 ? Math.max(pct, 1.5) : 0}%`,
                              background: b.color,
                            }}
                          />
                        </div>
                      </div>
                    );
                  })}
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      borderTop: "1px solid var(--border)",
                      paddingTop: "0.75rem",
                      marginTop: "0.25rem",
                    }}
                  >
                    <span>الإجمالي</span>
                    <strong>{fmtMoney(data.arTotal)}</strong>
                  </div>
                </div>
              )}
            </Card>
          </div>

          {/* تنبيهات المخزون المنخفض */}
          {data.active.retail && (
            <Card title="تنبيهات المخزون المنخفض">
              <p className="dash-card-sub">أصناف وصلت إلى حد إعادة الطلب أو دونه</p>
              {data.lowStock === null ? (
                <p className="muted">تعذّر تحميل المخزون.</p>
              ) : data.lowStock.length === 0 ? (
                <p className="muted">لا توجد أصناف عند حد إعادة الطلب أو دونه.</p>
              ) : (
                <>
                  <div className="table-wrap">
                    <table className="table">
                      <thead>
                        <tr>
                          <th>المنتج</th>
                          <th>الفرع</th>
                          <th className="dash-num">الكمية</th>
                          <th className="dash-num">حد إعادة الطلب</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.lowStock.slice(0, 10).map((r) => (
                          <tr key={`${r.product_name}-${r.branch_name ?? ""}`}>
                            <td style={{ fontWeight: 600 }}>{r.product_name}</td>
                            <td className="muted">{r.branch_name ?? "—"}</td>
                            <td
                              className="dash-num"
                              style={{ color: "#dc2626", fontWeight: 700 }}
                            >
                              {num(r.quantity).toLocaleString("en-US")}
                            </td>
                            <td className="dash-num">
                              {num(r.reorder_level).toLocaleString("en-US")}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {data.lowStock.length > 10 && (
                    <p className="muted">
                      + {data.lowStock.length - 10} صنف آخر منخفض.
                    </p>
                  )}
                </>
              )}
            </Card>
          )}

          {/* ملخص كل نشاط — يظهر فقط للأنشطة المفعّلة */}
          {(data.active.medical ||
            data.active.contracting ||
            data.active.retail) && (
            <div style={GRID2}>
              {data.active.medical && (
                <Card title="القطاع الطبي — اليوم">
                  {data.medicalToday === null ? (
                    <p className="muted">تعذّر تحميل بيانات اليوم.</p>
                  ) : (
                    <div className="stat-grid">
                      <div>
                        <div className="stat-num">
                          {data.medicalToday.appointments}
                        </div>
                        <div className="muted">موعد اليوم</div>
                      </div>
                      <div>
                        <div className="stat-num">
                          {fmtMoney(data.medicalToday.visitRevenue)}
                        </div>
                        <div className="muted">إيراد زيارات اليوم</div>
                      </div>
                    </div>
                  )}
                </Card>
              )}
              {data.active.contracting && (
                <Card title="المقاولات — هذا الشهر">
                  {data.contractingMonth === null ? (
                    <p className="muted">تعذّر تحميل بيانات الشهر.</p>
                  ) : (
                    <div className="stat-grid">
                      <div>
                        <div className="stat-num">
                          {fmtMoney(data.contractingMonth.billings)}
                        </div>
                        <div className="muted">مستخلصات الشهر</div>
                      </div>
                      <div>
                        <div className="stat-num">
                          {fmtMoney(data.contractingMonth.openAmount)}
                        </div>
                        <div className="muted">
                          مستخلصات مفتوحة ({data.contractingMonth.openCount})
                        </div>
                      </div>
                    </div>
                  )}
                </Card>
              )}
              {data.active.retail && (
                <Card title="التجارة — اليوم">
                  {data.todayRetailSales === null ? (
                    <p className="muted">تعذّر تحميل مبيعات اليوم.</p>
                  ) : (
                    <div className="stat-grid">
                      <div>
                        <div className="stat-num">
                          {fmtMoney(data.todayRetailSales.total)}
                        </div>
                        <div className="muted">مبيعات اليوم</div>
                      </div>
                      <div>
                        <div className="stat-num">
                          {data.todayRetailSales.count}
                        </div>
                        <div className="muted">فاتورة اليوم</div>
                      </div>
                    </div>
                  )}
                </Card>
              )}
            </div>
          )}

          {/* النظرة العامة السابقة — كما هي */}
          <div className="stat-grid dash-kpis">
            <Card title="المنتجات">
              <div className="stat-num">{data.counts.products}</div>
              <div className="muted">منتج مسجّل</div>
            </Card>
            <Card title="العملاء">
              <div className="stat-num">{data.counts.customers}</div>
              <div className="muted">عميل مسجّل</div>
            </Card>
            <Card title="فواتير البيع">
              <div className="stat-num">{data.counts.invoices}</div>
              <div className="muted">فاتورة</div>
            </Card>
            <Card title="رصيد الخزينة والبنوك">
              <div className="stat-num">{fmtMoney(data.treasuryTotal)}</div>
              <div className="muted">إجمالي الأرصدة الحالية</div>
            </Card>
            <Card title="ميزان المراجعة — مدين">
              <div className="stat-num">{fmtMoney(data.tbTotals?.debit ?? 0)}</div>
              <div className="muted">إجمالي المدين</div>
            </Card>
            <Card title="ميزان المراجعة — دائن">
              <div className="stat-num">{fmtMoney(data.tbTotals?.credit ?? 0)}</div>
              <div className="muted">إجمالي الدائن</div>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
