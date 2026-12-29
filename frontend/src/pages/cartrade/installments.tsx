// أقساط بيع العربيات (بند ٥٣): جدول أقساط على فاتورة البيع، سداد كل قسط،
// وتقارير الأعمار والمستحق والمتأخر. كل الأرقام من الخادم — الشاشة لا تحسب
// جدولًا بنفسها، فما يُعرض هو ما في الدفاتر.
import { useState } from "react";
import { apiGet, apiPatch, apiPost, companyIdOf, fmtMoney } from "../../api";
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

const INSTALLMENT_STATUS: Record<string, string> = {
  PENDING: "غير مسدد",
  PARTIAL: "مسدد جزئيًا",
  PAID: "مسدد",
};

const PLAN_STATUS: Record<string, string> = {
  ACTIVE: "فعّال",
  CLOSED: "مسدد بالكامل",
  CANCELLED: "ملغى",
};

const INTEREST_METHODS: Record<string, string> = {
  NONE: "بدون فائدة",
  FLAT: "فائدة ثابتة على أصل التمويل",
  DECLINING: "فائدة على الرصيد المتناقص",
};

const SETTLEMENT_MODES: Record<string, string> = {
  NONE: "بلا غرامة أو خصم",
  PENALTY: "غرامة تعجيل السداد (نسبة من أصل المتبقي)",
  DISCOUNT: "خصم تعجيل السداد (نسبة من فائدة المتبقي)",
};

const BUCKETS: [string, string][] = [
  ["current", "غير مستحق"],
  ["1_30", "١–٣٠ يوم"],
  ["31_60", "٣١–٦٠ يوم"],
  ["61_90", "٦١–٩٠ يوم"],
  ["over_90", "أكثر من ٩٠"],
];

function today(): string {
  return new Date().toISOString().slice(0, 10);
}

