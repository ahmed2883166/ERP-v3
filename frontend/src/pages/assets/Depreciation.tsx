import { useRef, useState, type FormEvent } from "react";
import { Link, useMatch } from "react-router-dom";
import {
  assetsApi,
  companyIdOf,
  fmtMoney,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad,
  DataTable,
} from "../../components/ui";
import { TablePrintPreview } from "../../components/TablePrint";
import { Button } from "../../components/Button";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { EmptyState } from "../../components/EmptyState";

export default function DepreciationPage() {
  const [journalFor, setJournalFor] = useState<number | null>(null);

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
  // حركة الإهلاك لشهر: الشهر يُفلتر على الخادم (period_from/period_to).
  const [movementMonth, setMovementMonth] = useState(() => {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
  });

  const movementRange = (() => {
    const [yearPart, monthPart] = movementMonth.split("-").map((value) => Number(value));
    if (!yearPart || !monthPart) return { from: "", to: "" };
    const lastDay = new Date(yearPart, monthPart, 0).getDate();
    return { from: `${movementMonth}-01`, to: `${movementMonth}-${String(lastDay).padStart(2, "0")}` };
  })();
  const movementDepreciations = useLoad(
    () =>
      assetsApi.depreciations.list(companyId ?? 0, {
        periodFrom: movementRange.from,
        periodTo: movementRange.to,
      }),
    [companyId, movementRange.from, movementRange.to],
  );
  const movement = (() => {
    const rows = (movementDepreciations.data ?? []).filter((row) =>
      String(row.period_date ?? "").startsWith(movementMonth),
    );
    const byAsset = new Map<
      number,
      { code: string; name: string; units: number; amount: number; entries: Set<string>; entryIds: Set<number> }
    >();
    for (const row of rows) {
      const entry = byAsset.get(row.asset) ?? {
        code: row.asset_code ?? String(row.asset),
        name: row.asset_name ?? "",
        units: 0,
        amount: 0,
        entries: new Set<string>(),
        entryIds: new Set<number>(),
      };
      entry.units += 1;
      entry.amount += Number(row.amount ?? 0);
      if (row.journal_number) entry.entries.add(row.journal_number);
      // معرّف القيد لازم لفتح الكارت: الرقم وحده مايفتحش حاجة.
      if (row.journal_entry) entry.entryIds.add(row.journal_entry);
      byAsset.set(row.asset, entry);
    }
    const list = [...byAsset.values()].sort((a, b) => a.code.localeCompare(b.code));
    const total = list.reduce((sum, row) => sum + row.amount, 0);
    const entries = new Set<string>();
    for (const row of list) for (const entry of row.entries) entries.add(entry);
    return { rows: list, total, units: rows.length, entries: entries.size };
  })();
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

      <div className="no-print row-actions" style={{ marginBottom: "0.75rem" }}>
        {/* مدخل تشغيل الشهر: المسار /assets/depreciation/run موجود، وبلا الرابط
            ده صاحب assets:post مالوش طريق ظاهر ليه من الشاشة. */}
        {!isRun && canPost && (
          <Link className="btn btn-outline-secondary" to="/assets/depreciation/run">
            تشغيل إهلاك شهر
          </Link>
        )}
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
      {/* «حركة الإهلاك للفترة»: تجميع أقساط الشهر على الأصل مع عدد
          الوحدات وقيود الشهر — انتقلت من شاشة تقارير الأصول اللي اتشالت
          (٢٧/١٢). قائمة الأقساط الخام ما بقتش هنا: التفصيل لكل أصل في
          «إهلاك الفترة ومطابقة 1400/1410» (/reports/period-depreciation). */}
      <Card title="حركة الإهلاك للفترة">
        <div className="form-grid">
          <label className="field">
            <span>الشهر</span>
            <input
              type="month"
              value={movementMonth}
              onChange={(event) => setMovementMonth(event.target.value)}
            />
          </label>
        </div>
        {movementDepreciations.loading ? (
          <Loading />
        ) : movementDepreciations.error ? (
          <ErrorBox message={movementDepreciations.error} />
        ) : movement.rows.length === 0 ? (
          <EmptyState title={`لا إهلاك مرحّل في ${movementMonth} — شغّل إهلاك الشهر.`} />
        ) : (
          <>
            <p className="muted">
              إجمالي الإهلاك المرحّل في {movementMonth.split("-").reverse().join("/")}:{" "}
              <strong>{fmtMoney(movement.total)}</strong> — {movement.units} قسطًا على{" "}
              {movement.rows.length} أصل في {movement.entries} قيدًا.
            </p>
            <DataTable
              columns={[
                {
                  key: "asset",
                  header: "الأصل",
                  render: (row) => (
                    <>
                      {row.code}
                      <span className="cell-sub">{row.name}</span>
                    </>
                  ),
                },
                { key: "units", header: "الوحدات", numeric: true, render: (row) => `${row.units} قسطًا` },
                { key: "amount", header: "المبلغ", numeric: true, render: (row) => fmtMoney(row.amount) },
                {
                  key: "entries",
                  header: "القيود",
                  render: (row) => {
                    const firstId = [...row.entryIds][0];
                    return (
                      <>
                        {`${row.entries.size} قيدًا`}
                        {firstId ? (
                          <div>
                            <JournalInlineLink
                              number={[...row.entries][0]}
                              onClick={() => setJournalFor(firstId)}
                            />
                          </div>
                        ) : null}
                      </>
                    );
                  },
                },
              ]}
              rows={movement.rows}
              rowKey={(row) => row.code}
              tableClassName="table--mobile-cards"
            />
          </>
        )}
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد الإهلاك" onClose={() => setJournalFor(null)} />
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
