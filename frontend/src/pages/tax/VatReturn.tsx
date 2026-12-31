// إقرار القيمة المضافة: يُملأ تلقائيًا من الفواتير المرحّلة فقط
// (ضريبة المخرجات من المبيعات، وضريبة المدخلات من المشتريات، والصافي
// المستحق أو الرصيد الدائن) — بلا معدل موحد، فالنسب من بنود كل فاتورة.
// المسودة قابلة للمراجعة والتعديل (تسوية يدوية مع سبب، تُسجَّل في
// سجل التدقيق عند التقديم)؛ التقديم ينشئ سجل تقديم في التقويم الضريبي
// (فيوقف تنبيه الفترة)، والتسوية قيد منفصل (دفع المستحق أو استرداد الرصيد).
import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  apiPatch,
  apiPost,
  apiPostNoBody,
  companyIdOf,
  fmtMoney,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import {
  Card,
  CreateLink,
  ErrorBox,
  Loading,
  PageHeader,
  StatusBadge,
  useLoad,
  type BadgeTone,
} from "../../components/ui";
import { monthEnd, monthStart, today } from "../commercial";
import { ReportToolbar } from "../../components/ReportToolbar";
import { JournalEntryCard } from "../../components/JournalEntryCard";
import { DateInput } from "../../components/DateInput";
import { PrintPreview } from "../../components/PrintPreview";
import { fmtDateArLong, fmtPeriodArLong } from "../../datesAr";

import { fmtDateDMY } from "../../dates";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { FilingPenaltyPolicyCard } from "./FilingPenaltyPolicy";
import { VatAmendmentPanel } from "./VatAmendmentPanel";
import { EtaFilesPanel } from "./EtaFiles";

interface VatPayment {
  id: number;
  amount: string;
  payment_date: string;
  treasury_name: string;
  entry_number: string | null;
  reversal_number: string | null;
  cancelled_at: string | null;
  cancel_reason: string;
  note: string;
}

interface VatReturn {
  id: number;
  period_key: string;
  period_start: string;
  period_end: string;
  status: "DRAFT" | "SUBMITTED" | "SETTLED" | "OFFSET" | "REFUND";
  offset_reason?: string;
  output_tax: string;
  input_tax: string;
  adjustment: string;
  adjustment_reason: string;
  net_payable: string;
  settlement_entry: number | null;
  settlement_number: string | null;
  paid_amount: string;
  remaining_amount: string;
  payment_status: "DRAFT" | "NONE" | "UNPAID" | "PARTIAL" | "PAID" | "OFFSET";
  settled_at: string | null;
  payments: VatPayment[];
  submitted_at: string | null;
  created_at: string;
}

const STATUS_LABEL: Record<VatReturn["status"], string> = {
  DRAFT: "مسودة",
  SUBMITTED: "مقدَّم",
  SETTLED: "مسدد",
  OFFSET: "مسوّى مقابل رصيد دائن",
  // رصيد دائن استُرد نقدًا بالكامل — حالة مشتقة من صفوف الاسترداد.
  // غيابها هنا كان يترك عمود الحالة فاضيًا في القائمة لإقرار مسترد.
  REFUND: "مسترد (رصيد دائن)",
};

/** لون شارة الحالة بنفس شارات البرنامج: مسودة رمادي، مقدَّم أزرق، مسوّى أخضر. */
const STATUS_TONE: Record<VatReturn["status"], "grey" | "blue" | "green"> = {
  DRAFT: "grey",
  SUBMITTED: "blue",
  SETTLED: "green",
  OFFSET: "green",
  REFUND: "green",
};

// حالة السداد تُعرض بجوار حالة الإقرار: الإقرار قد يكون «مقدَّمًا» ومع ذلك
// مسددًا جزئيًا برصيد متبقٍ — وهذا هو الفرق الذي يهم المحاسب.
const PAYMENT_LABEL: Record<string, { label: string; tone: BadgeTone }> = {
  NONE: { label: "لا مستحق", tone: "grey" },
  UNPAID: { label: "غير مسدد", tone: "red" },
  PARTIAL: { label: "مسدد جزئيًا", tone: "amber" },
  PAID: { label: "مسدد بالكامل", tone: "green" },
  OFFSET: { label: "مقفل مقابل رصيد دائن", tone: "grey" },
  REFUND: { label: "مسترد بالكامل", tone: "green" },
  DRAFT: { label: "مسودة", tone: "grey" },
};

