// ثلاثة تقارير كانت الـAPI بتاعها جاهز ومفيش لها شاشة (٢٧/١٢):
//  ١) فجوات الحسابات الرقابية — /reports/control-account-gaps/
//  ٢) مقترحات إعادة الطلب — /reports/reorder-suggestions/
//  ٣) مطابقة قيمة المخزون بالدفتر — /reports/inventory-book-value-reconciliation/
// الشاشات هنا بتقرأ نفس الـendpoints بدون أي حساب في المتصفح.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import {
  Card,
  DataTable,
  ErrorBox,
  Loading,
  PageHeader,
  useLoad,
} from "../../components/ui";
import { ReportToolbar } from "../../components/ReportToolbar";
import { useCompanyHeader } from "../../components/PrintPreview";
import {
  ReportPrintHost,
  useReportPrint,
} from "../../components/reportPrintHost";
import { StatementSheet } from "../../components/StatementSheet";
import { fmtDateArLong } from "../../datesAr";
import { todayISO } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { today } from "../commercial";

interface GapRow {
  code: string;
  account: string;
  control_for: string;
  /** null = حساب بلا دفتر فرعي (الـAPI بيرجع null مش صفر). */
  subledger_total: string | null;
  ledger_balance: string | null;
  difference: string | null;
  status: string;
}

interface ControlAccountGaps {
  as_of: string;
  rows: GapRow[];
  gap_count: number;
  gap_total: string;
  unmapped_count: number;
  basis?: string;
}

export function ControlAccountGapsPage() {
  const { user } = useAuth();
  const print = useReportPrint();
  const printHeader = useCompanyHeader(true);
  const companyId = companyIdOf(user);
  const [asOf, setAsOf] = useState(today());
  const [applied, setApplied] = useState(today());
  const query = `company=${companyId}&as_of=${applied}`;
  const rep = useLoad<ControlAccountGaps>(
    () => apiGet<ControlAccountGaps>(`/reports/control-account-gaps/?${query}`),
    [companyId, applied],
  );
  const data = rep.data;

  return (
    <div>
      <PageHeader
        title="فجوات الحسابات الرقابية"
        subtitle="رصيد الحساب في الدفتر مقابل مجموع الدفتري الفرعي — الفرق يُعرض ولا يُسوّى"
      />
      <Card title="اختيار التاريخ">
        <div className="form-grid-inline">
          <label className="field">
            <span>في تاريخ</span>
            <DateInput value={asOf} onChange={setAsOf} />
          </label>
          <div className="form-actions">
            <Button
              variant="primary"
              type="button"
              onClick={() => setApplied(asOf)}
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="الفجوات">
        <ReportToolbar
          path="/reports/control-account-gaps/"
          query={query}
          disabled={!data}
          onPrint={data ? print.start : undefined}
        />
        {print.printing && data && (
          <ReportPrintHost paper="a4-landscape" onDone={print.stop}>
            <StatementSheet
              title="فجوات الحسابات الرقابية"
              header={{
                companyName: printHeader?.name,
                logo: printHeader?.logo,
                address: printHeader?.address,
                taxNumber: printHeader?.tax_number,
                phone: printHeader?.phone,
                email: printHeader?.email,
              }}
              period={`في تاريخ ${applied}`}
              printDate={fmtDateArLong(todayISO())}
              paper="a4-landscape"
              columns={[
                { label: "الحساب" },
                { label: "يراقب" },
                { label: "الدفتري الفرعي", numeric: true },
                { label: "رصيد الدفتر", numeric: true },
                { label: "الفرق", numeric: true },
                { label: "الحالة" },
              ]}
              rows={data.rows.map((row) => ({
                cells: [
                  `${row.account} (${row.code})`,
                  row.control_for || "—",
                  row.subledger_total == null
                    ? "—"
                    : fmtMoney(row.subledger_total),
                  row.ledger_balance == null
                    ? "—"
                    : fmtMoney(row.ledger_balance),
                  row.difference == null ? "—" : fmtMoney(row.difference),
                  row.status,
                ],
              }))}
              footerNote={`حسابات فيها فرق: ${data.gap_count} — إجمالي الفرق: ${fmtMoney(data.gap_total)}`}
            />
          </ReportPrintHost>
        )}

        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !data ? (
          <EmptyState title="لا توجد بيانات." />
        ) : (
          <>
            <div className="kpi-row">
              <div className="kpi">
                <span>حسابات فيها فرق</span>
                <strong>{data.gap_count}</strong>
              </div>
              <div className="kpi">
                <span>إجمالي الفرق</span>
                <strong>{fmtMoney(data.gap_total)}</strong>
              </div>
              <div className="kpi">
                <span>حسابات بلا ربط</span>
                <strong>{data.unmapped_count}</strong>
              </div>
            </div>
            {data.rows.length === 0 ? (
              <EmptyState title="كل الحسابات الرقابية مطابقة." />
            ) : (
              <DataTable
                columns={[
                  {
                    key: "account",
                    header: "الحساب",
                    text: true,
                    render: (row) => (
                      <>
                        {row.account}
                        <span className="cell-sub">{row.code}</span>
                      </>
                    ),
                  },
                  {
                    key: "control_for",
                    header: "يراقب",
                    text: true,
                    render: (row) => row.control_for || "—",
                  },
                  {
                    key: "subledger_total",
                    header: "الدفتري الفرعي",
                    numeric: true,
                    render: (row) =>
                      row.subledger_total == null
                        ? "—"
                        : fmtMoney(row.subledger_total),
                  },
                  {
                    key: "ledger_balance",
                    header: "رصيد الدفتر",
                    numeric: true,
                    render: (row) =>
                      row.ledger_balance == null
                        ? "—"
                        : fmtMoney(row.ledger_balance),
                  },
                  {
                    key: "difference",
                    header: "الفرق",
                    numeric: true,
                    render: (row) =>
                      row.difference == null ? "—" : fmtMoney(row.difference),
                  },
                  {
                    key: "status",
                    header: "الحالة",
                    // البادج بيقرأ status من الـAPI نفسه: «بلا دفتر فرعي» حالة
                    // تالتة مش صفر — الحكم على difference كان بيعرضها «مطابق».
                    render: (row) =>
                      row.status === "مطابق" ? (
                        <span className="badge badge-on">مطابق</span>
                      ) : row.status === "فرق يحتاج تسوية" ? (
                        <span className="badge badge-off">فرق</span>
                      ) : (
                        <span className="muted">{row.status || "—"}</span>
                      ),
                  },
                ]}
                rows={data.rows}
                rowKey={(row) => row.code}
                tableClassName="table--mobile-cards"
              />
            )}
            {data.basis && <p className="muted">{data.basis}</p>}
          </>
        )}
      </Card>
    </div>
  );
}

