// خصم المنبع: النسب المعرَّفة للشركة (المصرية القياسية تُبذَر عند أول
// استخدام: توريدات 1%، خدمات 3%، مهن حرة واستشارات 5%)، وتقرير
// المبالغ المخصومة لكل مورّد ولكل عميل في فترة (من الفواتير المرحّلة
// فقط). خصم المنبع نسبة على الصافي قبل الضريبة، ويخفّض المستحق.
import { useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad } from "../../components/ui";
import { monthEnd, monthStart, today } from "../commercial";
import { fmtDateDMY } from "../../dates";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { TablePrintPreview } from "../../components/TablePrint";

interface WhtSettlementLine {
  id: number;
  supplier_name: string;
  invoices_count: number;
  base_amount: string;
  wht_amount: string;
  documents: { number: string; date: string; base: string; wht: string }[];
}

interface WhtSettlementPayment {
  id: number;
  amount: string;
  payment_date: string;
  treasury_name: string;
  entry_number: string | null;
  is_cancelled: boolean;
  cancel_reason: string;
}

interface WhtSettlement {
  id: number;
  period_key: string;
  period_start: string;
  period_end: string;
  status: "DRAFT" | "PARTIAL" | "PAID";
  total_withheld: string;
  paid_amount: string;
  remaining_amount: string;
  ledger_balance: string;
  notes: string;
  lines: WhtSettlementLine[];
  payments: WhtSettlementPayment[];
}

const WHT_STATUS: Record<WhtSettlement["status"], { label: string; tone: "grey" | "amber" | "green" }> = {
  DRAFT: { label: "مسودة (لم يُسدد)", tone: "grey" },
  PARTIAL: { label: "مسدد جزئيًا", tone: "amber" },
  PAID: { label: "مسدد بالكامل", tone: "green" },
};

interface TreasuryAccount {
  id: number;
  name: string;
  current_balance: string;
}

interface WhtRate {
  id: number;
  name: string;
  rate: string;
  is_active: boolean;
}

interface WhtRow {
  supplier_id?: number;
  supplier_name?: string;
  /** صف صاحب عربية: خصم منبع تسوية التصفية — بلا مورّد فاتورة. */
  owner_id?: number;
  owner_name?: string;
  customer_id?: number;
  customer_name?: string;
  invoices: number;
  base: string;
  wht_amount: string;
}

interface WhtReport {
  date_from: string;
  date_to: string;
  note_ar: string;
  suppliers: WhtRow[];
  customers: WhtRow[];
  totals: {
    supplier_base: string;
    supplier_wht: string;
    customer_base: string;
    customer_wht: string;
  };
}

