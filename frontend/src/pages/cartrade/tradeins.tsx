// مبادلات العربيات (بند ٥٤): استلام عربية العميل القديمة جزءًا من تمن
// الجديدة — تقييم، شراء القديمة، مقاصة قيمتها من فاتورة البيع، وسداد
// تمويلها (الرهن) للمرتهن. الشاشة تعرض ما رحّله الخادم ولا تحسب قيدًا.
import { useState } from "react";
import { apiGet, apiPost, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { ListFilters } from "../../components/ListFilters";
import { ReportPrint } from "../../components/ReportPrint";
import { RowActions } from "../../components/RowActions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { DateInput } from "../../components/DateInput";
import { isoToDMYInput } from "../../dates";
import { useBusyGuard } from "../../hooks/useBusyGuard";

type Row = Record<string, any>;

const TRADE_IN_STATUS: Record<string, string> = {
  POSTED: "مرحّل",
  REVERSED: "معكوس",
};

function today(): string {
  return new Date().toISOString().slice(0, 10);
}

function Field({
  label,
  value,
  onChange,
  type = "text",
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  type?: string;
}) {
  return (
    <label className="field">
      <span>{label}</span>
      <input type={type} value={value} onChange={(e) => onChange(e.target.value)} />
    </label>
  );
}

function DateField({ label, value, onChange }: { label: string; value: string; onChange: (v: string) => void }) {
  return (
    <label className="field">
      <span>{label}</span>
      <DateInput value={value} onChange={onChange} />
    </label>
  );
}

function Picker({
  label,
  value,
  onChange,
  options,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: { id: number; label: string }[];
}) {
  return (
    <label className="field">
      <span>{label}</span>
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">— اختر —</option>
        {options.map((option) => (
          <option key={option.id} value={option.id}>
            {option.label}
          </option>
        ))}
      </select>
    </label>
  );
}

/** المبادلات: تسجيل مبادلة على فاتورة بيع، وسداد التمويل، وتقرير الفروق. */
export function CartradeTradeInsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const canCreate = hasPerm("cartrade:create");
  const canReverse = hasPerm("cartrade:reverse");
  const { busy, guard } = useBusyGuard();
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const tradeIns = useLoad<Row[]>(() => apiGet(`/cartrade/trade-ins/?company=${companyId ?? 0}`), [companyId]);
  const invoices = useLoad<Row[]>(
    () => apiGet(`/retail/invoices/?company=${companyId ?? 0}&status=POSTED`),
    [companyId],
  );
  const vehicles = useLoad<Row[]>(
    () => apiGet(`/cartrade/vehicles/?company=${companyId ?? 0}&status=AVAILABLE`),
    [companyId],
  );
  const accounts = useLoad<Row[]>(() => apiGet(`/treasury/accounts/?company=${companyId ?? 0}`), [companyId]);
  const report = useLoad<Row>(() => apiGet(`/cartrade/trade-ins/report/?company=${companyId ?? 0}`), [companyId]);

  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [form, setForm] = useState({
    sale_invoice: "",
    old_vehicle: "",
    appraised_value: "",
    trade_in_value: "",
    appraisal_date: today(),
    appraiser: "",
    appraisal_notes: "",
    lien_amount: "",
    lien_holder: "",
    treasury_account: "",
    notes: "",
    allow_above_appraisal: false,
  });

  const creditInvoices = (invoices.data ?? []).filter((invoice) => invoice.payment_method === "CREDIT");
  const freeVehicles = (vehicles.data ?? []).filter((vehicle) => !vehicle.purchase_invoice_line);

  const rows = (tradeIns.data ?? []).filter((row) => {
    if (status && row.status !== status) return false;
    if (search.trim()) {
      const text = `${row.customer_name ?? ""} ${row.old_vehicle_chassis ?? ""} ${row.sale_invoice_number ?? ""}`;
      if (!text.includes(search.trim())) return false;
    }
    return true;
  });

  const save = () =>
    guard(async () => {
      setError(null);
      try {
        await apiPost("/cartrade/trade-ins/", {
          sale_invoice: Number(form.sale_invoice),
          old_vehicle: Number(form.old_vehicle),
          appraised_value: Number(form.appraised_value),
          trade_in_value: Number(form.trade_in_value),
          appraisal_date: form.appraisal_date,
          appraiser: form.appraiser,
          appraisal_notes: form.appraisal_notes,
          lien_amount: Number(form.lien_amount || 0),
          lien_holder: form.lien_holder,
          treasury_account: form.treasury_account ? Number(form.treasury_account) : null,
          notes: form.notes,
          allow_above_appraisal: form.allow_above_appraisal,
        });
        setNotice("تم تسجيل المبادلة: القديمة دخلت المخزون وقيمتها خُصمت من فاتورة البيع.");
        setForm({
          ...form,
          sale_invoice: "",
          old_vehicle: "",
          appraised_value: "",
          trade_in_value: "",
          appraiser: "",
          appraisal_notes: "",
          lien_amount: "",
          lien_holder: "",
          notes: "",
          allow_above_appraisal: false,
        });
        tradeIns.retry();
        report.retry();
        vehicles.retry();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    });

  const reverse = (row: Row) =>
    guard(async () => {
      setError(null);
      try {
        await apiPost(`/cartrade/trade-ins/${row.id}/reverse/`, { reason: "عكس من شاشة المبادلات" });
        setNotice("تم عكس المبادلة وشراء العربية القديمة.");
        tradeIns.retry();
        report.retry();
        vehicles.retry();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    });

  const [showPrint, setShowPrint] = useState(false);
  const reportRows: Row[] = (report.data?.rows as Row[]) ?? [];

  return (
    <>
      <PageHeader
        title="مبادلات العربيات"
        subtitle="استلام عربية العميل القديمة جزءًا من تمن الجديدة: تقييم، شراء، مقاصة، وسداد تمويل"
      />
      <ErrorBox message={error} />
      {notice ? <div className="success-box">{notice}</div> : null}

      {canCreate ? (
        <Card title="مبادلة جديدة">
          <div className="form-grid form-grid-3">
            <Picker
              label="فاتورة بيع الجديدة"
              value={form.sale_invoice}
              onChange={(v) => setForm({ ...form, sale_invoice: v })}
              options={creditInvoices.map((invoice) => ({
                id: Number(invoice.id),
                label: `${invoice.number} — ${fmtMoney(invoice.total)}`,
              }))}
            />
            <Picker
              label="العربية القديمة (غير مستلمة)"
              value={form.old_vehicle}
              onChange={(v) => setForm({ ...form, old_vehicle: v })}
              options={freeVehicles.map((vehicle) => ({
                id: Number(vehicle.id),
                label: `${vehicle.chassis_number} — ${vehicle.make ?? ""}`,
              }))}
            />
            <DateField
              label="تاريخ التقييم"
              value={form.appraisal_date}
              onChange={(v) => setForm({ ...form, appraisal_date: v })}
            />
            <Field
              label="قيمة التقييم"
              type="number"
              value={form.appraised_value}
              onChange={(v) => setForm({ ...form, appraised_value: v })}
            />
            <Field
              label="قيمة المبادلة"
              type="number"
              value={form.trade_in_value}
              onChange={(v) => setForm({ ...form, trade_in_value: v })}
            />
            <Field label="المقيّم" value={form.appraiser} onChange={(v) => setForm({ ...form, appraiser: v })} />
            <Field
              label="تمويل/رهن على القديمة"
              type="number"
              value={form.lien_amount}
              onChange={(v) => setForm({ ...form, lien_amount: v })}
            />
            <Field
              label="جهة التمويل/المرتهن"
              value={form.lien_holder}
              onChange={(v) => setForm({ ...form, lien_holder: v })}
            />
            <Picker
              label="حساب الخزينة (لسداد التمويل)"
              value={form.treasury_account}
              onChange={(v) => setForm({ ...form, treasury_account: v })}
              options={(accounts.data ?? []).map((account) => ({
                id: Number(account.id),
                label: account.name_ar ?? account.name,
              }))}
            />
            <Field
              label="ملاحظات التقييم"
              value={form.appraisal_notes}
              onChange={(v) => setForm({ ...form, appraisal_notes: v })}
            />
            <Field label="ملاحظات" value={form.notes} onChange={(v) => setForm({ ...form, notes: v })} />
          </div>
          <label className="field" style={{ marginTop: "0.5rem" }}>
            <span>
              <input
                type="checkbox"
                checked={form.allow_above_appraisal}
                onChange={(e) => setForm({ ...form, allow_above_appraisal: e.target.checked })}
              />{" "}
              اعتماد قيمة مبادلة أعلى من التقييم (قرار مدير)
            </span>
          </label>
          <div className="form-actions">
            <Button
              variant="primary"
              disabled={busy || !form.sale_invoice || !form.old_vehicle}
              onClick={() => void save()}
            >
              تسجيل المبادلة
            </Button>
          </div>
        </Card>
      ) : null}

      <Card title="المبادلات">
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث بعميل أو شاسيه أو فاتورة…"
          statusOptions={Object.entries(TRADE_IN_STATUS).map(([value, label]) => ({ value, label }))}
          status={status}
          onStatusChange={setStatus}
          count={rows.length}
          onClear={() => {
            setSearch("");
            setStatus("");
          }}
        />
        {tradeIns.loading ? (
          <Loading />
        ) : rows.length === 0 ? (
          <EmptyState title="لا توجد مبادلات مطابقة." />
        ) : (
          <DataTable
            columns={[
              {
                // «القديمة» و«فاتورة الجديدة» (أرقام شاسيه وفواتير nowrap) كانوا
                // عمودين يخرجان الجدول عن الحاوية عند 1024؛ بقوا سطرًا ثانويًا.
                key: "c1",
                header: "العميل",
                emphasis: "name",
                render: (r) => r.customer_name ?? "—",
                secondary: (r) =>
                  `قديمة: ${r.old_vehicle_chassis ?? "—"} · فاتورة: ${r.sale_invoice_number ?? "—"}`,
              },
              { key: "c4", header: "التقييم", numeric: true, render: (r) => fmtMoney(r.appraised_value) },
              { key: "c5", header: "قيمة المبادلة", numeric: true, render: (r) => fmtMoney(r.trade_in_value) },
              { key: "c6", header: "الفرق", numeric: true, render: (r) => fmtMoney(r.appraisal_variance) },

              {
                key: "c9",
                header: "التاريخ",
                className: "nowrap",
                render: (r) => isoToDMYInput(r.appraisal_date) || "—",
              },
              { key: "c10", header: "الحالة", render: (r) => TRADE_IN_STATUS[r.status] ?? r.status },
              {
                key: "actions",
                header: "إجراءات",
                render: (r) =>
                  canReverse && r.status === "POSTED" ? (
                    <RowActions
                      primary={
                        <Button size="sm" variant="outline-secondary" disabled={busy} onClick={() => void reverse(r)}>
                          عكس
                        </Button>
                      }
                    />
                  ) : null,
              },
            ]}
            rows={rows}
              renderDetailRow={(r) => (
                <div className="report-detail-row">
                  <span><span className="muted">التمويل: </span>{fmtMoney(r.lien_amount)}</span>
                  <span><span className="muted">المخصوم من الفاتورة: </span>{fmtMoney(r.net_applied)}</span>
                </div>
              )}
            rowKey={(r) => r.id}
            tableClassName="table--mobile-cards"
          />
        )}
      </Card>

      <Card title="ملخص المبادلات">
        {report.loading ? (
          <Loading />
        ) : reportRows.length === 0 ? (
          <EmptyState title="لا توجد مبادلات مرحّلة." />
        ) : (
          <>
            <p>
              عدد المبادلات: {reportRows.length} — إجمالي التقييم: {fmtMoney(report.data?.total_appraised)} —
              إجمالي قيمة المبادلة: {fmtMoney(report.data?.total_trade_in)} — المخصوم من الفواتير:{" "}
              {fmtMoney(report.data?.total_net_applied)}
              {Number(report.data?.total_negative_equity ?? 0) > 0
                ? ` — تمويل سالب محمَّل على العملاء: ${fmtMoney(report.data?.total_negative_equity)}`
                : ""}
            </p>
            <div className="form-actions">
              <Button variant="outline-secondary" onClick={() => setShowPrint(true)}>
                طباعة
              </Button>
            </div>
          </>
        )}
      </Card>

      {showPrint ? (
        <ReportPrint
          docType="cartrade_trade_ins"
          title="مبادلات العربيات"
          note="قيمة المبادلة مقابل التقييم، والتمويل المسدد للمرتهن، والصافي المخصوم من فاتورة البيع."
          sections={[
            {
              columns: ["العميل", "القديمة", "التقييم", "قيمة المبادلة", "الفرق", "التمويل", "المخصوم"],
              rows: reportRows.map((r) => [
                String(r.customer_name ?? "—"),
                String(r.old_vehicle ?? "—"),
                fmtMoney(r.appraised_value),
                fmtMoney(r.trade_in_value),
                fmtMoney(r.variance),
                fmtMoney(r.lien_amount),
                fmtMoney(r.net_applied),
              ]),
              totalRow: [
                "الإجمالي",
                "",
                fmtMoney(report.data?.total_appraised),
                fmtMoney(report.data?.total_trade_in),
                "",
                "",
                fmtMoney(report.data?.total_net_applied),
              ],
              numericFrom: 2,
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      ) : null}
    </>
  );
}
