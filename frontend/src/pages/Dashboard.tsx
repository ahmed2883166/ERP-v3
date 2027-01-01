import { useEffect, useState, type CSSProperties, type ReactNode } from "react";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  getActiveBranch,
  subscribeActiveBranch,
  type AlertsResponse,
  type ArAging,
  type DashboardAlertCard,
  type SalesByProductRow,
  type StockReportRow,
} from "../api";
import { useAuth } from "../auth";
import { Link } from "react-router-dom";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { EmptyState } from "../components/EmptyState";
import { Button } from "../components/Button";
import { DuesBoardCard } from "../components/DuesBoard";

/** رقم آمن من قيمة قد تكون نصًا (المبالغ من الـAPI نصوص). */
function num(v: number | string | null | undefined): number {
  const n = Number(v ?? 0);
  return Number.isFinite(n) ? n : 0;
}

/** ملخص لوحة التحكم كما يرجعه /reports/dashboard-summary/ — أرقام
    جاهزة فقط، بلا قوائم كاملة (المبالغ نصوص). */
interface DashboardSummary {
  counts: { products: number; customers: number; invoices: number };
  treasury_total: number | string;
  trial_balance_totals: { debit: number | string; credit: number | string };
  today_revenue: number | string;
  month_revenue: number | string;
  month_other_revenue?: number | string;
  month_expenses: number | string;
  month_net: number | string;
  ar_total: number | string;
  ar_gross_total?: number | string;
  ar_advances?: number | string;
  ar_net_total?: number | string;
  ar_buckets: ArAging["buckets"];
  chart: {
    key: string;
    label: string;
    revenue: number | string;
    other_revenue?: number | string;
    expenses: number | string;
  }[];
  active: { retail: boolean; medical: boolean; contracting: boolean };
  top_products: SalesByProductRow[];
  low_stock: StockReportRow[];
  today_retail_sales: { total: number | string; count: number };
  medical_today: { appointments: number; visit_revenue: number | string } | null;
  contracting_month: {
    billings: number | string;
    advances_received?: number | string;
    open_amount: number | string;
    open_count: number;
  } | null;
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
  monthOtherRevenue: number | null;
  monthExpenses: number | null;
  monthNet: number | null;
  arTotal: number | null;
  arNetTotal: number | null;
  arGrossTotal: number | null;
  arAdvances: number | null;
  arBuckets: ArAging["buckets"] | null;
  chart: MonthPoint[];
  active: { retail: boolean; medical: boolean; contracting: boolean };
  topProducts: SalesByProductRow[] | null;
  lowStock: StockReportRow[] | null;
  todayRetailSales: { total: number; count: number } | null;
  medicalToday: { appointments: number; visitRevenue: number } | null;
  contractingMonth: {
    billings: number;
    advancesReceived: number;
    openAmount: number;
    openCount: number;
  } | null;
}

