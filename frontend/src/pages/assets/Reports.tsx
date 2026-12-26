import { useMemo, useRef, useState } from "react";
import {
  apiGet,
  assetsApi,
  companyIdOf,
  fmtMoney,
  type AssetDisposal,
  type AssetReplacement,
  type AssetSchedule,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad,
  DataTable,
} from "../../components/ui";
import { ReportToolbar } from "../../components/ReportToolbar";
import { fmtDateDMY, todayISO } from "../../dates";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { TablePrintPreview } from "../../components/TablePrint";

/** شهر من الخادم بصيغة YYYY-MM يُعرض MM/YYYY — نفس صيغة التواريخ في البرنامج. */
const fmtMonthMY = (value: string) => {
  const match = /^(\d{4})-(\d{2})$/.exec(String(value ?? ""));
  return match ? `${match[2]}/${match[1]}` : String(value ?? "—");
};

const SOURCE_LABELS: Record<string, string> = {
  CASH: "نقدي",
  SUPPLIER_INVOICE: "فاتورة مورّد",
  WARRANTY: "ضمان",
};

export default function ReportsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  // صف التفاصيل عند الطلب: صف واحد مفتوح في كل مرة.
  const [expandedId, setExpandedId] = useState<number | null>(null);
  // نقطة عكس الاستبدال في الخادم تتطلب صلاحية assets:edit.
  const canReverseReplacement = hasPerm("assets:edit");
  const companyId = companyIdOf(user);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [reversingId, setReversingId] = useState<number | null>(null);
  const [replacementError, setReplacementError] = useState<string | null>(
    null,
  );
  const [actionError, setActionError] = useState<string | null>(null);
  // حاوية الجداول المعروضة: ورقة الطباعة تنسخها كما هي ببنودها.
  const printRef = useRef<HTMLDivElement>(null);
  const [showPrint, setShowPrint] = useState(false);
  const [success, setSuccess] = useState<string | null>(null);
  // حركة الإهلاك لشهر: الشاشة كانت تعرض السجل والجدول والاستبعادات
  // والاستبدالات، ولا تعرض ما رُحّل فعلاً في فترة (مجموع الأقساط وقيودها).
  const [movementMonth, setMovementMonth] = useState(() => todayISO().slice(0, 7));

  const register = useLoad(
    () => assetsApi.registerReport(companyId ?? 0),
    [companyId],
  );
  // مطابقة السجل بالأستاذ كانت API بلا شاشة (دفعة ٤): فرق بين مستندات
  // الأصول وقيود حسابات الفئات لا يظهر في أي مخرج يراه المحاسب.
  const reconciliation = useLoad(
    () =>
      apiGet<{
        rows: {
          asset_account: string;
          accumulated_account: string;
          categories: string[];
          assets: number;
          register_cost: string;
          register_accumulated: string;
          ledger_cost: string;
          ledger_accumulated: string;
          cost_difference: string;
          accumulated_difference: string;
          matches: boolean;
        }[];
        unmapped: { category: string }[];
        basis_note?: string;
        matches: boolean;
      }>(`/assets/reports/register/reconciliation/?company=${companyId ?? 0}`),
    [companyId],
  );
  const disposals = useLoad(
    () => assetsApi.disposals.list(companyId ?? 0),
    [companyId],
  );
  const replacements = useLoad(
    () => assetsApi.replacements.list(companyId ?? 0),
    [companyId],
  );
  const schedule = useLoad<AssetSchedule | null>(
    () =>
      selectedId != null
        ? assetsApi.assets.schedule(selectedId)
        : Promise.resolve(null),
    [selectedId],
  );
  // الفترة تُفلتر على الخادم: الشهر المختار فقط، لا كل أقساط الشركة.
  const movementRange = useMemo(() => {
    const [year, month] = movementMonth.split("-").map((v) => Number(v));
    if (!year || !month) return { from: "", to: "" };
    const lastDay = new Date(year, month, 0).getDate();
    return {
      from: `${movementMonth}-01`,
      to: `${movementMonth}-${String(lastDay).padStart(2, "0")}`,
    };
  }, [movementMonth]);
  const depreciations = useLoad(
    () =>
      assetsApi.depreciations.list(companyId ?? 0, {
        periodFrom: movementRange.from,
        periodTo: movementRange.to,
      }),
    [companyId, movementRange.from, movementRange.to],
  );
  // أقساط الشهر المختار مجمّعة على الأصل: القسط يُرحَّل لوحدة (أصل أو مكوّن)
  // وقيد الشهر مجمّع، فالعرض على مستوى الأصل مع عدد وحداته وقيوده.
  const movement = (() => {
    const rows = (depreciations.data ?? []).filter((d) =>
      String(d.period_date ?? "").startsWith(movementMonth),
    );
    const byAsset = new Map<
      number,
      { code: string; name: string; units: number; amount: number; entries: Set<string> }
    >();
    for (const d of rows) {
      const row = byAsset.get(d.asset) ?? {
        code: d.asset_code ?? String(d.asset),
        name: d.asset_name ?? "",
        units: 0,
        amount: 0,
        entries: new Set<string>(),
      };
      row.units += 1;
      row.amount += Number(d.amount ?? 0);
      if (d.journal_number) row.entries.add(d.journal_number);
      byAsset.set(d.asset, row);
    }
    const list = [...byAsset.values()].sort((a, b) => a.code.localeCompare(b.code));
    const total = list.reduce((sum, r) => sum + r.amount, 0);
    const entries = new Set<string>();
    for (const r of list) for (const e of r.entries) entries.add(e);
    return { rows: list, total, units: rows.length, entries: entries.size };
  })();

  const reverseDisposal = async (disposal: AssetDisposal) => {
    const target = disposal.component_code
      ? `المكوّن ${disposal.component_code} من الأصل ${disposal.asset_code ?? disposal.asset}`
      : `الأصل ${disposal.asset_code ?? disposal.asset}`;
    if (
      !window.confirm(
        `عكس استبعاد ${target}؟ سيُرحَّل قيد عكسي وتعود حالة الأصل أو المكوّن كما كانت.`,
      )
    ) {
      return;
    }
    setReversingId(disposal.id);
    setActionError(null);
    setSuccess(null);
    try {
      const reversed = await assetsApi.disposals.reverse(disposal.id);
      disposals.setData(
        (disposals.data ?? []).map((d) => (d.id === reversed.id ? reversed : d)),
      );
      register.setData(await assetsApi.registerReport(companyId ?? 0));
      setSuccess("تم عكس الاستبعاد وترحيل القيد العكسي.");
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر عكس الاستبعاد");
    } finally {
      setReversingId(null);
    }
  };

  const reverseReplacement = async (r: AssetReplacement) => {
    if (
      !window.confirm(
        `عكس استبدال المكوّن ${r.old_component_code ?? ""} ← ${r.new_component_code ?? ""} في الأصل ${r.asset_code ?? ""}؟ سيُعكس قيدا الشراء والتقاعد ويعود المكوّن القديم نشطًا.`,
      )
    )
      return;
    setReplacementError(null);
    setReversingId(r.id);
    try {
      await assetsApi.replacements.reverse(r.id);
      replacements.setData(
        await assetsApi.replacements.list(companyId ?? 0),
      );
      register.setData(await assetsApi.registerReport(companyId ?? 0));
    } catch (err) {
      setReplacementError(
        err instanceof Error ? err.message : "تعذّر عكس الاستبدال",
      );
    } finally {
      setReversingId(null);
    }
  };

  return (
    <div>
      <PageHeader
        title="تقارير الأصول الثابتة"
        subtitle="سجل الأصول بقيمه الدفترية، جدول الإهلاك، حركة الإهلاك للفترة، وسجل الاستبعادات والاستبدالات"
      />
      <ErrorBox message={actionError} />
      {success && <div className="alert-success">{success}</div>}
      <div className="no-print" style={{ marginBottom: "0.75rem" }}>
        <Button variant="outline-secondary" type="button" onClick={() => setShowPrint(true)}>
          طباعة / PDF
        </Button>
      </div>
      <div ref={printRef}>
      <Card title="سجل الأصول">
        <ReportToolbar
          path="/assets/reports/register/"
          query={`company=${companyId ?? 0}`}
          disabled={!register.data}
        />
        {register.loading ? (
          <Loading />
        ) : register.error ? (
          <ErrorBox message={register.error} />
        ) : (
          <>
            <p>
              إجمالي التكلفة {fmtMoney(register.data?.totals.cost)} — مجمع
              الإهلاك {fmtMoney(register.data?.totals.accumulated)} — صافي
              القيمة الدفترية {fmtMoney(register.data?.totals.net_book_value)}
            </p>
            <DataTable
              columns={[
                         { key: "c1", header: "الكود", render: (r) => r.code },
                         { key: "c2", header: "الاسم", render: (r) => r.name },
                         { key: "c3", header: "الفئة", render: (r) => r.category },
                         {
                  key: "c6",
                  header: "القيمة الدفترية",
                  numeric: true,
                  render: (r) => fmtMoney(r.net_book_value),
                },
                         { key: "c7", header: "الحالة", render: (r) => r.status === "ACTIVE" ? "نشط" : "مستبعد" },
                         {
                  key: "actions",
                  header: "إجراءات",
                  render: (r) => (
                    <Button variant="outline-primary" size="sm" type="button" onClick={() => setSelectedId(r.id)}
                    >
                      جدول الإهلاك
                    </Button>
                  ),
                },
                       ]}
              rows={register.data?.rows ?? []}
              rowKey={(r) => r.id}
  tableClassName="table--mobile-cards"
/>
          </>
        )}
      </Card>

      <Card title="مطابقة سجل الأصول بالأستاذ">
        <ReportToolbar
          path="/assets/reports/register/reconciliation/"
          query={`company=${companyId ?? 0}`}
          disabled={!reconciliation.data}
        />
        {reconciliation.loading ? (
          <Loading />
        ) : reconciliation.error ? (
          <ErrorBox message={reconciliation.error} />
        ) : !reconciliation.data || reconciliation.data.rows.length === 0 ? (
          <EmptyState title="لا فئات أصول مربوطة بحسابات للمطابقة بعد." />
        ) : (
          <>
            <p className="muted">
              {reconciliation.data.matches
                ? "السجل مطابق للأستاذ في التكلفة والمجمع."
                : "يوجد فرق بين السجل والأستاذ — راجع الصفوف المعلَّمة قبل الإقفال."}
            </p>
            <DataTable
              columns={[
                         {
                  key: "c1",
                  header: "حساب الأصل / المجمع",
                  render: (r) => <>{r.asset_account} / {r.accumulated_account}</>,
                },
                         { key: "c2", header: "الفئات", render: (r) => r.categories.join("، ") },
                         { key: "c3", header: "الأصول", numeric: true, render: (r) => r.assets },
                         {
                  key: "c4",
                  header: "تكلفة السجل",
                  numeric: true,
                  render: (r) => fmtMoney(r.register_cost),
                },
                         {
                  key: "c6",
                  header: "فرق التكلفة",
                  numeric: true,
                  render: (r) => fmtMoney(r.cost_difference),
                },
                         {
                  key: "c10",
                  header: "الحالة",
                  render: (r) => r.matches ? "مطابق" : <span className="badge badge-off">فرق</span>,
                },
                       ]}
              rows={reconciliation.data.rows}
              rowKey={(r) => `${r.asset_account}-${r.accumulated_account}`}
  tableClassName="table--mobile-cards"
/>
            {reconciliation.data.unmapped.length > 0 && (
              <p className="muted">
                فئات بلا حساب مربوط لم تدخل المطابقة:{" "}
                {reconciliation.data.unmapped.map((u) => u.category).join("، ")}
              </p>
            )}
            {reconciliation.data.basis_note && (
              <p className="muted">{reconciliation.data.basis_note}</p>
            )}
          </>
        )}
      </Card>

      <Card title="حركة الإهلاك للفترة">
        <div className="form-grid no-print">
          <label className="field">
            <span>الشهر</span>
            <input
              type="month"
              value={movementMonth}
              onChange={(e) => setMovementMonth(e.target.value)}
            />
          </label>
        </div>
        {depreciations.loading ? (
          <Loading />
        ) : depreciations.error ? (
          <ErrorBox message={depreciations.error} />
        ) : movement.rows.length === 0 ? (
          <EmptyState title={`لا إهلاك مرحّل في ${fmtMonthMY(movementMonth)} — شغّل إهلاك الشهر من شاشة الإهلاك.`} />
        ) : (
          <>
            <p>
              إجمالي الإهلاك المرحّل في {fmtMonthMY(movementMonth)}:{" "}
              <strong>{fmtMoney(movement.total)}</strong> — {movement.units} قسطًا
              على {movement.rows.length} أصلًا — {movement.entries} قيدًا.
            </p>
            <DataTable
              columns={[
                { key: "c1", header: "الكود", render: (r) => r.code },
                { key: "c2", header: "الأصل", render: (r) => r.name },
                { key: "c3", header: "أقساط", numeric: true, render: (r) => r.units },
                { key: "c4", header: "الإهلاك", numeric: true, render: (r) => fmtMoney(r.amount) },
                { key: "c5", header: "القيود", render: (r) => [...r.entries].join("، ") || "—" },
              ]}
              rows={movement.rows}
              rowKey={(r) => r.code}
  tableClassName="table--mobile-cards"
/>
          </>
        )}
      </Card>

      {selectedId != null && (
        <Card title="جدول إهلاك الأصل">
          {schedule.loading ? (
            <Loading />
          ) : schedule.error ? (
            <ErrorBox message={schedule.error} />
          ) : schedule.data ? (
            <>
              <p className="muted">
                {schedule.data.asset} — {schedule.data.asset_name} — إجمالي
                شهري {fmtMoney(schedule.data.totals.monthly)}
              </p>
              {schedule.data.units.map((u) => (
                <div key={u.component ?? "base"}>
                  <h3>
                    {u.component_name} — شهري {fmtMoney(u.monthly_amount)}
                  </h3>
                  <DataTable
                    columns={[
                      { key: "c1", header: "الشهر", render: (p) => fmtMonthMY(p.period) },
                      {
                        key: "c2",
                        header: "القسط المتوقع",
                        numeric: true,
                        render: (p) => fmtMoney(p.amount),
                      },
                    ]}
                    rows={u.projection.slice(0, 24)}
                    rowKey={(p) => p.period}
  tableClassName="table--mobile-cards"
/>
                  {u.projection.length > 24 && (
                    <p className="muted">
                      …و {u.projection.length - 24} شهرًا آخر حتى نفاد القيمة
                      القابلة للإهلاك.
                    </p>
                  )}
                </div>
              ))}
            </>
          ) : null}
        </Card>
      )}

      {(disposals.data ?? []).length === 0 && !disposals.loading && !disposals.error ? (
        <p className="muted">سجل الاستبعادات: لا توجد استبعادات بعد.</p>
      ) : (
      <Card title="سجل الاستبعادات">
        {disposals.loading ? (
          <Loading />
        ) : disposals.error ? (
          <ErrorBox message={disposals.error} />
        ) : (disposals.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد استبعادات بعد." />
        ) : (
          <DataTable
            columns={[
                       { key: "c1", header: "الأصل", render: (d) => <>{d.asset_code} — {d.asset_name}</> },
                       { key: "c2", header: "المكوّن", render: (d) => d.component_code ?? "الأصل كله" },
                       {
                key: "c3",
                header: "التاريخ",
                className: "nowrap",
                render: (d) => fmtDateDMY(d.disposal_date),
              },
                       {
                key: "c5",
                header: "القيمة الدفترية",
                numeric: true,
                render: (d) => fmtMoney(d.net_book_value),
              },
                       {
                key: "c9",
                header: "الحالة",
                render: (d) => d.reversal_journal || d.reversed_at ? "معكوس" : "ساري",
              },
                       {
                key: "actions",
                header: "إجراءات",
                render: (d) => (
                  <>
                  {d.reversal_journal || d.reversed_at ? (
                   "—"
                 ) : (
                   <Button variant="outline-danger" size="sm" type="button" disabled={reversingId !== null} onClick={() => void reverseDisposal(d)}
                   >
                     {reversingId === d.id ? "جارٍ العكس…" : "عكس الاستبعاد"}
                   </Button>
                 )}{" "}
                  <Button
                    variant="outline-secondary"
                    size="sm"
                    type="button"
                    onClick={() => setExpandedId(expandedId === d.id ? null : d.id)}
                  >
                    {expandedId === d.id ? "إخفاء التفاصيل" : "التفاصيل"}
                  </Button>
                  </>
                ),
              },
                     ]}
            rows={disposals.data ?? []}
        renderDetailRow={(d) =>
          expandedId === d.id ? (
          <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
            <span>المتحصلات: <strong>{fmtMoney(d.proceeds)}</strong></span>
            <span>الربح: <strong>{fmtMoney(d.gain)}</strong></span>
            <span>الخسارة: <strong>{fmtMoney(d.loss)}</strong></span>
            <span>القيد: <strong>{d.journal_number ?? "—"}</strong></span>
          </div>
          ) : null
        }
            rowKey={(d) => d.id}
  tableClassName="table--mobile-cards"
/>
        )}
      </Card>
      )}

      {(replacements.data ?? []).length === 0 && !replacements.loading && !replacements.error ? (
        <p className="muted">سجل استبدالات المكونات: لا توجد استبدالات بعد.</p>
      ) : (
      <Card title="سجل استبدالات المكونات">
        {replacementError && <ErrorBox message={replacementError} />}
        {replacements.loading ? (
          <Loading />
        ) : replacements.error ? (
          <ErrorBox message={replacements.error} />
        ) : (replacements.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد استبدالات بعد." />
        ) : (
          <DataTable
            columns={[
                       { key: "c1", header: "الأصل", render: (r) => r.asset_code },
                       {
                key: "c2",
                header: "القديم ← الجديد",
                render: (r) => <>{r.old_component_code} ← {r.new_component_code}</>,
              },
                       {
                key: "c3",
                header: "التاريخ",
                className: "nowrap",
                render: (r) => fmtDateDMY(r.replacement_date),
              },
                       { key: "c4", header: "التكلفة الجديدة", numeric: true, render: (r) => fmtMoney(r.new_cost) },
                       { key: "c8", header: "الحالة", render: (r) => r.status === "REVERSED" ? "معكوس" : "مرحّل" },
                       {
                key: "actions",
                header: "إجراءات",
                render: (r) => (
                  <>
                  {canReverseReplacement && r.status !== "REVERSED" ? (
                   <Button variant="outline-danger" size="sm" type="button" disabled={reversingId === r.id} onClick={() => void reverseReplacement(r)}
                   >
                     {reversingId === r.id
                       ? "جارٍ العكس…"
                       : "عكس الاستبدال"}
                   </Button>
                 ) : (
                   "—"
                 )}{" "}
                  <Button
                    variant="outline-secondary"
                    size="sm"
                    type="button"
                    onClick={() => setExpandedId(expandedId === r.id ? null : r.id)}
                  >
                    {expandedId === r.id ? "إخفاء التفاصيل" : "التفاصيل"}
                  </Button>
                  </>
                ),
              },
                     ]}
            rows={replacements.data ?? []}
        renderDetailRow={(r) =>
          expandedId === r.id ? (
          <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
            <span>المصدر: <strong>{<>{SOURCE_LABELS[r.purchase_source] ?? r.purchase_source}{r.is_warranty ? " (ضمان)" : ""}</>}</strong></span>
            <span>قيد الشراء: <strong>{r.purchase_journal_number ?? "—"}</strong></span>
            <span>قيد التقاعد: <strong>{r.retirement_journal_number ?? "—"}</strong></span>
          </div>
          ) : null
        }
            rowKey={(r) => r.id}
  tableClassName="table--mobile-cards"
/>
        )}
      </Card>
      )}
      </div>
      {showPrint && (
        <TablePrintPreview
          source={printRef}
          docType="assets_register"
          title="تقارير الأصول الثابتة"
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
