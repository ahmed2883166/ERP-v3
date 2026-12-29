// تقارير الأصول — تابات جوه شاشة سجل الأصول.
//
// شاشة `/assets/reports` اتشالت (٢٧/١٢) لأنها كانت شاشة تانية لنفس بيانات
// سجل الأصول. اللي كان فيها ومالوش بديل (سجل الأصول بقيمته الدفترية ·
// سجل الاستبعادات · سجل استبدالات المكونات) انتقل هنا تابّات جوه سجل
// الأصول نفسه. حركة الإهلاك للفترة ومطابقة 1400/1410 موجودة في
// `/reports/period-depreciation` — فمافيش تكرار.
import { useState } from "react";
import {
  assetsApi,
  companyIdOf,
  fmtMoney,
  type AssetDisposal,
  type AssetReplacement,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, DataTable, ErrorBox, Loading, useLoad } from "../../components/ui";
import { ReportToolbar } from "../../components/ReportToolbar";
import { useCompanyHeader } from "../../components/PrintPreview";
import { ReportPrintHost, useReportPrint } from "../../components/reportPrintHost";
import { StatementSheet } from "../../components/StatementSheet";
import { fmtDateArLong } from "../../datesAr";
import { todayISO } from "../../dates";
import { fmtDateDMY } from "../../dates";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

const SOURCE_LABELS: Record<string, string> = {
  CASH: "نقدي",
  SUPPLIER_INVOICE: "فاتورة مورّد",
  WARRANTY: "ضمان",
};

type TabKey = "register" | "disposals" | "replacements";

const TABS: { key: TabKey; label: string }[] = [
  { key: "register", label: "سجل الأصول" },
  { key: "disposals", label: "الاستبعادات" },
  { key: "replacements", label: "استبدالات المكونات" },
];