interface VatPreview {
  period_start: string;
  period_end: string;
  period_key: string;
  output_tax: string;
  input_tax: string;
  net_payable: string;
  source: {
    sales_invoices: number;
    sales_returns: number;
    purchase_invoices: number;
    purchase_returns: number;
  };
}

interface TreasuryAccount {
  id: number;
  name: string;
  kind: string;
  current_balance: string;
}

export function VatReturnPage() {
  const { user } = useAuth();
  const [showPrint, setShowPrint] = useState(false);
  const { hasPerm } = usePermissions();
  const canManage = hasPerm("tax:manage") && hasPerm("core:branch_all");
  const companyId = companyIdOf(user);
  // شاشتان: قائمة الإقرارات، وإنشاء إقرار (معاينة الفترة) في مسار مستقل.
  const isNew = Boolean(useMatch("/tax/vat-return/new"));
  const navigate = useNavigate();

  // الفترة الافتراضية = الشهر كامل. كانت «من أول الشهر إلى اليوم» فيفتح
  // إقرار يوم 16/12 بفترة 01/12–16/12 ناقصة نصف الشهر.
  const [from, setFrom] = useState(monthStart());
  const [to, setTo] = useState(monthEnd());
  const [preview, setPreview] = useState<VatPreview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);

  const [selected, setSelected] = useState<VatReturn | null>(null);
  // كارت القيد المفتوح من «قيد التسوية» أو من قيد سداد.
  const [journalFor, setJournalFor] = useState<number | null>(null);
  const [adjustment, setAdjustment] = useState("");
  const [adjustmentReason, setAdjustmentReason] = useState("");
  const [treasuryId, setTreasuryId] = useState("");
  const [settlementDate, setSettlementDate] = useState(today());
  const [offsetReason, setOffsetReason] = useState("");
  // سداد جزئي: المبلغ الافتراضي = المتبقي، فيسدد كاملًا بضغطة واحدة أو يعدله.
  const [payAmount, setPayAmount] = useState("");
  const [payDate, setPayDate] = useState(today());
  const [payTreasuryId, setPayTreasuryId] = useState("");
  const [cancelReason, setCancelReason] = useState("");

  const list = useLoad<VatReturn[]>(
    async () =>
      apiGet<VatReturn[]>(`/tax/vat-returns/?company=${companyId}`),
    [companyId, refreshKey],
  );
  const treasury = useLoad<TreasuryAccount[]>(
    async () =>
      apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
    [companyId],
  );

  const loadPreview = async () => {
    setPreviewError(null);
    setPreview(null);
    setBusy(true);
    try {
      const p = await apiGet<VatPreview>(
        `/tax/vat-returns/preview/?company=${companyId}&period_start=${from}&period_end=${to}`,
      );
      setPreview(p);
    } catch (err) {
      setPreviewError(err instanceof Error ? err.message : "تعذّر المعاينة");
    } finally {
      setBusy(false);
    }
  };

  const createReturn = async () => {
    setError(null);
    setBusy(true);
    try {
      const obj = await apiPost<VatReturn>("/tax/vat-returns/", {
        company: companyId,
        period_start: from,
        period_end: to,
      });
      setNote(`أُنشئ الإقرار ${obj.period_key} كمسودة.`);
      setRefreshKey((k) => k + 1);
      setSelected(obj);
      setAdjustment(obj.adjustment);
      setAdjustmentReason(obj.adjustment_reason);
      // الشاشتان منفصلتان: بعد الإنشاء نرجع لقائمة الإقرارات.
      navigate("/tax/vat-return");
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر إنشاء الإقرار");
    } finally {
      setBusy(false);
    }
  };

  const openReturn = (v: VatReturn) => {
    setSelected(v);
    setAdjustment(v.adjustment);
    setAdjustmentReason(v.adjustment_reason);
    setOffsetReason("");
    setPayAmount(v.remaining_amount && Number(v.remaining_amount) > 0 ? v.remaining_amount : "");
    setPayDate(today());
    setCancelReason("");
    setNote(null);
    setError(null);
  };

  const saveAdjustment = async (e: FormEvent) => {
    e.preventDefault();
    if (!selected) return;
    setError(null);
    setBusy(true);
    try {
      const obj = await apiPatch<VatReturn>(`/tax/vat-returns/${selected.id}/`, {
        adjustment: adjustment || "0",
        adjustment_reason: adjustmentReason,
      });
      setSelected(obj);
      setNote("حُفظت التسوية.");
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حفظ التسوية");
    } finally {
      setBusy(false);
    }
  };

  const submitReturn = async () => {
    if (!selected) return;
    if (
      !window.confirm(
        `تقديم إقرار القيمة المضافة ${selected.period_key} إلى المصلحة؟ بعد التقديم لا يُعدَّل الإقرار، ويُسجَّل التقديم في التقويم الضريبي.`,
      )
    )
      return;
    setError(null);
    setBusy(true);
    try {
      const obj = await apiPostNoBody<VatReturn>(
        `/tax/vat-returns/${selected.id}/submit/`,
      );
      setSelected(obj);
      setNote(`تم تقديم الإقرار ${obj.period_key} — أُوقف تنبيه الفترة في التقويم الضريبي.`);
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تقديم الإقرار");
    } finally {
      setBusy(false);
    }
  };

  const settleReturn = async () => {
    if (!selected || !canManage || busy || selected.status !== "SUBMITTED" || selected.settlement_entry !== null || !treasuryId || !settlementDate) return;
    const account = (treasury.data ?? []).find((a) => String(a.id) === treasuryId);
    const payable = Number(selected.net_payable);
    if (
      !window.confirm(
        `تسوية إقرار القيمة المضافة ${selected.period_key} بتاريخ ${fmtDateDMY(settlementDate)}: ` +
          (payable > 0
            ? `دفع ${fmtMoney(selected.net_payable)} من ${account?.name ?? "الخزينة"}`
            : `استرداد ${fmtMoney(Math.abs(payable))} إلى ${account?.name ?? "الخزينة"}`) +
          "؟ سيُرحَّل قيد التسوية نهائيًا.",
      )
    )
      return;
    setError(null);
    setBusy(true);
    try {
      const obj = await apiPost<VatReturn>(
        `/tax/vat-returns/${selected.id}/settle/`,
        {
          treasury_account: Number(treasuryId),
          settlement_date: settlementDate,
          ...(payable < 0 ? { allow_credit_refund: true } : {}),
        },
      );
      setSelected(obj);
      setNote(
        `تمت التسوية بالقيد ${obj.settlement_number ?? ""} — ` +
          (Number(obj.net_payable) > 0
            ? "دُفع المستحق من الخزينة."
            : "استُرد الرصيد الدائن إلى الخزينة."),
      );
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تسوية الإقرار");
    } finally {
      setBusy(false);
    }
  };

  const payPartial = async () => {
    if (!selected || !canManage || busy || !payTreasuryId || !payDate || !payAmount) return;
    const account = (treasury.data ?? []).find((a) => String(a.id) === payTreasuryId);
    const remaining = Number(selected.remaining_amount);
    if (Number(payAmount) > remaining) {
      setError(`المبلغ أكبر من المتبقي (${fmtMoney(selected.remaining_amount)}) — الزيادة لا تُرحّل إلى إقرار آخر.`);
      return;
    }
    if (
      !window.confirm(
        `سداد ${fmtMoney(payAmount)} من إقرار ${selected.period_key} بتاريخ ${fmtDateDMY(payDate)} من ${account?.name ?? "الخزينة"}؟ سيُرحّل قيد السداد نهائيًا.`,
      )
    )
      return;
    setError(null);
    setBusy(true);
    try {
      const obj = await apiPost<VatReturn>(`/tax/vat-returns/${selected.id}/pay/`, {
        amount: payAmount,
        treasury_account: Number(payTreasuryId),
        payment_date: payDate,
        confirm_negative_treasury: true,
      });
      setSelected(obj);
      setPayAmount(obj.remaining_amount && Number(obj.remaining_amount) > 0 ? obj.remaining_amount : "");
      setNote(
        Number(obj.remaining_amount) > 0
          ? `سُدد جزء من الإقرار — المتبقي ${fmtMoney(obj.remaining_amount)}.`
          : `تم سداد الإقرار ${obj.period_key} بالكامل — أُقفل ماليًا.`,
      );
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تسجيل السداد");
    } finally {
      setBusy(false);
    }
  };

  const cancelPayment = async (payment: VatPayment) => {
    const reason = cancelReason.trim();
    if (!selected || !canManage || busy || !reason) return;
    if (
      !window.confirm(
        `إلغاء دفعة ${fmtMoney(payment.amount)} بتاريخ ${fmtDateDMY(payment.payment_date)}؟ سيُرحّل قيد عكسي ويرجع المبلغ إلى المتبقي.`,
      )
    )
      return;
    setError(null);
    setBusy(true);
    try {
      const obj = await apiPost<VatReturn>(`/tax/vat-returns/${selected.id}/cancel-payment/`, {
        payment_id: payment.id,
        reason,
      });
      setSelected(obj);
      setCancelReason("");
      setNote(`أُلغيت الدفعة — المتبقي ${fmtMoney(obj.remaining_amount)}.`);
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر إلغاء الدفعة");
    } finally {
      setBusy(false);
    }
  };

  const offsetReturn = async () => {
    const reason = offsetReason.trim();
    if (!selected || !canManage || busy || selected.status !== "SUBMITTED" || selected.settlement_entry !== null || Number(selected.net_payable) <= 0 || !reason)
      return;
    if (!window.confirm(`إقفال إقرار ${selected.period_key} مقابل الرصيد الدائن؟ لا يترتب على الإقفال دفع أو استرداد نقدي.`)) return;
    setError(null);
    setBusy(true);
    try {
      const obj = await apiPost<VatReturn>(`/tax/vat-returns/${selected.id}/offset/`, { reason });
      setSelected(obj);
      setOffsetReason("");
      setNote("سُوّي الإقرار مقابل الرصيد الدائن من غير حركة خزينة.");
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر إقفال الإقرار");
    } finally {
      setBusy(false);
    }
  };

  // الدفعات قد تغيب عن بيانات قديمة/اختبارات — لا نكسر الشاشة بغيابها.
  const payments = selected?.payments ?? [];

  return (
    <div>
      <PageHeader
        title={isNew ? "إقرار قيمة مضافة جديد" : "إقرارات القيمة المضافة"}
        subtitle={
          isNew
            ? "معاينة الفترة من الفواتير المرحّلة، راجعها ثم أنشئ الإقرار"
            : "الإقرارات السابقة وحالتها — افتح إقرارًا لمراجعته والتسوية"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/tax/vat-return">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && (
        <>
      <FilingPenaltyPolicyCard canManage={canManage} />

      <Card title="إقرار جديد — معاينة الفترة">
        <ReportToolbar
          path="/tax/vat-returns/preview/"
          query={`company=${companyId}&period_start=${from}&period_end=${to}`}
          disabled={!preview}
        />
        <div className="form-grid">
          <label className="field">
            <span>من</span>
            {/* تغيير الفترة يُلغي المعاينة: لا إنشاء لفترة لم تُعرَض أرقامها. */}
            <DateInput
              value={from}
              onChange={(v) => {
                setFrom(v);
                setPreview(null);
              }}
            />
          </label>
          <label className="field">
            <span>إلى</span>
            <DateInput
              value={to}
              onChange={(v) => {
                setTo(v);
                setPreview(null);
              }}
            />
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={loadPreview} disabled={busy}>
              معاينة
            </Button>
            <Button
              variant="primary"
              type="button"
              onClick={createReturn}
              disabled={!canManage || busy || !preview}
              title={
                preview
                  ? undefined
                  : "اعمل «معاينة» للفترة أولًا — لا يُنشأ إقرار بلا مراجعة أرقامه."
              }
            >
              إنشاء إقرار مسودة
            </Button>
          </div>
          {!preview && (
            <p className="muted small">
              اضغط «معاينة» لعرض ضريبة الفترة من الفواتير المرحّلة؛ زر الإنشاء
              يفتح بعدها.
            </p>
          )}
        </div>
        {previewError && <ErrorBox message={previewError} />}
        {preview && (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>البيان</th>
                  <th className="num">المبلغ</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>ضريبة المخرجات (مبيعات مرحّلة: {preview.source.sales_invoices} فاتورة، مرتجعات: {preview.source.sales_returns})</td>
                  <td className="num">{fmtMoney(preview.output_tax)}</td>
                </tr>
                <tr>
                  <td>ضريبة المدخلات (مشتريات مرحّلة: {preview.source.purchase_invoices} فاتورة، مرتجعات: {preview.source.purchase_returns})</td>
                  <td className="num">{fmtMoney(preview.input_tax)}</td>
                </tr>
                <tr>
                  <td>
                    <strong>الصافي المستحق {Number(preview.net_payable) < 0 ? "(رصيد دائن)" : ""}</strong>
                  </td>
                  <td className="num">
                    <strong>{fmtMoney(preview.net_payable)}</strong>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        )}
        {error && <ErrorBox message={error} />}
        {note && <div className="success-box">{note}</div>}
      </Card>
        </>
      )}
      {!isNew && (
        <>
      <Card title="الإقرارات">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/tax/vat-return/new">+ إقرار جديد</CreateLink>
        </div>
        {list.loading ? (
          <Loading />
        ) : list.error ? (
          <ErrorBox message={list.error} />
        ) : !list.data || list.data.length === 0 ? (
          <EmptyState title="لا توجد إقرارات بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الفترة</th>
                  <th>المخرجات</th>
                  <th>المدخلات</th>
                  <th>التسوية</th>
                  <th>الصافي</th>
                  <th>المسدد</th>
                  <th>المتبقي</th>
                  <th>الحالة</th>
                  <th>السداد</th>
                  <th>قيد التسوية</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {list.data.map((v) => (
                  <tr key={v.id}>
                    <td>{v.period_key}</td>
                    <td className="num">{fmtMoney(v.output_tax)}</td>
                    <td className="num">{fmtMoney(v.input_tax)}</td>
                    <td className="num">{fmtMoney(v.adjustment)}</td>
                    <td className="num">{fmtMoney(v.net_payable)}</td>
                    <td className="num">{fmtMoney(v.paid_amount)}</td>
                    <td className="num">{fmtMoney(v.remaining_amount)}</td>
                    <td>
                      <StatusBadge tone={STATUS_TONE[v.status]}>{STATUS_LABEL[v.status]}</StatusBadge>
                    </td>
                    <td>
                      {PAYMENT_LABEL[v.payment_status] ? (
                        <StatusBadge tone={PAYMENT_LABEL[v.payment_status].tone} dot>
                          {PAYMENT_LABEL[v.payment_status].label}
                        </StatusBadge>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td>
                      {v.settlement_entry ? (
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => setJournalFor(v.settlement_entry ?? null)} title="عرض قيد التسوية بسطوره">
                          {v.settlement_number ? `قيد ${v.settlement_number}` : "عرض القيد"}
                        </Button>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td>
                      <Button plain className="btn btn-ghost" type="button" onClick={() => openReturn(v)}>
                        فتح
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {selected && (
        <Card title={`إقرار ${selected.period_key} — ${STATUS_LABEL[selected.status]}`}>
          <div className="row-actions" style={{ marginBottom: "0.5rem" }}>
            {PAYMENT_LABEL[selected.payment_status] && (
              <StatusBadge tone={PAYMENT_LABEL[selected.payment_status].tone} dot>
                {PAYMENT_LABEL[selected.payment_status].label}
              </StatusBadge>
            )}
            {Number(selected.net_payable) > 0 && (
              <span className="muted small">
                مسدد {fmtMoney(selected.paid_amount)} · متبقٍ {fmtMoney(selected.remaining_amount)}
              </span>
            )}
          </div>
          <div className="row-actions" style={{ marginBottom: "0.75rem" }}>
            <Button variant="outline-secondary" className="no-print" type="button" onClick={() => setShowPrint(true)}
            >
              طباعة الإقرار
            </Button>
          </div>
          {/* ملفات مصلحة الضرائب: شيت المبيعات وشيت المشتريات جاهزين للرفع. */}
          <div className="no-print" style={{ marginBottom: "0.75rem" }}>
            <EtaFilesPanel vatReturnId={selected.id} />
          </div>
          {selected.status !== "DRAFT" && (
            <VatAmendmentPanel
              vatReturnId={selected.id}
              periodKey={selected.period_key}
              netPayable={String(selected.net_payable ?? "0")}
              canManage={canManage}
              onChanged={() => setRefreshKey((k) => k + 1)}
            />
          )}
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>البيان</th>
                  <th className="num">المبلغ</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>ضريبة المخرجات</td>
                  <td className="num">{fmtMoney(selected.output_tax)}</td>
                </tr>
                <tr>
                  <td>ضريبة المدخلات</td>
                  <td className="num">{fmtMoney(selected.input_tax)}</td>
                </tr>
                <tr>
                  <td>الصافي المستحق {Number(selected.net_payable) < 0 ? "(رصيد دائن يُسترد)" : ""}</td>
                  <td className="num">
                    <strong>{fmtMoney(selected.net_payable)}</strong>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          {payments.length > 0 && (
            <div className="table-wrap">
              <table className="table dense">
                <thead>
                  <tr>
                    <th>تاريخ السداد</th>
                    <th>المبلغ</th>
                    <th>الخزينة</th>
                    <th>القيد</th>
                    <th>الحالة</th>
                    <th>ملاحظة</th>
                  </tr>
                </thead>
                <tbody>
                  {payments.map((p) => (
                    <tr key={p.id}>
                      <td>{fmtDateDMY(p.payment_date)}</td>
                      <td className="num">{fmtMoney(p.amount)}</td>
                      <td>{p.treasury_name}</td>
                      <td>
                        {p.entry_number ? (
                          <Link className="btn btn-outline-secondary btn-sm" to={`/accounting/journals?search=${encodeURIComponent(p.entry_number)}`} title="فتح القيد في شاشة القيود">
                            {p.entry_number}
                          </Link>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td>
                        {p.cancelled_at ? (
                          <StatusBadge tone="red">ملغاة</StatusBadge>
                        ) : (
                          <StatusBadge tone="green">مرحّلة</StatusBadge>
                        )}
                      </td>
                      <td>{p.cancelled_at ? p.cancel_reason : p.note || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {selected.status === "DRAFT" ? (
            <form onSubmit={saveAdjustment}>
              <div className="form-grid">
                <label className="field">
                  <span>تسوية يدوية (موجبة تزيد المستحق، سالبة تخفضه)</span>
                  <input
                    type="number"
                    step="0.01"
                    value={adjustment}
                    onChange={(e) => setAdjustment(e.target.value)}
                    disabled={!canManage}
                  />
                </label>
                <label className="field">
                  <span>سبب التسوية</span>
                  <input
                    type="text"
                    value={adjustmentReason}
                    onChange={(e) => setAdjustmentReason(e.target.value)}
                    disabled={!canManage}
                  />
                </label>
                <div className="form-actions">
                  <Button variant="primary" type="submit" disabled={!canManage || busy}>
                    حفظ التسوية
                  </Button>
                  <Button variant="primary" type="button" onClick={submitReturn} disabled={!canManage || busy}>
                    تقديم الإقرار
                  </Button>
                </div>
              </div>
            </form>
          ) : selected.status === "OFFSET" ? (
            selected.offset_reason && <p>سبب الإقفال: {selected.offset_reason}</p>
          ) : (
            <>
            {Number(selected.net_payable) > 0 && Number(selected.remaining_amount) > 0 && (
              <div className="form-grid" style={{ marginBottom: "0.75rem" }}>
                <label className="field">
                  <span>مبلغ السداد (المتبقي {fmtMoney(selected.remaining_amount)})</span>
                  <input
                    type="number"
                    step="0.01"
                    min="0.01"
                    max={selected.remaining_amount}
                    value={payAmount}
                    onChange={(e) => setPayAmount(e.target.value)}
                    disabled={!canManage || busy}
                  />
                </label>
                <label className="field">
                  <span>حساب الخزينة</span>
                  <select
                    value={payTreasuryId}
                    onChange={(e) => setPayTreasuryId(e.target.value)}
                    disabled={!canManage || busy}
                  >
                    <option value="">اختر حساب خزينة…</option>
                    {(treasury.data ?? []).map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.name} — {fmtMoney(t.current_balance)}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span>تاريخ السداد الفعلي</span>
                  <DateInput value={payDate} onChange={setPayDate} required disabled={!canManage || busy} />
                </label>
                <div className="form-actions">
                  <Button
                    variant="primary"
                    type="button"
                    onClick={payPartial}
                    disabled={!canManage || busy || !payTreasuryId || !payDate || !payAmount}
                  >
                    سداد (جزئي أو كامل)
                  </Button>
                </div>
              </div>
            )}
            {canManage && payments.some((p) => !p.cancelled_at) && (
              <div className="form-grid" style={{ marginBottom: "0.75rem" }}>
                <label className="field">
                  <span>سبب إلغاء دفعة</span>
                  <input value={cancelReason} onChange={(e) => setCancelReason(e.target.value)} disabled={busy} />
                </label>
                <div className="form-actions">
                  {payments
                    .filter((p) => !p.cancelled_at)
                    .map((p) => (
                      <Button
                        key={p.id}
                        variant="outline-secondary"
                        type="button"
                        onClick={() => cancelPayment(p)}
                        disabled={busy || !cancelReason.trim()}
                        title={cancelReason.trim() ? undefined : "اكتب سبب الإلغاء أولًا — يُسجَّل في سجل التدقيق."}
                      >
                        إلغاء دفعة {fmtMoney(p.amount)}
                      </Button>
                    ))}
                </div>
              </div>
            )}
            <div className="form-grid">
              <label className="field">
                <span>حساب الخزينة للتسوية</span>
                <select
                  value={treasuryId}
                  onChange={(e) => setTreasuryId(e.target.value)}
                  disabled={!canManage || selected.settlement_entry !== null}
                >
                  <option value="">اختر حساب خزينة…</option>
                  {(treasury.data ?? []).map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name} — {fmtMoney(t.current_balance)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>تاريخ التسوية الفعلي</span>
                <DateInput
                  value={settlementDate}
                  onChange={setSettlementDate}
                  required
                  disabled={!canManage || selected.settlement_entry !== null}
                />
              </label>
              <div className="form-actions">
                <Button variant="primary" type="button" onClick={settleReturn} disabled={ !canManage || !treasuryId || !settlementDate || busy || selected.settlement_entry !== null || Number(selected.net_payable) === 0 }>
                  {selected.settlement_entry !== null
                    ? "تمت التسوية"
                    : Number(selected.net_payable) === 0
                      ? "الصافي صفر — لا تسوية مطلوبة"
                      : Number(selected.net_payable) < 0
                        ? "استرداد الرصيد الدائن"
                        : "تسوية الإقرار"}
                </Button>
              </div>
              {canManage && selected.settlement_entry === null && Number(selected.net_payable) > 0 && (
                <>
                  <label className="field">
                    <span>سبب الإقفال</span>
                    <input value={offsetReason} onChange={(e) => setOffsetReason(e.target.value)} disabled={busy} />
                  </label>
                  <div className="form-actions">
                    <Button variant="outline-secondary" type="button" onClick={offsetReturn} disabled={busy || !offsetReason.trim()}>
                      إقفال مقابل الرصيد الدائن
                    </Button>
                  </div>
                </>
              )}
            </div>
            </>
          )}
        </Card>
      )}
        </>
      )}

      {showPrint && selected && (
        <PrintPreview
          docType="vat_return"
          title={`إقرار ضريبة القيمة المضافة — ${selected.period_key}`}
          printDate={fmtDateArLong(today())}
          companyName={typeof user?.company === "object" ? user.company?.name : ""}
          meta={[
            { label: "الفترة", value: fmtPeriodArLong(selected.period_start, selected.period_end) },
            { label: "حالة الإقرار", value: STATUS_LABEL[selected.status] },
            ...(selected.submitted_at
              ? [{ label: "تاريخ التقديم", value: fmtDateArLong(selected.submitted_at) }]
              : []),
          ]}
          onClose={() => setShowPrint(false)}
        >
          <table className="table table--dense">
            <thead>
              <tr>
                <th>البيان</th>
                <th>المبلغ</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>ضريبة المخرجات (من فواتير البيع المرحّلة)</td>
                <td className="num">{fmtMoney(selected.output_tax)}</td>
              </tr>
              <tr>
                <td>ضريبة المدخلات (من فواتير الشراء المرحّلة)</td>
                <td className="num">{fmtMoney(selected.input_tax)}</td>
              </tr>
              {Number(selected.adjustment) !== 0 && (
                <tr>
                  <td>
                    تسوية يدوية
                    {selected.adjustment_reason ? ` — ${selected.adjustment_reason}` : ""}
                  </td>
                  <td className="num">{fmtMoney(selected.adjustment)}</td>
                </tr>
              )}
              <tr>
                <td>
                  <strong>
                    {Number(selected.net_payable) < 0
                      ? "رصيد دائن يُسترد"
                      : "الصافي المستحق للمصلحة"}
                  </strong>
                </td>
                <td className="num">
                  <strong>{fmtMoney(selected.net_payable)}</strong>
                </td>
              </tr>
            </tbody>
          </table>
        </PrintPreview>
      )}
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد تسوية إقرار القيمة المضافة" onClose={() => setJournalFor(null)} />
      )}
    </div>
  );
}