/** بطاقة التنبيهات — جرس الالتزامات: أهم 3 تنبيهات + رابط للمركز. */
function AlertsCard({ companyId }: { companyId: number }) {
  const alerts = useLoad<AlertsResponse>(
    () => apiGet<AlertsResponse>(`/alerts/list/?company=${companyId}`),
    [companyId],
  );
  if (alerts.loading) return null;
  // فشل التحميل كان صامتًا (403 لغير المصرّح) فتبدو اللوحة ناقصة بلا سبب.
  if (alerts.error) {
    return (
      <Card title="التنبيهات">
        <p className="muted">
          تعذّر تحميل التنبيهات لحسابك — قد لا تملك صلاحية عرضها.
        </p>
      </Card>
    );
  }
  if (!alerts.data) return null;
  const top = (alerts.data.alerts ?? []).slice(0, 3);
  // صفر تنبيهات = مفيش بطاقة أصلًا؛ ممنوع مستطيل أبيض فاضي
  if (alerts.data.total === 0) return null;
  return (
    <Card title={`التنبيهات (${alerts.data.total ?? 0})`}>
      <>
          <p className="muted">
            عاجل: {alerts.data.counts?.danger ?? 0} — تحذير:{" "}
            {alerts.data.counts?.warning ?? 0} — معلومة:{" "}
            {alerts.data.counts?.info ?? 0}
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
  const rawMax = Math.max(1, ...months.flatMap((m) => [m.revenue, m.expenses]));
  // سلم المحور: أربع خطوات «مستديرة» فوق أعلى قيمة، بدل ضرب الأعلى في
  // 0.25/0.5/0.75 وتقريب الناتج — التقريب كان بيكرّر نفس الرقم على المحور
  // لما القيم تبقى صغيرة، وبيطلع أرقام مكسورة زي 412,500.
  const niceStep = (v: number) => {
    const p = Math.pow(10, Math.floor(Math.log10(v)));
    const n = v / p;
    const m = n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10;
    return m * p;
  };
  const step = niceStep(rawMax / 4);
  const max = step * 4;
  const W = 680;
  const H = 280;
  const PAD_T = 26;
  const PAD_B = 30;
  const plotH = H - PAD_T - PAD_B;
  // هامش يمين للأرقام على المحور: الأعمدة كانت بتوصل لحد الحافة فيتقص
  // آخر رقم على المحور.
  const plotW = W - 80;
  const groupW = plotW / months.length;
  const barW = 30;
  const axis = (f: number) =>
    (max * f).toLocaleString("en-US", { maximumFractionDigits: max < 10 ? 1 : 0 });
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
        <EmptyState title="لا توجد بيانات في آخر 6 أشهر." />
      ) : (
        <div className="dash-chart-scroll">
          <svg
            viewBox={`0 0 ${W} ${H}`}
            direction="ltr"
            style={{ width: "100%", height: "auto", display: "block" }}
            role="img"
            aria-label="الإيراد مقابل المصروفات في آخر 6 أشهر"
          >
            {[0, 0.25, 0.5, 0.75, 1].map((f) => {
              const y = PAD_T + plotH * (1 - f);
              return (
                <g key={f}>
                  <line x1={10} x2={W - 10} y1={y} y2={y} stroke="var(--chart-grid, #eef1f6)" />
                  <text x={W - 12} y={y - 4} fontSize={11} fill="var(--chart-label, #64748b)" textAnchor="end">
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
                    fill="var(--chart-bar, #4f46e5)"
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
                    fill="var(--chart-bar-alt, #dc2626)"
                  >
                    <title>
                      {m.label} — المصروفات: {fmtMoney(m.expenses)}
                    </title>
                  </rect>
                  {m.revenue > 0 && (
                    <text
                      className="dash-chart-value"
                      x={revX + barW / 2}
                      y={PAD_T + plotH - revH - 7}
                      fontSize={11}
                      fill="var(--chart-value, #475569)"
                      textAnchor="middle"
                    >
                      {compact(m.revenue)}
                    </text>
                  )}
                  <text
                    x={cx}
                    y={H - 8}
                    fontSize={12}
                    fill="var(--chart-text, #1e293b)"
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
  { key: "current", label: "غير مستحقة بعد", color: "#4f46e5" },
  { key: "1_30", label: "من 1 إلى 30 يومًا", color: "#818cf8" },
  { key: "31_60", label: "من 31 إلى 60 يومًا", color: "#6366f1" },
  { key: "61_90", label: "من 61 إلى 90 يومًا", color: "#a5b4fc" },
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
  // بطاقات تنبيهات اللوحة: أعداد مجمَّعة على الخادم + لينك الشاشة المفلترة.
  // بطاقة عددها صفر لا يرسلها الخادم أصلًا، وبطاقة بلا صلاحية شاشتها لا تظهر.
  const [alertCards, setAlertCards] = useState<DashboardAlertCard[]>([]);
  const [reloadKey, setReloadKey] = useState(0);
  // الفرع النشط جزء من الطلب صراحةً (لا ترويسة فقط): كل مؤشرات اللوحة —
  // ومنها رصيد النقدية — تتبع الفرع المعروض في الترويسة. وكانت النقدية
  // تُقرأ بنطاق آخر فتظهر 255,000 (مجموع الفرعين) مع ترويسة على فرع واحد.
  const [branch, setBranch] = useState<string | null>(() => getActiveBranch());
  useEffect(() => subscribeActiveBranch(() => setBranch(getActiveBranch())), []);

  useEffect(() => {
    if (!companyId) return;
    let alive = true;
    (async () => {
      setLoading(true);
      setError(null);
      try {
        // طلب واحد فقط: كل أرقام اللوحة ملخّصة على الخادم (بلا تحميل
        // قوائم كاملة). الفرع النشط يُرسل صراحةً في ?branch= مع ترويسة
        // X-Branch، فيصفّي الخادم كل المؤشرات على الفرع نفسه.
        const q = new URLSearchParams({ company: String(companyId) });
        if (branch) q.set("branch", branch);
        const summary = await apiGet<DashboardSummary>(
          `/reports/dashboard-summary/?${q.toString()}`,
        );
        if (!alive) return;
        setData({
          counts: summary.counts ?? { products: 0, customers: 0, invoices: 0 },
          treasuryTotal: num(summary.treasury_total),
          tbTotals: {
            debit: num(summary.trial_balance_totals?.debit ?? 0),
            credit: num(summary.trial_balance_totals?.credit ?? 0),
          },
          todayRevenue: num(summary.today_revenue),
          monthRevenue: num(summary.month_revenue),
          monthOtherRevenue: num(summary.month_other_revenue ?? 0),
          monthExpenses: num(summary.month_expenses),
          monthNet: num(summary.month_net),
          arTotal: num(summary.ar_total),
          arNetTotal: num(summary.ar_net_total ?? summary.ar_total),
          arGrossTotal: num(summary.ar_gross_total ?? summary.ar_total),
          arAdvances: num(summary.ar_advances ?? 0),
          arBuckets: summary.ar_buckets,
          chart: (summary.chart ?? []).map((m) => ({
            key: m.key,
            label: m.label,
            revenue: num(m.revenue),
            expenses: num(m.expenses),
          })),
          active: summary.active,
          topProducts: summary.top_products,
          lowStock: summary.low_stock,
          todayRetailSales: {
            total: num(summary.today_retail_sales.total),
            count: summary.today_retail_sales.count,
          },
          medicalToday: summary.medical_today
            ? {
                appointments: summary.medical_today.appointments,
                visitRevenue: num(summary.medical_today.visit_revenue),
              }
            : null,
          contractingMonth: summary.contracting_month
            ? {
                billings: num(summary.contracting_month.billings),
                advancesReceived: num(summary.contracting_month.advances_received ?? 0),
                openAmount: num(summary.contracting_month.open_amount),
                openCount: summary.contracting_month.open_count,
              }
            : null,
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
  }, [companyId, branch, reloadKey]);

  // بطاقات التنبيهات: طلب منفصل خفيف (أعداد فقط)؛ فشله لا يُسقط اللوحة
  // كلها — الأرقام الأساسية أهم من شريط التنبيهات.
  useEffect(() => {
    if (!companyId) return;
    let alive = true;
    (async () => {
      try {
        const q = new URLSearchParams({ company: String(companyId) });
        if (branch) q.set("branch", branch);
        const res = await apiGet<{ cards: DashboardAlertCard[] }>(
          `/alerts/dashboard-cards/?${q.toString()}`,
        );
        if (alive) setAlertCards(res.cards ?? []);
      } catch {
        if (alive) setAlertCards([]);
      }
    })();
    return () => {
      alive = false;
    };
  }, [companyId, branch, reloadKey]);

  const money = (v: number | null) => (v == null ? "—" : fmtMoney(v));

  // ب30: مقام واحد لكل الشاشة — إجمالي الذمم قبل المقدمات من الـAPI
  // (`ar_gross_total`)، لا الصافي (`ar_total`) ولا مجموع محسوب هنا.
  // رقم واحد بمصدر واحد: النسب والسطر الإجمالي يقرآن نفس الحقل، فلا
  // تظهر شاشة برقمين مختلفين لنفس المعنى.
  const arGross = num(data?.arGrossTotal);
  const arAdvances = num(data?.arAdvances);

  // عمود «المخزن» في تنبيهات المخزون يظهر فقط لو صف واحد على الأقل له مخزن؛
  // عمود كله «—» يأخذ مساحة بلا فائدة.
  const showWarehouseColumn = (data?.lowStock ?? []).some((r) => !!r.warehouse_name);

  return (
    <div>
      <PageHeader
        title="لوحة التحكم"
        subtitle={`مرحبًا ${user?.first_name || user?.username || ""} — نظرة عامة على نشاط الشركة`}
      />
      <ErrorBox message={error} />
      {alertCards.length > 0 && (
        <div style={{ marginBottom: "1.25rem" }}>
          <h3 style={{ marginBottom: "0.6rem" }}>تنبيهات تحتاج تصرّف</h3>
          <div className="stat-grid" style={{ gap: "0.75rem" }}>
            {alertCards.map((c) => (
              <Link
                key={c.key}
                to={c.link}
                style={{
                  display: "block",
                  textDecoration: "none",
                  color: "inherit",
                  border: "1px solid var(--border, #d9d9d9)",
                  borderInlineStartWidth: "4px",
                  borderInlineStartColor: c.severity === "danger" ? "#c62828" : "#ef6c00",
                  borderRadius: "8px",
                  padding: "0.7rem 0.9rem",
                  background: c.severity === "danger" ? "#fdf1f1" : "#fff8ec",
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
                  <span style={{ fontWeight: 600 }}>{c.title}</span>
                  <strong
                    style={{
                      fontSize: "1.35rem",
                      color: c.severity === "danger" ? "#c62828" : "#ef6c00",
                    }}
                  >
                    {c.count}
                  </strong>
                </div>
                <div className="muted" style={{ fontSize: "0.8rem", marginTop: "0.2rem" }}>
                  {c.detail}
                </div>
              </Link>
            ))}
          </div>
        </div>
      )}
      {error && !data ? (
        // فشل التحميل كان يترك «جارٍ التحميل…» للأبد بلا زر إعادة — وهي
        // صفحة الهبوط التي يفتحها المستخدم أول ما يدخل.
        <div className="empty-state">
          <p>تعذّر تحميل لوحة التحكم.</p>
          <Button
            variant="primary"
            type="button"
            onClick={() => setReloadKey((k) => k + 1)}
          >
            إعادة المحاولة
          </Button>
        </div>
      ) : loading || !data ? (
        <Loading />
      ) : (
        <>
          {/* مؤشرات رئيسية */}
          <div
            className="stat-grid dash-kpis dash-kpis-4"
            style={{ marginBottom: "1.5rem" }}
          >
            <KpiCard
              icon={<IconChart />}
              label="إيراد الشهر"
              value={money(data.monthRevenue)}
              sub={`إيراد النشاط من أول الشهر — إيراد آخر ${money(
                data.monthOtherRevenue,
              )}`}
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
          </div>

          {/* الاستحقاقات — اللي جاي خلال ٣٠ يوم */}
          <div style={{ marginBottom: "1.5rem" }}>
            <DuesBoardCard companyId={companyId} branch={branch} />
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
                  <EmptyState title="لا توجد مبيعات مرحّلة في هذا الشهر." />
                ) : (
                  <DataTable
                    tableClassName="table--mobile-cards"
                    searchable={false}
                    rowKey={(r) => r.product_name}
                    rows={data.topProducts}
                    columns={[
                      {
                        key: "product",
                        header: "المنتج",
                        text: true,
                        render: (r) => <strong>{r.product_name}</strong>,
                      },
                      {
                        key: "quantity",
                        header: "الكمية",
                        align: "end",
                        numeric: true,
                        width: "7rem",
                        render: (r) => num(r.quantity).toLocaleString("en-US"),
                      },
                      {
                        key: "revenue",
                        header: "الإيراد",
                        align: "end",
                        numeric: true,
                        width: "9rem",
                        render: (r) => fmtMoney(r.revenue),
                      },
                    ]}
                  />
                )}
              </Card>
            )}
            <Card title="أعمار الذمم المدينة">
              <p className="dash-card-sub">توزيع المستحق على العملاء حسب قِدم الدين</p>
              {data.arBuckets === null || data.arTotal === null ? (
                <p className="muted">تعذّر تحميل أعمار الذمم.</p>
              ) : data.arTotal === 0 ? (
                <EmptyState title="لا توجد ذمم مدينة مستحقة." />
              ) : (
                <div>
                  {AR_BUCKETS.map((b) => {
                    const v = num(data.arBuckets?.[b.key]);
                    // ب30: النسبة كانت على `ar_total` وهو **صافي** بعد مقدمات
                    // العملاء والأرصدة الدائنة، فشريحة موجب أكبر من الصافي
                    // تطلع 105%. المقام هو موجب الذمم (مجموع الشرائح الموجبة)،
                    // والمقدمات تظهر سطرًا منفصلًا تحت الإجمالي.
                    const pct = arGross > 0 ? (Math.max(v, 0) / arGross) * 100 : 0;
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
                    <span>إجمالي الذمم قبل المقدمات</span>
                    <strong>{fmtMoney(arGross)}</strong>
                  </div>
                  {arAdvances > 0 && (
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        paddingTop: "0.35rem",
                      }}
                    >
                      <span>مقدمات العملاء (غير مستحقة)</span>
                      <strong>({fmtMoney(arAdvances)})</strong>
                    </div>
                  )}
                  {arGross <= 0 && arAdvances > 0 && (
                    <p className="muted small" style={{ marginTop: "0.35rem" }}>
                      لا ذمم مستحقة على العملاء — كل الأرصدة مغطاة بمقدمات.
                    </p>
                  )}
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      paddingTop: "0.35rem",
                    }}
                  >
                    <span>الصافي بعد مقدمات العملاء</span>
                    <strong>{fmtMoney(data.arNetTotal ?? data.arTotal)}</strong>
                  </div>
                </div>
              )}
            </Card>
          </div>

          {/* تنبيهات المخزون المنخفض */}
          {data.active.retail && data.lowStock !== null && data.lowStock.length > 0 && (
            <Card title="تنبيهات المخزون المنخفض">
              <p className="dash-card-sub">أصناف وصلت إلى حد إعادة الطلب أو دونه</p>
              {data.lowStock === null ? (
                <p className="muted">تعذّر تحميل المخزون.</p>
              ) : data.lowStock.length === 0 ? (
                <EmptyState title="لا توجد أصناف عند حد إعادة الطلب أو دونه." />
              ) : (
                <>
                  <DataTable
                    tableClassName="table--mobile-cards"
                    searchable={false}
                    rowKey={(r) => `${r.product_id ?? r.product_name}-${r.branch_id ?? ""}-${r.warehouse_id ?? "none"}`}
                    rows={data.lowStock.slice(0, 10)}
                    columns={[
                      {
                        key: "product",
                        header: "المنتج",
                        text: true,
                        render: (r) => <strong>{r.product_name}</strong>,
                      },
                      {
                        key: "branch",
                        header: "الفرع",
                        width: "9rem",
                        render: (r) => r.branch_name ?? "—",
                      },
                      ...(showWarehouseColumn
                        ? [
                            {
                              key: "warehouse",
                              header: "المخزن",
                              text: true,
                              render: (r: StockReportRow) =>
                                `${r.warehouse_name ?? ""}${
                                  r.warehouse_name && r.warehouse_code ? ` (${r.warehouse_code})` : ""
                                }`,
                            },
                          ]
                        : []),
                      {
                        key: "quantity",
                        header: "كمية المخزن",
                        align: "end",
                        numeric: true,
                        width: "7.5rem",
                        render: (r) => num(r.quantity).toLocaleString("en-US"),
                      },
                      {
                        key: "branch_quantity",
                        header: "إجمالي الفرع",
                        align: "end",
                        numeric: true,
                        width: "8rem",
                        render: (r) => (
                          <span style={{ color: "#dc2626", fontWeight: 700 }}>
                            {num(r.branch_quantity ?? r.quantity).toLocaleString("en-US")}
                          </span>
                        ),
                      },
                      {
                        key: "reorder_level",
                        header: "حد إعادة الطلب",
                        align: "end",
                        numeric: true,
                        width: "8.5rem",
                        render: (r) => num(r.reorder_level).toLocaleString("en-US"),
                      },
                    ]}
                  />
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
          <div style={GRID2}>
            {!data.active.retail && (
              <Card title="اليوم">
                <div className="stat-grid">
                  <div>
                    <div className="stat-num">{money(data.todayRevenue)}</div>
                    <div className="muted">إيراد اليوم (كل الأنشطة)</div>
                  </div>
                </div>
              </Card>
            )}
              {data.active.medical &&
                data.medicalToday &&
                (num(data.medicalToday.appointments) > 0 ||
                  num(data.medicalToday.visitRevenue) > 0) && (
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
                        <div className="muted">إيراد زيارات اليوم المحاسبي (بلا ضريبة وبنود)</div>
                      </div>
                    </div>
                  )}
                </Card>
              )}
              {data.active.contracting &&
                data.contractingMonth &&
                (num(data.contractingMonth.billings) > 0 ||
                  num(data.contractingMonth.openAmount) > 0) && (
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
                          {fmtMoney(data.contractingMonth.advancesReceived)}
                        </div>
                        <div className="muted">مقدمات مستلمة (ليست إيرادًا)</div>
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
              {data.active.retail &&
                data.todayRetailSales &&
                (num(data.todayRetailSales.total) > 0 ||
                  num(data.todayRetailSales.count) > 0 ||
                  num(data.todayRevenue) > 0) && (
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
                        <div className="stat-num">{money(data.todayRevenue)}</div>
                        <div className="muted">إيراد اليوم (كل الأنشطة)</div>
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

          {/* أرقام ثانوية — مطوية في «المزيد» حتى تبقى الصفحة نظرة واحدة */}
          <details className="dash-more">
            <summary>المزيد من الأرقام</summary>
            <div className="stat-grid dash-kpis" style={{ marginTop: "1rem" }}>
              <Card title="المنتجات">
                <div className="stat-num">{data.counts.products}</div>
                <div className="muted">منتج مسجّل</div>
              </Card>
              <Card title="العملاء">
                <div className="stat-num">{data.counts.customers}</div>
                <div className="muted">عميل مسجّل</div>
              </Card>
              {data.counts.invoices > 0 && (
                <Card title="فواتير البيع">
                  <div className="stat-num">{data.counts.invoices}</div>
                  <div className="muted">فاتورة</div>
                </Card>
              )}
              <Card title="ميزان المراجعة">
                <div className="stat-num">{fmtMoney(data.tbTotals?.debit ?? 0)}</div>
                <div className="muted">
                  مدين — ودائن {fmtMoney(data.tbTotals?.credit ?? 0)}
                </div>
              </Card>
            </div>
          </details>
        </>
      )}
    </div>
  );
}