interface ReorderRow {
  product_id: number;
  product_name: string;
  sku?: string;
  branch_id: number;
  branch_name: string;
  branch_quantity: string;
  reorder_level: string;
  suggested_quantity: string;
  incoming_quantity?: string | null;
  net_suggested_quantity?: string | null;
  purchase_price?: string | null;
  estimated_value?: string | null;
}

interface ReorderSuggestions {
  as_of: string | null;
  rows: ReorderRow[];
  count: number;
  total_suggested_quantity: string;
  total_net_quantity: string;
  total_estimated_value: string | null;
}

export function ReorderSuggestionsPage() {
  const { user } = useAuth();
  const print = useReportPrint();
  const printHeader = useCompanyHeader(true);
  const companyId = companyIdOf(user);
  const [asOf, setAsOf] = useState("");
  const [applied, setApplied] = useState("");
  const query = `company=${companyId}${applied ? `&as_of=${applied}` : ""}`;
  const rep = useLoad<ReorderSuggestions>(
    () => apiGet<ReorderSuggestions>(`/reports/reorder-suggestions/?${query}`),
    [companyId, applied],
  );
  const data = rep.data;

  return (
    <div>
      <PageHeader
        title="مقترحات إعادة الطلب"
        subtitle="صف لكل صنف وفرع تحت حد الطلب — الكمية المقترحة والصافي بعد خصم الوارد من أوامر الشراء"
      />
      <Card title="التاريخ (اختياري)">
        <div className="form-grid-inline">
          <label className="field">
            <span>في تاريخ</span>
            <DateInput value={asOf} onChange={setAsOf} />
          </label>
          <div className="form-actions">
            <Button
              variant="primary"
              type="button"
              onClick={() => setApplied(asOf)}
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="المقترحات">
        <ReportToolbar
          path="/reports/reorder-suggestions/"
          query={query}
          disabled={!data}
          onPrint={data ? print.start : undefined}
        />
        {print.printing && data && (
          <ReportPrintHost paper="a4-landscape" onDone={print.stop}>
            <StatementSheet
              title="مقترحات إعادة الطلب"
              header={{
                companyName: printHeader?.name,
                logo: printHeader?.logo,
                address: printHeader?.address,
                taxNumber: printHeader?.tax_number,
                phone: printHeader?.phone,
                email: printHeader?.email,
              }}
              period={applied ? `في تاريخ ${applied}` : "بلا تاريخ محدد"}
              printDate={fmtDateArLong(todayISO())}
              paper="a4-landscape"
              columns={[
                { label: "الصنف" },
                { label: "الفرع" },
                { label: "رصيد الفرع", numeric: true },
                { label: "حد الطلب", numeric: true },
                { label: "الكمية المقترحة", numeric: true },
                { label: "الوارد", numeric: true },
                { label: "الصافي", numeric: true },
                { label: "القيمة التقديرية", numeric: true },
              ]}
              rows={data.rows.map((row) => ({
                cells: [
                  row.sku
                    ? `${row.product_name} (${row.sku})`
                    : row.product_name,
                  row.branch_name,
                  row.branch_quantity,
                  row.reorder_level,
                  row.suggested_quantity,
                  row.incoming_quantity ?? "—",
                  row.net_suggested_quantity ?? "—",
                  row.estimated_value == null
                    ? "—"
                    : fmtMoney(row.estimated_value),
                ],
              }))}
              footerNote={`أصناف مقترحة: ${data.count} — إجمالي الكمية: ${data.total_suggested_quantity}`}
            />
          </ReportPrintHost>
        )}

        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !data ? (
          <EmptyState title="لا توجد بيانات." />
        ) : data.rows.length === 0 ? (
          <EmptyState title="مفيش أصناف تحت حد الطلب." />
        ) : (
          <>
            <div className="kpi-row">
              <div className="kpi">
                <span>أصناف مقترحة</span>
                <strong>{data.count}</strong>
              </div>
              <div className="kpi">
                <span>إجمالي الكمية المقترحة</span>
                <strong>{data.total_suggested_quantity}</strong>
              </div>
              <div className="kpi">
                <span>الصافي بعد الوارد</span>
                <strong>{data.total_net_quantity}</strong>
              </div>
              <div className="kpi">
                <span>القيمة التقديرية</span>
                <strong>
                  {data.total_estimated_value == null
                    ? "—"
                    : fmtMoney(data.total_estimated_value)}
                </strong>
              </div>
            </div>
            <DataTable
              columns={[
                {
                  key: "product",
                  header: "الصنف",
                  text: true,
                  render: (row) => (
                    <>
                      {row.product_name}
                      {row.sku && <span className="cell-sub">{row.sku}</span>}
                    </>
                  ),
                },
                {
                  key: "branch_name",
                  header: "الفرع",
                  text: true,
                  render: (row) => row.branch_name,
                },
                {
                  key: "branch_quantity",
                  header: "رصيد الفرع",
                  numeric: true,
                  render: (row) => row.branch_quantity,
                },
                {
                  key: "reorder_level",
                  header: "حد الطلب",
                  numeric: true,
                  render: (row) => row.reorder_level,
                },
                {
                  key: "suggested_quantity",
                  header: "الكمية المقترحة",
                  numeric: true,
                  render: (row) => row.suggested_quantity,
                },
                {
                  key: "incoming_quantity",
                  header: "الوارد",
                  numeric: true,
                  render: (row) => row.incoming_quantity ?? "—",
                },
                {
                  key: "net_suggested_quantity",
                  header: "الصافي",
                  numeric: true,
                  render: (row) => row.net_suggested_quantity ?? "—",
                },
                {
                  key: "estimated_value",
                  header: "القيمة التقديرية",
                  numeric: true,
                  render: (row) =>
                    row.estimated_value == null
                      ? "—"
                      : fmtMoney(row.estimated_value),
                },
              ]}
              rows={data.rows}
              rowKey={(row) => `${row.branch_id}-${row.product_id}`}
              tableClassName="table--mobile-cards"
            />
          </>
        )}
      </Card>
    </div>
  );
}