function Field({
  label,
  value,
  onChange,
  type = "text",
  placeholder,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  type?: string;
  placeholder?: string;
}) {
  return (
    <label className="field">
      <span>{label}</span>
      <input type={type} placeholder={placeholder} value={value} onChange={(e) => onChange(e.target.value)} />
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

/** الأقساط: بناء الجدول على فاتورة آجلة، سداد الأقساط، وتقارير المتابعة. */
export function CartradeInstallmentsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const canCreate = hasPerm("cartrade:create");
  const canPost = hasPerm("cartrade:post");
  const canEdit = hasPerm("cartrade:edit");
  const { busy, guard } = useBusyGuard();
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const plans = useLoad<Row[]>(() => apiGet(`/cartrade/plans/?company=${companyId ?? 0}`), [companyId]);
  const installments = useLoad<Row[]>(
    () => apiGet(`/cartrade/installments/?company=${companyId ?? 0}`),
    [companyId],
  );
  const invoices = useLoad<Row[]>(
    () => apiGet(`/retail/invoices/?company=${companyId ?? 0}&status=POSTED`),
    [companyId],
  );
  const accounts = useLoad<Row[]>(() => apiGet(`/treasury/accounts/?company=${companyId ?? 0}`), [companyId]);
  const chart = useLoad<Row[]>(() => apiGet(`/accounting/accounts/?company=${companyId ?? 0}`), [companyId]);
  const policy = useLoad<Row>(
    () => apiGet(`/cartrade/early-settlement-policy/?company=${companyId ?? 0}`),
    [companyId],
  );

  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [overdueOnly, setOverdueOnly] = useState(false);

  const [planForm, setPlanForm] = useState({
    invoice: "",
    installments_count: "12",
    first_due_date: today(),
    down_payment: "",
    finance_charge: "",
    interest_rate: "",
    interest_method: "NONE",
    frequency_months: "1",
    notes: "",
  });
  const [policyForm, setPolicyForm] = useState<Record<string, string>>({});
  const [settling, setSettling] = useState<Row | null>(null);
  const [quote, setQuote] = useState<Row | null>(null);
  const [settleForm, setSettleForm] = useState({ treasury_account: "", settlement_date: today() });
  const [paying, setPaying] = useState<Row | null>(null);
  const [payForm, setPayForm] = useState({ treasury_account: "", payment_date: today(), amount: "" });

  const [report, setReport] = useState<"aging" | "due" | "overdue">("aging");
  const [asOf, setAsOf] = useState(today());
  const [days, setDays] = useState("30");
  const [reportData, setReportData] = useState<Row | null>(null);
  const [reportLoading, setReportLoading] = useState(false);
  const [showPrint, setShowPrint] = useState(false);

  const plannedInvoiceIds = new Set((plans.data ?? []).map((p) => Number(p.invoice)));
  const creditInvoices = (invoices.data ?? []).filter(
    (invoice) => invoice.payment_method === "CREDIT" && !plannedInvoiceIds.has(Number(invoice.id)),
  );

  const rows = (installments.data ?? []).filter((row) => {
    if (status && row.status !== status) return false;
    if (overdueOnly && !(Number(row.days_late) > 0 && row.status !== "PAID")) return false;
    if (search.trim()) {
      const text = `${row.plan_number ?? ""} ${row.customer_name ?? ""} ${row.invoice_number ?? ""}`;
      if (!text.includes(search.trim())) return false;
    }
    return true;
  });

  const savePlan = () =>
    guard(async () => {
      setError(null);
      try {
        await apiPost("/cartrade/plans/", {
          invoice: Number(planForm.invoice),
          installments_count: Number(planForm.installments_count),
          first_due_date: planForm.first_due_date,
          down_payment: Number(planForm.down_payment || 0),
          finance_charge: Number(planForm.finance_charge || 0),
          interest_rate: Number(planForm.interest_rate || 0),
          interest_method: planForm.interest_method,
          frequency_months: Number(planForm.frequency_months || 1),
          notes: planForm.notes,
        });
        setNotice("تم بناء جدول الأقساط على الفاتورة.");
        setPlanForm({ ...planForm, invoice: "", down_payment: "", finance_charge: "", notes: "" });
        plans.retry();
        installments.retry();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    });

  const policyValue = (key: string) => policyForm[key] ?? String(policy.data?.[key] ?? "");

  const savePolicy = () =>
    guard(async () => {
      setError(null);
      try {
        await apiPatch("/cartrade/early-settlement-policy/", {
          mode: policyValue("mode") || "NONE",
          rate: Number(policyValue("rate") || 0),
          discount_account: policyValue("discount_account") ? Number(policyValue("discount_account")) : null,
          penalty_account: policyValue("penalty_account") ? Number(policyValue("penalty_account")) : null,
        });
        setNotice("تم حفظ سياسة تعجيل السداد.");
        setPolicyForm({});
        policy.retry();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    });

  const openSettlement = (plan: Row) =>
    guard(async () => {
      setError(null);
      setSettling(plan);
      setQuote(null);
      setSettleForm({ treasury_account: "", settlement_date: today() });
      try {
        setQuote(
          await apiGet<Row>(
            `/cartrade/plans/${plan.id}/early-settlement-preview/?company=${companyId ?? 0}`,
          ),
        );
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    });

  const confirmSettlement = () =>
    guard(async () => {
      if (!settling) return;
      setError(null);
      try {
        const doc = await apiPost<Row>(`/cartrade/plans/${settling.id}/early-settlement/`, {
          treasury_account: Number(settleForm.treasury_account),
          settlement_date: settleForm.settlement_date,
        });
        setNotice(
          `تم تعجيل السداد — إجمالي مقبوض ${fmtMoney(doc.total_paid)}` +
            (doc.receipt_number ? ` · إيصال ${doc.receipt_number}` : "") +
            (doc.adjustment_entry_number ? ` · قيد ${doc.adjustment_entry_number}` : ""),
        );
        setSettling(null);
        setQuote(null);
        plans.retry();
        installments.retry();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    });

  const payInstallment = () =>
    guard(async () => {
      if (!paying) return;
      setError(null);
      try {
        await apiPost(`/cartrade/installments/${paying.id}/pay/`, {
          treasury_account: Number(payForm.treasury_account),
          payment_date: payForm.payment_date,
          amount: payForm.amount ? Number(payForm.amount) : null,
        });
        setNotice("تم تحصيل القسط وقيد فائدته (لو وجدت).");
        setPaying(null);
        setPayForm({ treasury_account: "", payment_date: today(), amount: "" });
        installments.retry();
        plans.retry();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    });

  const loadReport = async () => {
    setReportLoading(true);
    setError(null);
    try {
      const qs = new URLSearchParams({ company: String(companyId ?? 0), as_of: asOf });
      if (report === "due") qs.set("days", days);
      const path =
        report === "aging"
          ? `/cartrade/installments/aging/?${qs.toString()}`
          : report === "due"
            ? `/cartrade/installments/due/?${qs.toString()}`
            : `/cartrade/installments/overdue/?${qs.toString()}`;
      setReportData(await apiGet<Row>(path));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setReportLoading(false);
    }
  };

  const reportRows: Row[] = (reportData?.rows as Row[]) ?? [];

  return (
    <>
      <PageHeader
        title="أقساط بيع العربيات"
        subtitle="جدول أقساط على فاتورة البيع الآجلة: استحقاق كل قسط، تحصيله، ومتابعة المتأخرات"
      />
      <ErrorBox message={error} />
      {notice ? <div className="success-box">{notice}</div> : null}

      <Card title="سياسة تعجيل السداد">
        <p className="muted small">
          تُحسب على الأقساط المتبقية: الغرامة نسبة من أصل المتبقي، والخصم نسبة من فائدة المتبقي (ولا
          يتجاوزها). تُرحَّل في قيد منفصل بحسابها الواضح، وتظهر على عقد التقسيط وكشف العميل.
        </p>
        <div className="form-grid form-grid-3">
          <label className="field">
            <span>السياسة</span>
            <select
              value={policyValue("mode") || "NONE"}
              disabled={!canEdit}
              onChange={(e) => setPolicyForm({ ...policyForm, mode: e.target.value })}
            >
              {Object.entries(SETTLEMENT_MODES).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <Field
            label="النسبة %"
            type="number"
            value={policyValue("rate")}
            onChange={(v) => setPolicyForm({ ...policyForm, rate: v })}
          />
          <label className="field">
            <span>حساب الخصم</span>
            <select
              value={policyValue("discount_account")}
              disabled={!canEdit}
              onChange={(e) => setPolicyForm({ ...policyForm, discount_account: e.target.value })}
            >
              <option value="">— الافتراضي (4235) —</option>
              {(chart.data ?? []).map((account) => (
                <option key={account.id} value={account.id}>
                  {account.code} — {account.name_ar}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>حساب الغرامة</span>
            <select
              value={policyValue("penalty_account")}
              disabled={!canEdit}
              onChange={(e) => setPolicyForm({ ...policyForm, penalty_account: e.target.value })}
            >
              <option value="">— الافتراضي (4240) —</option>
              {(chart.data ?? []).map((account) => (
                <option key={account.id} value={account.id}>
                  {account.code} — {account.name_ar}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="form-actions">
          <Button variant="primary" disabled={!canEdit || busy} onClick={() => void savePolicy()}>
            حفظ السياسة
          </Button>
        </div>
      </Card>

      {canCreate ? (
        <Card title="جدول أقساط جديد">
          <div className="form-grid form-grid-3">
            <Picker
              label="فاتورة بيع آجلة"
              value={planForm.invoice}
              onChange={(v) => setPlanForm({ ...planForm, invoice: v })}
              options={creditInvoices.map((invoice) => ({
                id: Number(invoice.id),
                label: `${invoice.number} — ${fmtMoney(invoice.total)}`,
              }))}
            />
            <Field
              label="عدد الأقساط"
              type="number"
              value={planForm.installments_count}
              onChange={(v) => setPlanForm({ ...planForm, installments_count: v })}
            />
            <DateField
              label="استحقاق أول قسط"
              value={planForm.first_due_date}
              onChange={(v) => setPlanForm({ ...planForm, first_due_date: v })}
            />
            <Field
              label="المقدم المقبوض"
              type="number"
              value={planForm.down_payment}
              onChange={(v) => setPlanForm({ ...planForm, down_payment: v })}
            />
            <Field
              label="إجمالي الفائدة"
              type="number"
              value={planForm.finance_charge}
              onChange={(v) => setPlanForm({ ...planForm, finance_charge: v })}
            />
            <label className="field">
              <span>طريقة الفائدة</span>
              <select
                value={planForm.interest_method}
                onChange={(e) => setPlanForm({ ...planForm, interest_method: e.target.value })}
              >
                {Object.entries(INTEREST_METHODS).map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <Field
              label="نسبة الفائدة السنوية %"
              type="number"
              value={planForm.interest_rate}
              onChange={(v) => setPlanForm({ ...planForm, interest_rate: v })}
            />
            <Field
              label="كل كم شهر"
              type="number"
              value={planForm.frequency_months}
              onChange={(v) => setPlanForm({ ...planForm, frequency_months: v })}
            />
            <Field
              label="ملاحظات"
              value={planForm.notes}
              onChange={(v) => setPlanForm({ ...planForm, notes: v })}
            />
          </div>
          <div className="form-actions">
            <Button variant="primary" disabled={busy || !planForm.invoice} onClick={() => void savePlan()}>
              بناء الجدول
            </Button>
          </div>
        </Card>
      ) : null}

      <Card title="الأقساط">
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث بجدول أو عميل أو فاتورة…"
          statusOptions={Object.entries(INSTALLMENT_STATUS).map(([value, label]) => ({ value, label }))}
          status={status}
          onStatusChange={setStatus}
          count={rows.length}
          onClear={() => {
            setSearch("");
            setStatus("");
            setOverdueOnly(false);
          }}
        />
        <label className="field" style={{ marginBottom: "0.5rem" }}>
          <span>
            <input type="checkbox" checked={overdueOnly} onChange={(e) => setOverdueOnly(e.target.checked)} />{" "}
            المتأخرة فقط
          </span>
        </label>
        {installments.loading ? (
          <Loading />
        ) : rows.length === 0 ? (
          <EmptyState title="لا توجد أقساط مطابقة." />
        ) : (
          <DataTable
            columns={[
              {
                // «الجدول» و«الفاتورة» (nowrap) كانوا عمودين يخرجان الجدول عن
                // الحاوية عند 1024؛ بقوا سطرًا ثانويًا تحت اسم العميل.
                key: "c2",
                header: "العميل",
                emphasis: "name",
                render: (r) => r.customer_name ?? "—",
                secondary: (r) => `قسط ${r.sequence ?? "—"} · جدول ${r.plan_number ?? "—"} · فاتورة ${r.invoice_number ?? "—"}`,
              },
              {
                key: "c5",
                header: "الاستحقاق",
                className: "nowrap",
                render: (r) => isoToDMYInput(r.due_date) || "—",
              },

              { key: "c6", header: "الإجمالي", numeric: true, render: (r) => fmtMoney(r.amount) },
              { key: "c7", header: "المدفوع", numeric: true, render: (r) => fmtMoney(r.paid_amount) },
              { key: "c8", header: "المتبقي", numeric: true, render: (r) => fmtMoney(r.remaining_amount) },

              { key: "c10", header: "الحالة", render: (r) => INSTALLMENT_STATUS[r.status] ?? r.status },
              {
                key: "actions",
                header: "إجراءات",
                render: (r) =>
                  canPost && r.status !== "PAID" ? (
                    <RowActions
                      primary={
                        <Button
                          size="sm"
                          variant="outline-secondary"
                          disabled={busy}
                          onClick={() => {
                            setPaying(r);
                            setPayForm({ ...payForm, amount: String(r.remaining_amount ?? "") });
                          }}
                        >
                          تحصيل
                        </Button>
                      }
                    />
                  ) : null,
              },
            ]}
            rows={rows}
              renderDetailRow={(r) => (
                <div className="report-detail-row">
                  <span><span className="muted">تأخير: </span>{String(r.days_late ?? 0)} يوم</span>
                </div>
              )}
            rowKey={(r) => r.id}
            tableClassName="table--mobile-cards"
          />
        )}
      </Card>

      {paying ? (
        <Card title={`تحصيل القسط ${paying.sequence} — ${paying.customer_name ?? ""}`}>
          <div className="form-grid form-grid-3">
            <Picker
              label="حساب الخزينة"
              value={payForm.treasury_account}
              onChange={(v) => setPayForm({ ...payForm, treasury_account: v })}
              options={(accounts.data ?? []).map((account) => ({
                id: Number(account.id),
                label: account.name_ar ?? account.name,
              }))}
            />
            <DateField
              label="تاريخ التحصيل"
              value={payForm.payment_date}
              onChange={(v) => setPayForm({ ...payForm, payment_date: v })}
            />
            <Field
              label="المبلغ (فارغ = كامل المتبقي)"
              type="number"
              value={payForm.amount}
              onChange={(v) => setPayForm({ ...payForm, amount: v })}
            />
          </div>
          <div className="form-actions">
            <Button variant="primary" disabled={busy || !payForm.treasury_account} onClick={() => void payInstallment()}>
              تحصيل القسط
            </Button>
            <Button variant="outline-secondary" onClick={() => setPaying(null)}>
              إلغاء
            </Button>
          </div>
        </Card>
      ) : null}

      <Card title="الجداول">
        {plans.loading ? (
          <Loading />
        ) : (plans.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد جداول أقساط بعد." />
        ) : (
          <DataTable
            columns={[
              {
                // «الجدول» و«الفاتورة» (nowrap) نزلوا سطرًا ثانويًا تحت اسم
                // العميل: كانوا يخرجون جدول الجداول عن الحاوية عند 1024.
                key: "c2",
                header: "العميل",
                emphasis: "name",
                render: (p) => p.customer_name ?? "—",
                secondary: (p) =>
                  `جدول ${p.number || `#${p.id}`} · فاتورة ${p.invoice_number ?? "—"}` +
                  (p.early_settlement_number ? ` · تعجيل سداد ${p.early_settlement_number}` : ""),
              },
              { key: "c4", header: "أصل التمويل", numeric: true, render: (p) => fmtMoney(p.principal_amount) },
              { key: "c5", header: "الفائدة", numeric: true, render: (p) => fmtMoney(p.finance_charge) },
              {
                key: "c6",
                header: "مسدد / عدد",
                numeric: true,
                render: (p) => `${p.paid_count ?? 0} / ${p.installments_count ?? 0}`,
              },
              { key: "c7", header: "المتبقي", numeric: true, render: (p) => fmtMoney(p.remaining_amount) },
              {
                key: "c8",
                header: "الاستحقاق القادم",
                className: "nowrap",
                render: (p) => isoToDMYInput(p.next_due_date) || "—",
              },
              { key: "c9", header: "الحالة", render: (p) => PLAN_STATUS[p.status] ?? p.status },
              {
                key: "actions",
                header: "إجراءات",
                render: (p) =>
                  canPost && p.status === "ACTIVE" ? (
                    <RowActions
                      primary={
                        <Button
                          size="sm"
                          variant="outline-secondary"
                          disabled={busy}
                          onClick={() => void openSettlement(p)}
                        >
                          تعجيل سداد
                        </Button>
                      }
                    />
                  ) : null,
              },
            ]}
            rows={plans.data ?? []}
            rowKey={(p) => p.id}
            tableClassName="table--mobile-cards"
          />
        )}
      </Card>

      {settling ? (
        <Card title={`تعجيل سداد جدول ${settling.number || `#${settling.id}`} — ${settling.customer_name ?? ""}`}>
          {!quote ? (
            <Loading />
          ) : (
            <>
              <div className="report-detail-row">
                <span>
                  <span className="muted">المتبقي من الأصل: </span>
                  {fmtMoney(quote.remaining_principal)}
                </span>
                <span>
                  <span className="muted">فائدة المتبقي: </span>
                  {fmtMoney(quote.remaining_interest)}
                </span>
                <span>
                  <span className="muted">السياسة: </span>
                  {String(quote.settlement_mode_label ?? "")}
                </span>
                <span>
                  <span className="muted">النسبة: </span>
                  <span dir="ltr">{Number(quote.rate ?? 0).toFixed(2)}%</span>
                </span>
              </div>
              <div className="report-detail-row">
                <span>
                  <span className="muted">خصم تعجيل السداد: </span>
                  {fmtMoney(quote.discount_amount)}
                </span>
                <span>
                  <span className="muted">غرامة تعجيل السداد: </span>
                  {fmtMoney(quote.penalty_amount)}
                </span>
                <span>
                  <span className="muted">الفائدة المحتسبة: </span>
                  {fmtMoney(quote.charged_interest)}
                </span>
                <strong>المطلوب سداده: {fmtMoney(quote.total_due)}</strong>
              </div>
              <p className="muted small">{String(quote.basis_ar ?? "")}</p>
              <div className="form-grid form-grid-3">
                <Picker
                  label="حساب الخزينة"
                  value={settleForm.treasury_account}
                  onChange={(v) => setSettleForm({ ...settleForm, treasury_account: v })}
                  options={(accounts.data ?? []).map((account) => ({
                    id: Number(account.id),
                    label: account.name_ar ?? account.name,
                  }))}
                />
                <DateField
                  label="تاريخ التسوية"
                  value={settleForm.settlement_date}
                  onChange={(v) => setSettleForm({ ...settleForm, settlement_date: v })}
                />
              </div>
              <div className="form-actions">
                <Button
                  variant="primary"
                  disabled={busy || !settleForm.treasury_account}
                  onClick={() => void confirmSettlement()}
                >
                  ترحيل تعجيل السداد
                </Button>
                <Button variant="outline-secondary" onClick={() => { setSettling(null); setQuote(null); }}>
                  إلغاء
                </Button>
              </div>
            </>
          )}
        </Card>
      ) : null}

      <Card title="تقارير الأقساط">
        <div className="form-grid form-grid-3">
          <label className="field">
            <span>التقرير</span>
            <select value={report} onChange={(e) => setReport(e.target.value as "aging" | "due" | "overdue")}>
              <option value="aging">أعمار الأقساط</option>
              <option value="due">أقساط مستحقة</option>
              <option value="overdue">متأخرات</option>
            </select>
          </label>
          <DateField label="حتى تاريخ" value={asOf} onChange={setAsOf} />
          {report === "due" ? <Field label="خلال (يوم)" type="number" value={days} onChange={setDays} /> : null}
        </div>
        <div className="form-actions">
          <Button variant="primary" disabled={reportLoading} onClick={() => void loadReport()}>
            عرض
          </Button>
          {reportRows.length > 0 ? (
            <Button variant="outline-secondary" onClick={() => setShowPrint(true)}>
              طباعة
            </Button>
          ) : null}
        </div>
        {reportLoading ? (
          <Loading />
        ) : reportRows.length === 0 ? (
          <EmptyState title="لا توجد بيانات — اضغط عرض." />
        ) : (
          <>
            {report === "aging" ? (
              <DataTable
                columns={[
                  { key: "c1", header: "العميل", render: (r) => r.customer_name ?? "—" },
                  ...BUCKETS.map(([key, label]) => ({
                    key,
                    header: label,
                    numeric: true,
                    render: (r: Row) => fmtMoney(r[key]),
                  })),
                  { key: "total", header: "الإجمالي", numeric: true, render: (r) => fmtMoney(r.total) },
                ]}
                rows={(reportData?.per_customer as Row[]) ?? []}
                rowKey={(r, i) => r.customer_id ?? i}
                tableClassName="table--mobile-cards"
              />
            ) : (
              <DataTable
                columns={[
                  { key: "c1", header: "العميل", render: (r) => r.customer_name ?? "—" },
                  { key: "c2", header: "الفاتورة", className: "nowrap", render: (r) => r.invoice_number ?? "—" },
                  { key: "c3", header: "القسط", numeric: true, render: (r) => String(r.sequence ?? "") },
                  {
                    key: "c4",
                    header: "الاستحقاق",
                    className: "nowrap",
                    render: (r) => isoToDMYInput(r.due_date) || "—",
                  },
                  { key: "c5", header: "المتبقي", numeric: true, render: (r) => fmtMoney(r.remaining) },
                  { key: "c6", header: "تأخير (يوم)", numeric: true, render: (r) => String(r.days_late ?? 0) },
                ]}
                rows={reportRows}
                rowKey={(r, i) => `${r.plan_id}-${r.sequence}-${i}`}
                tableClassName="table--mobile-cards"
              />
            )}
            <p style={{ marginTop: "0.5rem" }}>
              الإجمالي: {fmtMoney(reportData?.total)}
              {report === "aging" ? ` — حتى ${isoToDMYInput(String(reportData?.as_of ?? ""))}` : ""}
            </p>
          </>
        )}
      </Card>

      {showPrint ? (
        <ReportPrint
          docType={report === "aging" ? "cartrade_installment_aging" : "cartrade_installment_due"}
          title={report === "aging" ? "أعمار أقساط العربيات" : report === "due" ? "أقساط العربيات المستحقة" : "متأخرات أقساط العربيات"}
          period={isoToDMYInput(asOf) || undefined}
          note="الأرصدة المتبقية على الأقساط غير المسددة، مصنّفة بعدد أيام التأخير عن تاريخ الاستحقاق."
          sections={[
            {
              columns:
                report === "aging"
                  ? ["العميل", ...BUCKETS.map(([, label]) => label), "الإجمالي"]
                  : ["العميل", "الفاتورة", "القسط", "الاستحقاق", "المتبقي", "تأخير (يوم)"],
              rows:
                report === "aging"
                  ? ((reportData?.per_customer as Row[]) ?? []).map((r) => [
                      String(r.customer_name ?? "—"),
                      ...BUCKETS.map(([key]) => fmtMoney(r[key])),
                      fmtMoney(r.total),
                    ])
                  : reportRows.map((r) => [
                      String(r.customer_name ?? "—"),
                      String(r.invoice_number ?? "—"),
                      String(r.sequence ?? ""),
                      isoToDMYInput(r.due_date) || "—",
                      fmtMoney(r.remaining),
                      String(r.days_late ?? 0),
                    ]),
              totalRow:
                report === "aging"
                  ? [
                      "الإجمالي",
                      ...BUCKETS.map(([key]) => fmtMoney(reportData?.buckets?.[key])),
                      fmtMoney(reportData?.total),
                    ]
                  : ["الإجمالي", "", "", "", fmtMoney(reportData?.total), ""],
              numericFrom: 1,
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      ) : null}
    </>
  );
}