export function AssetsReportsTabs({
  onShowSchedule,
}: {
  onShowSchedule?: (assetId: number) => void;
}) {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const [tab, setTab] = useState<TabKey>("register");
  // طباعة سجل الأصول: نفس صفوف الشاشة، بلا حساب جديد على الورق.
  const print = useReportPrint();
  const printHeader = useCompanyHeader(true);
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [reversingId, setReversingId] = useState<number | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const canReverseReplacement = hasPerm("assets:edit");

  const register = useLoad(() => assetsApi.registerReport(companyId ?? 0), [companyId]);
  const disposals = useLoad<AssetDisposal[]>(() => assetsApi.disposals.list(companyId ?? 0), [companyId]);
  const replacements = useLoad<AssetReplacement[]>(
    () => assetsApi.replacements.list(companyId ?? 0),
    [companyId],
  );

  const reverseDisposal = async (disposal: AssetDisposal) => {
    const target = disposal.component_code
      ? `المكوّن ${disposal.component_code} من الأصل ${disposal.asset_code ?? disposal.asset}`
      : `الأصل ${disposal.asset_code ?? disposal.asset}`;
    if (
      !window.confirm(`عكس استبعاد ${target}؟ سيُرحَّل قيد عكسي وتعود حالة الأصل أو المكوّن كما كانت.`)
    ) {
      return;
    }
    setReversingId(disposal.id);
    setActionError(null);
    try {
      const reversed = await assetsApi.disposals.reverse(disposal.id);
      disposals.setData((disposals.data ?? []).map((row) => (row.id === reversed.id ? reversed : row)));
      register.setData(await assetsApi.registerReport(companyId ?? 0));
      setSuccess("تم عكس الاستبعاد وترحيل القيد العكسي.");
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر عكس الاستبعاد");
    } finally {
      setReversingId(null);
    }
  };

  const reverseReplacement = async (replacement: AssetReplacement) => {
    if (
      !window.confirm(
        `عكس استبدال المكوّن ${replacement.old_component_code ?? ""} ← ${replacement.new_component_code ?? ""} في الأصل ${replacement.asset_code ?? ""}؟ سيُعكس قيدا الشراء والتقاعد ويعود المكوّن القديم نشطًا.`,
      )
    ) {
      return;
    }
    setActionError(null);
    setReversingId(replacement.id);
    try {
      await assetsApi.replacements.reverse(replacement.id);
      replacements.setData(await assetsApi.replacements.list(companyId ?? 0));
      register.setData(await assetsApi.registerReport(companyId ?? 0));
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر عكس الاستبدال");
    } finally {
      setReversingId(null);
    }
  };

  return (
    <Card title="تقارير الأصول">
      <div className="tabs" role="tablist" aria-label="تقارير الأصول">
        {TABS.map((item) => (
          <button
            key={item.key}
            type="button"
            role="tab"
            aria-selected={tab === item.key}
            className={`btn btn-sm ${tab === item.key ? "btn-primary" : "btn-outline-secondary"}`}
            onClick={() => setTab(item.key)}
          >
            {item.label}
          </button>
        ))}
      </div>
      {actionError && <ErrorBox message={actionError} />}
      {success && <p className="muted">{success}</p>}

      {tab === "register" && (
        <>
          <ReportToolbar
            path="/assets/reports/register/"
            query={`company=${companyId ?? 0}`}
            disabled={!register.data}
            onPrint={register.data ? print.start : undefined}
          />
          {print.printing && register.data && (
            <ReportPrintHost paper="a4-landscape" onDone={print.stop}>
              <StatementSheet
                title="سجل الأصول"
                header={{
                  companyName: printHeader?.name,
                  logo: printHeader?.logo,
                  address: printHeader?.address,
                  taxNumber: printHeader?.tax_number,
                  phone: printHeader?.phone,
                  email: printHeader?.email,
                }}
                printDate={fmtDateArLong(todayISO())}
                paper="a4-landscape"
                columns={[
                  { label: "الكود" },
                  { label: "الاسم" },
                  { label: "الفئة" },
                  { label: "القيمة الدفترية", numeric: true },
                  { label: "الحالة" },
                ]}
                rows={register.data.rows.map((row) => ({
                  cells: [
                    row.code,
                    row.name,
                    row.category,
                    fmtMoney(row.net_book_value),
                    row.status === "ACTIVE" ? "نشط" : "مستبعد",
                  ],
                }))}
                footerNote={`إجمالي التكلفة ${fmtMoney(register.data.totals.cost)} — صافي القيمة الدفترية ${fmtMoney(register.data.totals.net_book_value)}`}
              />
            </ReportPrintHost>
          )}
          {register.loading ? (
            <Loading />
          ) : register.error ? (
            <ErrorBox message={register.error} />
          ) : (
            <>
              <p>
                إجمالي التكلفة {fmtMoney(register.data?.totals.cost)} — مجمع الإهلاك{" "}
                {fmtMoney(register.data?.totals.accumulated)} — صافي القيمة الدفترية{" "}
                {fmtMoney(register.data?.totals.net_book_value)}
              </p>
              <DataTable
                columns={[
                  { key: "code", header: "الكود", render: (row) => row.code },
                  { key: "name", header: "الاسم", render: (row) => row.name },
                  { key: "category", header: "الفئة", render: (row) => row.category },
                  {
                    key: "net_book_value",
                    header: "القيمة الدفترية",
                    numeric: true,
                    render: (row) => fmtMoney(row.net_book_value),
                  },
                  {
                    key: "status",
                    header: "الحالة",
                    render: (row) => (row.status === "ACTIVE" ? "نشط" : "مستبعد"),
                  },
                  {
                    key: "actions",
                    header: "إجراءات",
                    render: (row) => (
                      <Button
                        variant="outline-primary"
                        size="sm"
                        type="button"
                        disabled={!onShowSchedule}
                        onClick={() => onShowSchedule?.(row.id)}
                      >
                        جدول الإهلاك
                      </Button>
                    ),
                  },
                ]}
                rows={register.data?.rows ?? []}
                rowKey={(row) => row.id}
                tableClassName="table--mobile-cards"
              />
            </>
          )}
        </>
      )}

      {tab === "disposals" && (
        <>
          {disposals.loading ? (
            <Loading />
          ) : disposals.error ? (
            <ErrorBox message={disposals.error} />
          ) : (disposals.data ?? []).length === 0 ? (
            <EmptyState title="لا توجد استبعادات بعد." />
          ) : (
            <DataTable
              columns={[
                { key: "asset", header: "الأصل", render: (row) => <>{row.asset_code} — {row.asset_name}</> },
                { key: "component", header: "المكوّن", render: (row) => row.component_code ?? "الأصل كله" },
                {
                  key: "date",
                  header: "التاريخ",
                  className: "nowrap",
                  render: (row) => fmtDateDMY(row.disposal_date),
                },
                {
                  key: "net_book_value",
                  header: "القيمة الدفترية",
                  numeric: true,
                  render: (row) => fmtMoney(row.net_book_value),
                },
                {
                  key: "status",
                  header: "الحالة",
                  render: (row) => (row.reversal_journal || row.reversed_at ? "معكوس" : "ساري"),
                },
                {
                  key: "actions",
                  header: "إجراءات",
                  render: (row) => (
                    <>
                      {row.reversal_journal || row.reversed_at ? (
                        "—"
                      ) : (
                        <Button
                          variant="outline-danger"
                          size="sm"
                          type="button"
                          disabled={reversingId !== null}
                          onClick={() => void reverseDisposal(row)}
                        >
                          {reversingId === row.id ? "جارٍ العكس…" : "عكس الاستبعاد"}
                        </Button>
                      )}{" "}
                      <Button
                        variant="outline-secondary"
                        size="sm"
                        type="button"
                        onClick={() => setExpandedId(expandedId === row.id ? null : row.id)}
                      >
                        {expandedId === row.id ? "إخفاء التفاصيل" : "التفاصيل"}
                      </Button>
                    </>
                  ),
                },
              ]}
              rows={disposals.data ?? []}
              renderDetailRow={(row) =>
                expandedId === row.id ? (
                  <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
                    <span>المتحصلات: <strong>{fmtMoney(row.proceeds)}</strong></span>
                    <span>الربح: <strong>{fmtMoney(row.gain)}</strong></span>
                    <span>الخسارة: <strong>{fmtMoney(row.loss)}</strong></span>
                    <span>القيد: <strong>{row.journal_number ?? "—"}</strong></span>
                  </div>
                ) : null
              }
              rowKey={(row) => row.id}
              tableClassName="table--mobile-cards"
            />
          )}
        </>
      )}

      {tab === "replacements" && (
        <>
          {replacements.loading ? (
            <Loading />
          ) : replacements.error ? (
            <ErrorBox message={replacements.error} />
          ) : (replacements.data ?? []).length === 0 ? (
            <EmptyState title="لا توجد استبدالات بعد." />
          ) : (
            <DataTable
              columns={[
                { key: "asset", header: "الأصل", render: (row) => row.asset_code },
                {
                  key: "components",
                  header: "القديم ← الجديد",
                  render: (row) => <>{row.old_component_code} ← {row.new_component_code}</>,
                },
                {
                  key: "date",
                  header: "التاريخ",
                  className: "nowrap",
                  render: (row) => fmtDateDMY(row.replacement_date),
                },
                { key: "cost", header: "التكلفة الجديدة", numeric: true, render: (row) => fmtMoney(row.new_cost) },
                {
                  key: "status",
                  header: "الحالة",
                  render: (row) => (row.status === "REVERSED" ? "معكوس" : "مرحّل"),
                },
                {
                  key: "actions",
                  header: "إجراءات",
                  render: (row) => (
                    <>
                      {canReverseReplacement && row.status !== "REVERSED" ? (
                        <Button
                          variant="outline-danger"
                          size="sm"
                          type="button"
                          disabled={reversingId === row.id}
                          onClick={() => void reverseReplacement(row)}
                        >
                          {reversingId === row.id ? "جارٍ العكس…" : "عكس الاستبدال"}
                        </Button>
                      ) : (
                        "—"
                      )}{" "}
                      <Button
                        variant="outline-secondary"
                        size="sm"
                        type="button"
                        onClick={() => setExpandedId(expandedId === row.id ? null : row.id)}
                      >
                        {expandedId === row.id ? "إخفاء التفاصيل" : "التفاصيل"}
                      </Button>
                    </>
                  ),
                },
              ]}
              rows={replacements.data ?? []}
              renderDetailRow={(row) =>
                expandedId === row.id ? (
                  <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
                    <span>
                      المصدر:{" "}
                      <strong>
                        {SOURCE_LABELS[row.purchase_source] ?? row.purchase_source}
                        {row.is_warranty ? " (ضمان)" : ""}
                      </strong>
                    </span>
                    <span>قيد الشراء: <strong>{row.purchase_journal_number ?? "—"}</strong></span>
                    <span>قيد التقاعد: <strong>{row.retirement_journal_number ?? "—"}</strong></span>
                  </div>
                ) : null
              }
              rowKey={(row) => row.id}
              tableClassName="table--mobile-cards"
            />
          )}
        </>
      )}
    </Card>
  );
}