interface BranchReconciliation {
  branch_id: number | null;
  branch_name: string;
  inventory_book_value: string;
  gl_1200_balance: string;
  difference: string;
  needs_review: boolean;
}

interface AccountReconciliation {
  account_code: string;
  account_name: string;
  inventory_book_value: string;
  gl_balance: string;
  difference: string;
  needs_review: boolean;
}

interface BookValueReconciliation {
  branches: BranchReconciliation[];
  accounts: AccountReconciliation[];
  rows_needing_review: number;
  accounts_needing_review: number;
}

export function InventoryBookValueReconciliationPage() {
  const { user } = useAuth();
  const print = useReportPrint();
  const printHeader = useCompanyHeader(true);
  const companyId = companyIdOf(user);
  const query = `company=${companyId}`;
  const rep = useLoad<BookValueReconciliation>(
    () =>
      apiGet<BookValueReconciliation>(
        `/reports/inventory-book-value-reconciliation/?${query}`,
      ),
    [companyId],
  );
  const data = rep.data;

  return (
    <div>
      <PageHeader
        title="مطابقة قيمة المخزون بالدفتر"
        subtitle="قيمة صفوف المخزون مقابل أرصدة كل حسابات المخزون (شجرة 1200 والحسابات المخصصة للأصناف) لكل فرع — الفرق يعني حركة رُحّلت على الحساب بلا تحديث قيمة الصف أو العكس"
      />
      <Card title="المطابقة">
        <ReportToolbar
          path="/reports/inventory-book-value-reconciliation/"
          query={query}
          disabled={!data}
          onPrint={data ? print.start : undefined}
        />
        {print.printing && data && (
          <ReportPrintHost paper="a4-landscape" onDone={print.stop}>
            <StatementSheet
              title="مطابقة قيمة المخزون بالدفتر"
              header={{
                companyName: printHeader?.name,
                logo: printHeader?.logo,
                address: printHeader?.address,
                taxNumber: printHeader?.tax_number,
                phone: printHeader?.phone,
                email: printHeader?.email,
              }}
              period={"لكل فرع"}
              printDate={fmtDateArLong(todayISO())}
              paper="a4-landscape"
              columns={[
                { label: "الفرع" },
                { label: "قيمة المخزون", numeric: true },
                { label: "رصيد حسابات المخزون", numeric: true },
                { label: "الفرق", numeric: true },
                { label: "الحالة" },
              ]}
              rows={data.branches.map((row) => ({
                cells: [
                  row.branch_name,
                  fmtMoney(row.inventory_book_value),
                  fmtMoney(row.gl_1200_balance),
                  fmtMoney(row.difference),
                  row.needs_review ? "مراجعة" : "مطابق",
                ],
              }))}
              footerNote={`فروع تحتاج مراجعة: ${data.rows_needing_review}`}
            />
          </ReportPrintHost>
        )}

        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !data ? (
          <EmptyState title="لا توجد بيانات." />
        ) : data.branches.length === 0 ? (
          <EmptyState title="لا توجد فروع." />
        ) : (
          <>
            <div className="kpi-row">
              <div className="kpi">
                <span>فروع تحتاج مراجعة</span>
                <strong>{data.rows_needing_review}</strong>
              </div>
            </div>
            <DataTable
              columns={[
                {
                  key: "branch_name",
                  header: "الفرع",
                  text: true,
                  render: (row) => row.branch_name,
                },
                {
                  key: "inventory_book_value",
                  header: "قيمة المخزون",
                  numeric: true,
                  render: (row) => fmtMoney(row.inventory_book_value),
                },
                {
                  key: "gl_1200_balance",
                  header: "رصيد حسابات المخزون",
                  numeric: true,
                  render: (row) => fmtMoney(row.gl_1200_balance),
                },
                {
                  key: "difference",
                  header: "الفرق",
                  numeric: true,
                  render: (row) => fmtMoney(row.difference),
                },
                {
                  key: "status",
                  header: "الحالة",
                  render: (row) =>
                    row.needs_review ? (
                      <span className="badge badge-off">مراجعة</span>
                    ) : (
                      <span className="badge badge-on">مطابق</span>
                    ),
                },
              ]}
              rows={data.branches}
              rowKey={(row) => String(row.branch_id ?? row.branch_name)}
              tableClassName="table--mobile-cards"
            />
            {/* الفرق لكل حساب: يبان موضعه لا حجمه فقط — صنف مرحّل على حساب
                مخزون مخصص كان يظهر كفرق وهمي على 1200 قبل هذا التقرير. */}
            <Card title="الفرق لكل حساب مخزون">
              <DataTable
                columns={[
                  {
                    key: "account",
                    header: "الحساب",
                    text: true,
                    render: (row) =>
                      `${row.account_code} — ${row.account_name}`,
                  },
                  {
                    key: "inventory_book_value",
                    header: "قيمة المخزون",
                    numeric: true,
                    render: (row) => fmtMoney(row.inventory_book_value),
                  },
                  {
                    key: "gl_balance",
                    header: "رصيد الحساب",
                    numeric: true,
                    render: (row) => fmtMoney(row.gl_balance),
                  },
                  {
                    key: "difference",
                    header: "الفرق",
                    numeric: true,
                    render: (row) => fmtMoney(row.difference),
                  },
                  {
                    key: "status",
                    header: "الحالة",
                    render: (row) =>
                      row.needs_review ? (
                        <span className="badge badge-off">مراجعة</span>
                      ) : (
                        <span className="badge badge-on">مطابق</span>
                      ),
                  },
                ]}
                rows={data.accounts ?? []}
                rowKey={(row) => row.account_code}
                tableClassName="table--mobile-cards"
              />
            </Card>
          </>
        )}
      </Card>
    </div>
  );
}
