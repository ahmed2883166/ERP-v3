import { useRef, useState, type FormEvent } from "react";
import { Link, useMatch } from "react-router-dom";
import {
  assetsApi,
  companyIdOf,
  fmtMoney,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad,
  DataTable,
} from "../../components/ui";
import { TablePrintPreview } from "../../components/TablePrint";
import { fmtDateDMY } from "../../dates";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

export default function DepreciationPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canPost = hasPerm("assets:post");
  const companyId = companyIdOf(user);
  // شاشتان: سجل الأقساط، وتشغيل الشهر في مسار مستقل.
  const isRun = Boolean(useMatch("/assets/depreciation/run"));

  const now = new Date();
  const [year, setYear] = useState(String(now.getFullYear()));
  const [month, setMonth] = useState(String(now.getMonth() + 1));
  const [runError, setRunError] = useState<string | null>(null);
  const [result, setResult] = useState<{
    assets_posted: number;
    assets_skipped: number;
    total_amount: string;
    posted: { asset: string; name: string; amount: string; journal: string | null }[];
    errors: { asset: string; error: string }[];
  } | null>(null);
  const [running, setRunning] = useState(false);

  const depreciations = useLoad(
    () => assetsApi.depreciations.list(companyId ?? 0),
    [companyId],
  );

  const run = async (e: FormEvent) => {
    e.preventDefault();
    // تحقق محلي قبل التأكيد: سنة في نطاق معقول وشهر 1–12 (نفس شرط الخدمة).
    const runYear = Number(year);
    const runMonth = Number(month);
    if (!Number.isInteger(runYear) || runYear < 1900 || runYear > 2100) {
      setRunError("السنة يجب أن تكون بين 1900 و 2100.");
      return;
    }
    if (!Number.isInteger(runMonth) || runMonth < 1 || runMonth > 12) {
      setRunError("الشهر يجب أن يكون بين 1 و 12.");
      return;
    }
    if (
      !window.confirm(
        `تشغيل إهلاك شهر ${month}/${year} يرحّل قيدًا لكل أصل نشط مقتنى` +
          " (مصروف الإهلاك / مجمع الإهلاك). الوحدات المرحّلة سابقًا تُتخطّى. متابعة؟",
      )
    )
      return;
    setRunError(null);
    setResult(null);
    setRunning(true);
    try {
      const res = await assetsApi.runDepreciation({
        year: Number(year),
        month: Number(month),
      });
      setResult(res);
      depreciations.setData(
        await assetsApi.depreciations.list(companyId ?? 0),
      );
    } catch (err) {
      setRunError(err instanceof Error ? err.message : "تعذّر تشغيل الإهلاك");
    } finally {
      setRunning(false);
    }
  };

  // حاوية الجداول المعروضة: ورقة الطباعة تنسخها كما هي ببنودها.
  const printRef = useRef<HTMLDivElement>(null);
  const [showPrint, setShowPrint] = useState(false);
  return (
    <div>
      <PageHeader
        title={isRun ? "تشغيل إهلاك شهر" : "الإهلاك الشهري"}
        subtitle="تشغيل القسط الثابت لكل الأصول النشطة المقتناة — قيد واحد لكل أصل (مصروف الإهلاك / مجمع الإهلاك). إعادة التشغيل للشهر نفسه آمنة: الوحدات المرحّلة تُتخطّى."
      />

      <div className="no-print" style={{ marginBottom: "0.75rem" }}>
        <button type="button" className="btn btn-outline-secondary" onClick={() => setShowPrint(true)}>
          طباعة / PDF
        </button>
      </div>
      <div ref={printRef}>      {isRun && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/assets/depreciation">← رجوع لسجل الأقساط</Link>
        </div>
      )}
      {isRun && canPost && (
        <Card title="تشغيل شهر">
          <ErrorBox message={runError} />
          <form onSubmit={run} className="form-grid">
            <label>
              السنة
              <input
                type="number"
                value={year}
                onChange={(e) => setYear(e.target.value)}
                required
              />
            </label>
            <label>
              الشهر
              <input
                type="number"
                value={month}
                onChange={(e) => setMonth(e.target.value)}
                required
              />
            </label>
            <Button variant="primary" type="submit" disabled={running}>
              {running ? "جارٍ التشغيل…" : "تشغيل الإهلاك"}
            </Button>
          </form>
          {result && (
            <p>
              رُحّل {result.assets_posted} أصلًا بإجمالي{" "}
              {fmtMoney(result.total_amount)} — وتُخطّي {result.assets_skipped}{" "}
              بلا قسط مستحق.
              {result.errors.length > 0 && (
                <span className="text-danger">
                  {" "}
                  أخطاء:{" "}
                  {result.errors.map((x) => `${x.asset}: ${x.error}`).join("؛ ")}
                </span>
              )}
            </p>
          )}
          {result && result.posted.length > 0 && (
            <DataTable
              columns={[
                { key: "c1", header: "كود الأصل", render: (p) => p.asset },
                { key: "c2", header: "اسم الأصل", text: true, render: (p) => p.name || "—" },
                { key: "c3", header: "المبلغ", numeric: true, render: (p) => fmtMoney(p.amount) },
                { key: "c4", header: "القيد", render: (p) => p.journal ?? "—" },
              ]}
              rows={result.posted}
              rowKey={(p) => p.asset}
  tableClassName="table--mobile-cards"
/>
          )}
        </Card>
      )}

      {!isRun && (
        <>
      <Card title="أقساط الإهلاك المرحّلة">
        <div style={{ marginBottom: "0.75rem" }}>
          {/* الخادم يشترط assets:post للتشغيل: الرابط كان يظهر للجميع
              فيصل من لا يملكها لصفحة فارغة بلا تفسير. */}
          {canPost && (
            <Link className="btn btn-primary" to="/assets/depreciation/run">
              + تشغيل إهلاك شهر
            </Link>
          )}
        </div>
        {depreciations.loading ? (
          <Loading />
        ) : depreciations.error ? (
          <ErrorBox message={depreciations.error} />
        ) : (depreciations.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد أقساط مرحّلة بعد." />
        ) : (
          <DataTable
            columns={[
              { key: "c1", header: "الأصل", render: (d) => <>{d.asset_code} — {d.asset_name}</> },
              { key: "c2", header: "المكوّن", render: (d) => d.component_code ?? "الجزء الأساسي" },
              {
                key: "c3",
                header: "التاريخ",
                className: "nowrap",
                render: (d) => fmtDateDMY(d.period_date),
              },
              { key: "c4", header: "المبلغ", numeric: true, render: (d) => fmtMoney(d.amount) },
              {
                key: "c5",
                header: "جزئي",
                render: (d) => d.is_partial ? <StatusBadge tone="amber">جزئي</StatusBadge> : <StatusBadge tone="green">كامل</StatusBadge>,
              },
              { key: "c6", header: "القيد", render: (d) => d.journal_number ?? "—" },
            ]}
            rows={depreciations.data ?? []}
            rowKey={(d) => d.id}
  tableClassName="table--mobile-cards"
/>
        )}
      </Card>
        </>
      )}
      </div>
      {showPrint && (
        <TablePrintPreview
          source={printRef}
          docType="assets_depreciation"
          title="الإهلاك"
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
