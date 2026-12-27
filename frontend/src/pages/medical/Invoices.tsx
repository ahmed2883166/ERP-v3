import { useState, type FormEvent } from "react";
import {
  fmtMoney,
  medicalApi,
  type VisitInvoice,
} from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad,
  DataTable,
} from "../../components/ui";
import { AdjustmentItemsCard } from "../../components/InvoiceAdjustments";
import { fmtDateDMY } from "../../dates";
import { docNumber } from "../../labels";
import {
  INVOICE_LINE_KIND_AR,
  INVOICE_STATUS_AR,
  StatusPill,
  today,
  useMedicalLookups,
} from "./shared";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { RowActions } from "../../components/RowActions";
import { EmptyState } from "../../components/EmptyState";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";

export default function InvoicesPage() {
  const { hasPerm } = usePermissions();
  const canPost = hasPerm("medical:post");
  const canReverse = hasPerm("medical:reverse");
  const canDelete = hasPerm("medical:delete");
  const { companyId, treasury, patients } = useMedicalLookups();

  const [formError, setFormError] = useState<string | null>(null);
  // كارت القيد المفتوح من رابط «قيد» تحت الحالة.
  const [journalFor, setJournalFor] = useState<number | null>(null);
  const [selected, setSelected] = useState<VisitInvoice | null>(null);
  const [collectKind, setCollectKind] = useState("PATIENT");
  const [collectAccount, setCollectAccount] = useState("");
  const [collectAmount, setCollectAmount] = useState("");
  const [collectDate, setCollectDate] = useState(today());
  const [busy, setBusy] = useState(false);

  const invoices = useLoad<VisitInvoice[]>(
    () => medicalApi.invoices.list(companyId ?? 0),
    [companyId],
  );

  const refresh = async () => {
    const data = await medicalApi.invoices.list(companyId ?? 0);
    invoices.setData(data);
    if (selected) {
      const fresh = data.find((i) => i.id === selected.id);
      if (fresh) setSelected(fresh);
    }
  };

  const wrap = async (fn: () => Promise<unknown>) => {
    setFormError(null);
    setBusy(true);
    try {
      await fn();
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    } finally {
      setBusy(false);
    }
  };

  // خزائن فرع الفاتورة فقط (والعامة بلا فرع) — الخادم يرفض خزينة
  // فرع آخر، فلا تُعرض أصلًا في قائمة التحصيل.
  const collectTreasury = (treasury.data ?? []).filter(
    (t) => t.is_active && (t.branch == null || t.branch === selected?.branch),
  );

  const submitCollect = async (e: FormEvent) => {
    e.preventDefault();
    if (!selected || !companyId) return;
    // فرع التحصيل هو فرع الفاتورة نفسه، لا الفرع الرئيسي.
    const branchId = selected.branch;
    if (!branchId || !collectAccount || !collectAmount) {
      setFormError("اختر حساب الخزينة وأدخل المبلغ.");
      return;
    }
    await wrap(() =>
      medicalApi.invoices.collect(selected.id, {
        branch: branchId,
        treasury_account: Number(collectAccount),
        kind: collectKind,
        payment_date: collectDate,
        amount: Number(collectAmount),
      }),
    );
    setCollectAmount("");
  };

  return (
    <div>
      <PageHeader title="فواتير الزيارات" subtitle="فاتورة واحدة لكل زيارة — الكشف + الفحوصات + الأدوية المصروفة، مع تقسيم حصة المريض والتأمين" />

      {selected && (
        <Card title={`فاتورة ${docNumber(selected)} — ${selected.patient_name ?? ""}`}>
          <p className="muted">
            الإجمالي {fmtMoney(selected.total_amount)} — حصة المريض {fmtMoney(selected.patient_share)} — حصة التأمين {fmtMoney(selected.insurance_share)}
            {selected.insurance_coverage_pct != null && ` (تغطية ${String(selected.insurance_coverage_pct)}%)`}
          </p>
          {(selected.lines ?? []).length > 0 && (
            <DataTable
              columns={[
                { key: "c1", header: "النوع", render: (l) => INVOICE_LINE_KIND_AR[l.kind] ?? l.kind },
                { key: "c2", header: "البيان", render: (l) => l.description },
                { key: "c3", header: "المبلغ", numeric: true, render: (l) => fmtMoney(l.amount) },
              ]}
              rows={selected.lines ?? []}
              rowKey={(l) => l.id}
  tableClassName="table--mobile-cards"
/>
          )}
          {(selected.adjustments_detail ?? []).length > 0 && (
            <p className="muted">
              البنود المرنة: {(selected.adjustments_detail ?? []).map((a) => `${a.name} ${a.kind === "DEDUCTION" ? "-" : "+"}${fmtMoney(a.amount)}`).join("، ")}
              {" — "}صافيها {fmtMoney(selected.adjustments_total ?? 0)} وضريبتها {fmtMoney(selected.tax_total ?? 0)}
            </p>
          )}
          <div className="form-actions">
            {canPost && selected.status === "DRAFT" && (
              <Button variant="primary" type="button" onClick={() => {
                if (
                  !window.confirm(
                    `ترحيل فاتورة الطبيب ${docNumber(selected)}` +
                      (selected.patient_name ? ` للعميل ${selected.patient_name}` : "") +
                      ` بإجمالي ${fmtMoney(selected.total_amount ?? 0)}؟ الترحيل يُثبت الإيراد ويستهلك المخزون المرتبط.`,
                  )
                )
                  return;
                void wrap(() => medicalApi.invoices.post(selected.id));
              }} disabled={busy}>
                ترحيل الفاتورة
              </Button>
            )}
            {canReverse && selected.status === "POSTED" && (
              <Button variant="outline-danger" type="button" onClick={() => {
                if (
                  !window.confirm(
                    `عكس فاتورة الطبيب ${docNumber(selected)}؟ سيُرحَّل قيد عكسي، والأدوية المصروفة تبقى هالكة ولا تعود للمخزون.`,
                  )
                )
                  return;
                void wrap(() => medicalApi.invoices.reverse(selected.id));
              }} disabled={busy}>
                عكس الفاتورة
              </Button>
            )}
            {canPost && selected.status === "POSTED" && Number(selected.insurance_share) > 0 && !selected.claim_id && (
              <Button variant="outline-primary" type="button" onClick={() => {
                if (
                  !window.confirm(
                    `تقديم مطالبة تأمين على فاتورة ${docNumber(selected)}` +
                      ` بحصة تأمين ${fmtMoney(selected.insurance_share ?? 0)}؟ المطالبة تُرسل لشركة التأمين وتنتظر قرارها.`,
                  )
                )
                  return;
                void wrap(() => medicalApi.invoices.submitClaim(selected.id));
              }} disabled={busy}>
                تقديم مطالبة تأمين
              </Button>
            )}
            {canDelete && selected.status === "DRAFT" && (
              <Button variant="outline-danger" type="button" onClick={() => {
                if (!window.confirm(`حذف مسودة الفاتورة ${docNumber(selected)}؟ لا يمكن التراجع.`)) return;
                void wrap(() => medicalApi.invoices.remove(selected.id));
              }} disabled={busy}>
                حذف المسودة
              </Button>
            )}
          </div>

          {selected.status === "POSTED" && canPost && (
            <form className="form-grid" onSubmit={submitCollect}>
              <label className="field">
                <span>نوع التحصيل</span>
                <select value={collectKind} onChange={(e) => setCollectKind(e.target.value)}>
                  <option value="PATIENT">من المريض</option>
                  <option value="INSURANCE">من التأمين</option>
                </select>
              </label>
              <label className="field">
                <span>حساب الخزينة *</span>
                <select value={collectAccount} onChange={(e) => setCollectAccount(e.target.value)} required>
                  <option value="">— اختر الحساب —</option>
                  {collectTreasury.map((t) => (
                    <option key={t.id} value={String(t.id)}>{t.name} — {fmtMoney(t.current_balance)}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>المبلغ *</span>
                <input type="number" step="0.01" min="0" value={collectAmount} onChange={(e) => setCollectAmount(e.target.value)} required />
              </label>
              <label className="field">
                <span>تاريخ التحصيل</span>
                <DateInput value={collectDate} onChange={(v) => setCollectDate(v)} />
              </label>
              <div className="form-actions">
                <Button variant="primary" type="submit" disabled={busy}>
                  {busy ? "جارٍ التحصيل…" : "تحصيل"}
                </Button>
              </div>
            </form>
          )}
          <ErrorBox message={formError} />
        </Card>
      )}

      <AdjustmentItemsCard endpoint="/medical/invoice-adjustment-items/" companyId={companyId} ownerField="patient" ownerLabel="المريض" owners={patients.data ?? []} title="بنود إضافات وخصومات كل مريض" />
      <Card title="قائمة فواتير الزيارات">
        {invoices.loading ? (
          <Loading />
        ) : invoices.error ? (
          <ErrorBox message={invoices.error} />
        ) : (invoices.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد فواتير بعد — تُنشأ من صفحة الزيارات." />
        ) : (
          <div className="table-wrap">
            {/* عمود الإجراءات مثبّت مع عمود الحالة (sticky-actions): الجدول
                ٩ أعمدة، فكان زر «التفاصيل» يخرج عن الحافة على ١٢٨٠/١٣٦٦. */}
            <DataTable
              columns={[
                         { key: "c1", header: "رقم الفاتورة", render: (inv) => docNumber(inv) },
                         { key: "c2", header: "الزيارة", render: (inv) => inv.visit_number || `#${inv.visit}` },
                         {
                  key: "c4",
                  header: "التاريخ",
                  className: "nowrap",
                  render: (inv) => fmtDateDMY(inv.invoice_date),
                },
                         { key: "c5", header: "الإجمالي", numeric: true, render: (inv) => fmtMoney(inv.total_amount) },
                         {
                  key: "c8",
                  header: "الحالة",
                  render: (inv) => (
                    <>
                      <StatusPill status={inv.status} labels={INVOICE_STATUS_AR} />
                      {inv.journal_entry ? (
                        <div>
                          <JournalInlineLink onClick={() => setJournalFor(inv.journal_entry ?? null)} />
                        </div>
                      ) : null}
                    </>
                  ),
                },
                         {
                  key: "actions",
                  header: "إجراءات",
                  render: (inv) => (
                    <RowActions
                      primary={
                        <Button variant="outline-primary" size="sm" type="button" onClick={() => { setSelected(inv); setCollectAccount(""); }}>
                          التفاصيل
                        </Button>
                      }
                    />
                  ),
                },
                       ]}
              rows={invoices.data ?? []}
              rowKey={(inv) => inv.id}
  tableClassName="table--mobile-cards"
/>
          </div>
        )}
      </Card>
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد فاتورة الزيارة" onClose={() => setJournalFor(null)} />
      )}
    </div>
  );
}