export function WithholdingPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  // نسب الخصم إعداد للشركة كلها: الكتابة تحتاج نطاق كل الفروع أيضًا.
  const canEditCompany = hasPerm("core:branch_all");
  const canManage = hasPerm("tax:manage") && canEditCompany;
  const canManageBlocked = hasPerm("tax:manage") && !canEditCompany;
  const companyId = companyIdOf(user);

  const [name, setName] = useState("");
  const [rate, setRate] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });

  // مستند تسوية خصم المنبع: فترة + سداد (جزئي/كامل) على حساب 2130.
  const [settleFrom, setSettleFrom] = useState(monthStart());
  const [settleTo, setSettleTo] = useState(monthEnd());
  const [settleNotes, setSettleNotes] = useState("");
  const [settleBusy, setSettleBusy] = useState(false);
  const [settleError, setSettleError] = useState<string | null>(null);
  const [settleNote, setSettleNote] = useState<string | null>(null);
  const [selectedSettlement, setSelectedSettlement] = useState<WhtSettlement | null>(null);
  const [payAmount, setPayAmount] = useState("");
  const [payDate, setPayDate] = useState(today());
  const [payTreasuryId, setPayTreasuryId] = useState("");
  const [settleRefreshKey, setSettleRefreshKey] = useState(0);

  const rates = useLoad<WhtRate[]>(
    async () => apiGet<WhtRate[]>(`/tax/wht-rates/?company=${companyId}`),
    [companyId, refreshKey],
  );
  const settlements = useLoad<WhtSettlement[]>(
    async () => apiGet<WhtSettlement[]>(`/tax/wht-settlements/?company=${companyId}`),
    [companyId, settleRefreshKey],
  );
  const treasuryAccounts = useLoad<TreasuryAccount[]>(
    async () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
    [companyId],
  );

  const report = useLoad<WhtReport>(
    async () =>
      apiGet<WhtReport>(
        `/tax/wht-report/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`,
      ),
    [companyId, applied.from, applied.to],
  );

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId || !name.trim() || !rate) return;
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<WhtRate>("/tax/wht-rates/", {
        company: companyId,
        name: name.trim(),
        rate,
      });
      setName("");
      setRate("");
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ النسبة");
    } finally {
      setSaving(false);
    }
  };

  const remove = async (id: number) => {
    if (!window.confirm("حذف نسبة خصم المنبع؟ لا يمكن التراجع عن الحذف.")) return;
    setFormError(null);
    try {
      await apiDelete(`/tax/wht-rates/${id}/`);
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف النسبة");
    }
  };

  const openSettlement = (row: WhtSettlement) => {
    setSelectedSettlement(row);
    setPayAmount(Number(row.remaining_amount) > 0 ? row.remaining_amount : "");
    setPayDate(today());
    setSettleError(null);
    setSettleNote(null);
  };

  const createSettlement = async () => {
    setSettleError(null);
    setSettleNote(null);
    setSettleBusy(true);
    try {
      const obj = await apiPost<WhtSettlement>("/tax/wht-settlements/", {
        period_start: settleFrom,
        period_end: settleTo,
        notes: settleNotes,
      });
      setSettleNote(`أُنشئ مستند تسوية ${obj.period_key} — إجمالي المخصوم ${fmtMoney(obj.total_withheld)}.`);
      setSettleRefreshKey((k) => k + 1);
      setSelectedSettlement(obj);
      setPayAmount(obj.remaining_amount);
    } catch (err) {
      setSettleError(err instanceof Error ? err.message : "تعذّر إنشاء المستند");
    } finally {
      setSettleBusy(false);
    }
  };

  const cancelPayment = async (payment: WhtSettlementPayment) => {
    if (!selectedSettlement || !canManage || settleBusy) return;
    const reason = (
      window.prompt(
        `سبب إلغاء دفعة ${fmtMoney(payment.amount)} بتاريخ ${fmtDateDMY(payment.payment_date)}؟ سيُرحّل قيد عكسي ويرجع المبلغ إلى المتبقي.`,
        "",
      ) ?? ""
    ).trim();
    if (!reason) return;
    setSettleError(null);
    setSettleBusy(true);
    try {
      const obj = await apiPost<WhtSettlement>(`/tax/wht-settlements/${selectedSettlement.id}/cancel-payment/`, {
        payment_id: payment.id,
        reason,
      });
      setSelectedSettlement(obj);
      setPayAmount(Number(obj.remaining_amount) > 0 ? obj.remaining_amount : "");
      setSettleNote(`أُلغيت الدفعة — المتبقي ${fmtMoney(obj.remaining_amount)}.`);
      setSettleRefreshKey((k) => k + 1);
    } catch (err) {
      setSettleError(err instanceof Error ? err.message : "تعذّر إلغاء الدفعة");
    } finally {
      setSettleBusy(false);
    }
  };

  const paySettlement = async () => {    if (!selectedSettlement || !payTreasuryId || !payDate || !payAmount) return;
    const remaining = Number(selectedSettlement.remaining_amount);
    if (Number(payAmount) > remaining) {
      setSettleError(`المبلغ أكبر من المتبقي (${fmtMoney(selectedSettlement.remaining_amount)}).`);
      return;
    }
    const account = (treasuryAccounts.data ?? []).find((a) => String(a.id) === payTreasuryId);
    if (
      !window.confirm(
        `سداد ${fmtMoney(payAmount)} من تسوية ${selectedSettlement.period_key} بتاريخ ${fmtDateDMY(payDate)} من ${account?.name ?? "الخزينة"}؟ سيُرحّل قيد مدين 2130 / دائن الخزينة.`,
      )
    )
      return;
    setSettleError(null);
    setSettleBusy(true);
    try {
      const obj = await apiPost<WhtSettlement>(`/tax/wht-settlements/${selectedSettlement.id}/pay/`, {
        amount: payAmount,
        treasury_account: Number(payTreasuryId),
        payment_date: payDate,
        confirm_negative_treasury: true,
      });
      setSelectedSettlement(obj);
      setPayAmount(obj.remaining_amount);
      setSettleNote(
        Number(obj.remaining_amount) > 0
          ? `سُدد جزء — المتبقي ${fmtMoney(obj.remaining_amount)}.`
          : `تم سداد التسوية بالكامل — رصيد 2130 عليها صفر.`,
      );
      setSettleRefreshKey((k) => k + 1);
    } catch (err) {
      setSettleError(err instanceof Error ? err.message : "تعذّر تسجيل السداد");
    } finally {
      setSettleBusy(false);
    }
  };

  // حاوية الجداول المعروضة: ورقة الطباعة تنسخها كما هي ببنودها.
  const printRef = useRef<HTMLDivElement>(null);
  const [showPrint, setShowPrint] = useState(false);
  return (
    <>
    <div ref={printRef}>
      <PageHeader
        title="خصم المنبع"
        subtitle="نسبة على الصافي قبل الضريبة — تُخصم من المستحق للمورّد (2130)، ويخصمها العميل منا في البيع الآجل (1140)"
      />
      <Card title="نسب خصم المنبع">
        {rates.loading ? (
          <Loading />
        ) : rates.error ? (
          <ErrorBox message={rates.error} />
        ) : (
          <>
            {canManageBlocked && (
              <p className="muted">
                تعديل نسب الخصم يخص الشركة كلها — يحتاج صلاحية كل الفروع (branch:all) أو حساب مدير الشركة. العرض متاح لك.
              </p>
            )}
            <form onSubmit={submit}>
              <div className="form-grid">
                <label className="field">
                  <span>الاسم</span>
                  <input
                    type="text"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="مثال: توريدات"
                    disabled={!canManage}
                  />
                </label>
                <label className="field">
                  <span>النسبة %</span>
                  <input
                    type="number"
                    step="0.01"
                    min="0"
                    max="100"
                    value={rate}
                    onChange={(e) => setRate(e.target.value)}
                    placeholder="مثال: 1"
                    disabled={!canManage}
                  />
                </label>
                <div className="form-actions">
                  <Button variant="primary" type="submit" disabled={!canManage || saving}>
                    {saving ? "جارٍ الحفظ…" : "إضافة نسبة"}
                  </Button>
                </div>
              </div>
              {formError && <ErrorBox message={formError} />}
            </form>
            {!rates.data || rates.data.length === 0 ? (
              <EmptyState title="لا توجد نسب بعد — النسب المصرية القياسية (1% / 3% / 5%) تُبذَر تلقائيًا عند أول فتح للصفحة." />
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>الاسم</th>
                      <th>النسبة</th>
                      <th>نشطة</th>
                      {canManage && <th>إجراءات</th>}
                    </tr>
                  </thead>
                  <tbody>
                    {rates.data.map((r) => (
                      <tr key={r.id}>
                        <td>{r.name}</td>
                        <td className="num">{r.rate}%</td>
                        <td>
                          <StatusBadge tone={r.is_active ? "green" : "grey"}>
                            {r.is_active ? "نشطة" : "موقوفة"}
                          </StatusBadge>
                        </td>
                        {canManage && (
                          <td>
                            <Button plain className="btn btn-ghost" type="button" onClick={() => remove(r.id)}>
                              حذف
                            </Button>
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </Card>
      <Card title="تسويات خصم المنبع">
        <p className="muted small">
          المستند يجمّد صورة المخصوم في الفترة (مَن خُصم منه، وأي فواتير، وبأي تواريخ) ثم يسجّل السداد على
          حساب 2130 «ضريبة خصم منبع مستحقة» — مدين 2130 / دائن الخزينة.
        </p>
        {canManageBlocked && (
          <p className="muted">إنشاء المستند وسداده يخصّان الشركة كلها — يحتاجان صلاحية كل الفروع.</p>
        )}
        <div className="form-grid">
          <label className="field">
            <span>من</span>
            <DateInput value={settleFrom} onChange={setSettleFrom} disabled={!canManage} />
          </label>
          <label className="field">
            <span>إلى</span>
            <DateInput value={settleTo} onChange={setSettleTo} disabled={!canManage} />
          </label>
          <label className="field">
            <span>ملاحظات</span>
            <input value={settleNotes} onChange={(e) => setSettleNotes(e.target.value)} disabled={!canManage} />
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={createSettlement} disabled={!canManage || settleBusy}>
              إنشاء مستند للفترة
            </Button>
          </div>
        </div>
        {settleError && <ErrorBox message={settleError} />}
        {settleNote && <div className="success-box">{settleNote}</div>}
        {settlements.loading ? (
          <Loading />
        ) : settlements.error ? (
          <ErrorBox message={settlements.error} />
        ) : !settlements.data || settlements.data.length === 0 ? (
          <EmptyState title="لا توجد مستندات تسوية بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الفترة</th>
                  <th>إجمالي المخصوم</th>
                  <th>المسدد</th>
                  <th>المتبقي</th>
                  <th>رصيد 2130 عند الإنشاء</th>
                  <th>الحالة</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {settlements.data.map((row) => (
                  <tr key={row.id}>
                    <td>{row.period_key}</td>
                    <td className="num">{fmtMoney(row.total_withheld)}</td>
                    <td className="num">{fmtMoney(row.paid_amount)}</td>
                    <td className="num">{fmtMoney(row.remaining_amount)}</td>
                    <td className="num">{fmtMoney(row.ledger_balance)}</td>
                    <td>
                      <StatusBadge tone={WHT_STATUS[row.status].tone} dot>
                        {WHT_STATUS[row.status].label}
                      </StatusBadge>
                    </td>
                    <td>
                      <button className="btn btn-ghost" type="button" onClick={() => openSettlement(row)}>
                        فتح
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {selectedSettlement && (
          <>
            <h4>مستند {selectedSettlement.period_key} — التفصيل</h4>
            <div className="table-wrap">
              <table className="table dense">
                <thead>
                  <tr>
                    <th>المورّد</th>
                    <th>عدد الفواتير</th>
                    <th>الصافي قبل الضريبة</th>
                    <th>المخصوم</th>
                    <th>الفواتير</th>
                  </tr>
                </thead>
                <tbody>
                  {selectedSettlement.lines.map((line) => (
                    <tr key={line.id}>
                      <td>{line.supplier_name}</td>
                      <td className="num">{line.invoices_count}</td>
                      <td className="num">{fmtMoney(line.base_amount)}</td>
                      <td className="num">{fmtMoney(line.wht_amount)}</td>
                      <td className="small">
                        {line.documents.map((doc) => `${doc.number} (${fmtDateDMY(doc.date)})`).join(" · ") || "—"}
                      </td>
                    </tr>
                  ))}
                  <tr>
                    <td>
                      <strong>الإجمالي</strong>
                    </td>
                    <td colSpan={2}>—</td>
                    <td>
                      <strong>{fmtMoney(selectedSettlement.total_withheld)}</strong>
                    </td>
                    <td>—</td>
                  </tr>
                </tbody>
              </table>
            </div>
            {selectedSettlement.payments.length > 0 && (
              <div className="table-wrap">
                <table className="table dense">
                  <thead>
                    <tr>
                      <th>تاريخ السداد</th>
                      <th>المبلغ</th>
                      <th>الخزينة</th>
                      <th>القيد</th>
                      {canManage && <th>إجراء</th>}
                    </tr>
                  </thead>
                  <tbody>
                    {selectedSettlement.payments.map((p) => (
                      <tr key={p.id}>
                        <td>{fmtDateDMY(p.payment_date)}</td>
                        <td className="num">{fmtMoney(p.amount)}</td>
                        <td>{p.treasury_name}</td>
                        <td>
                          {p.entry_number ? (
                            <Link
                              className="btn btn-outline-secondary btn-sm"
                              to={`/accounting/journals?search=${encodeURIComponent(p.entry_number)}`}
                              title="فتح القيد في شاشة القيود"
                            >
                              {p.entry_number}
                            </Link>
                          ) : (
                            "—"
                          )}
                        </td>
                        {canManage && (
                          <td className="row-actions">
                            {p.is_cancelled ? (
                              <span className="muted">ملغاة — {p.cancel_reason}</span>
                            ) : (
                              <button
                                type="button"
                                className="btn btn-sm btn-outline-danger"
                                disabled={settleBusy}
                                onClick={() => cancelPayment(p)}
                              >
                                إلغاء الدفعة
                              </button>
                            )}
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {Number(selectedSettlement.remaining_amount) > 0 && (
              <div className="form-grid">
                <label className="field">
                  <span>مبلغ السداد (المتبقي {fmtMoney(selectedSettlement.remaining_amount)})</span>
                  <input
                    type="number"
                    step="0.01"
                    min="0.01"
                    max={selectedSettlement.remaining_amount}
                    value={payAmount}
                    onChange={(e) => setPayAmount(e.target.value)}
                    disabled={!canManage || settleBusy}
                  />
                </label>
                <label className="field">
                  <span>حساب الخزينة</span>
                  <select
                    value={payTreasuryId}
                    onChange={(e) => setPayTreasuryId(e.target.value)}
                    disabled={!canManage || settleBusy}
                  >
                    <option value="">اختر حساب خزينة…</option>
                    {(treasuryAccounts.data ?? []).map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.name} — {fmtMoney(t.current_balance)}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span>تاريخ السداد الفعلي</span>
                  <DateInput value={payDate} onChange={setPayDate} required disabled={!canManage || settleBusy} />
                </label>
                <div className="form-actions">
                  <Button
                    variant="primary"
                    type="button"
                    onClick={paySettlement}
                    disabled={!canManage || settleBusy || !payTreasuryId || !payAmount || !payDate}
                  >
                    سداد (جزئي أو كامل)
                  </Button>
                </div>
              </div>
            )}
          </>
        )}
      </Card>
      <Card title="تقرير خصم المنبع">
        <ReportToolbar
          path="/tax/wht-report/"
          query={`company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`}
          disabled={!report.data}
        onPrint={() => setShowPrint(true)}
          />
        <div className="form-grid">
          <label className="field">
            <span>من</span>
            <DateInput value={dateFrom} onChange={setDateFrom} />
          </label>
          <label className="field">
            <span>إلى</span>
            <DateInput value={dateTo} onChange={setDateTo} />
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => setApplied({ from: dateFrom, to: dateTo })}
            >
              عرض
            </Button>
          </div>
        </div>
        {report.loading ? (
          <Loading />
        ) : report.error ? (
          <ErrorBox message={report.error} />
        ) : !report.data ? (
          <EmptyState title="لا توجد بيانات." />
        ) : (
          <>
            <h4>مورّدون (خصمناه من المستحق لهم)</h4>
            {report.data.suppliers.length === 0 ? (
              <EmptyState title="لا توجد فواتير شراء بخصم منبع في هذه الفترة." />
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>المورّد</th>
                      <th>عدد الفواتير</th>
                      <th>الصافي قبل الضريبة</th>
                      <th>المخصوم</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.data.suppliers.map((r) => (
                      <tr key={r.supplier_id ?? `owner-${r.owner_id}`}>
                        <td>{r.supplier_name}</td>
                        <td className="num">{r.invoices}</td>
                        <td className="num">{fmtMoney(r.base)}</td>
                        <td className="num">{fmtMoney(r.wht_amount)}</td>
                      </tr>
                    ))}
                    <tr>
                      <td>
                        <strong>الإجمالي</strong>
                      </td>
                      <td colSpan={2}>—</td>
                      <td className="num">
                        <strong>{fmtMoney(report.data.totals.supplier_wht)}</strong>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            )}
            <h4>عملاء (خصموه منا في فواتير آجلة)</h4>
            {report.data.customers.length === 0 ? (
              <EmptyState title="لا توجد فواتير بيع بخصم منبع في هذه الفترة." />
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>العميل</th>
                      <th>عدد الفواتير</th>
                      <th>الصافي قبل الضريبة</th>
                      <th>المخصوم</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.data.customers.map((r) => (
                      <tr key={r.customer_id}>
                        <td>{r.customer_name}</td>
                        <td className="num">{r.invoices}</td>
                        <td className="num">{fmtMoney(r.base)}</td>
                        <td className="num">{fmtMoney(r.wht_amount)}</td>
                      </tr>
                    ))}
                    <tr>
                      <td>
                        <strong>الإجمالي</strong>
                      </td>
                      <td colSpan={2}>—</td>
                      <td className="num">
                        <strong>{fmtMoney(report.data.totals.customer_wht)}</strong>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            )}
            <p className="muted">{report.data.note_ar}</p>
          </>
        )}
      </Card>
    </div>
      {showPrint && (
        <TablePrintPreview
          source={printRef}
          docType="withholding_tax"
          title="تقرير خصم المنبع"
          onClose={() => setShowPrint(false)}
        />
      )}
    </>
  );
}
