import { useState, type FormEvent } from "react";
import { fmtMoney, medicalApi, type PatientAdvance, type VisitInvoice } from "../../api";
import { usePermissions } from "../../permissions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { Button } from "../../components/Button";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { fmtDateDMY } from "../../dates";
import { ADVANCE_STATUS_AR, StatusPill, useMedicalLookups, today } from "./shared";
import { DateInput } from "../../components/DateInput";

/** سلف المرضى: قبض مقدم (2145) يُخصم على فاتورة (2145/1100) أو يُرد. */
export default function PatientAdvancesPage() {
  const [journalFor, setJournalFor] = useState<{ id: number; title: string } | null>(null);

  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("medical:create");
  const canPost = hasPerm("medical:post");
  const canReverse = hasPerm("medical:reverse");
  const { companyId, patients, branches, treasury } = useMedicalLookups();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [patientId, setPatientId] = useState("");
  const [amount, setAmount] = useState("");
  const [advanceDate, setAdvanceDate] = useState(today());
  const [branchId, setBranchId] = useState("");
  const [treasuryId, setTreasuryId] = useState("");
  const [selected, setSelected] = useState<PatientAdvance | null>(null);
  const [invoiceId, setInvoiceId] = useState("");
  const [allocateAmount, setAllocateAmount] = useState("");
  const [refundAmount, setRefundAmount] = useState("");

  const advances = useLoad<PatientAdvance[]>(
    () => medicalApi.patientAdvances.list(companyId ?? 0),
    [companyId],
  );
  const invoices = useLoad<VisitInvoice[]>(
    () => (selected ? medicalApi.invoices.list(companyId ?? 0) : Promise.resolve([])),
    [companyId, selected?.id],
  );

  const refresh = async () => {
    const data = await medicalApi.patientAdvances.list(companyId ?? 0);
    advances.setData(data);
    if (selected) {
      const fresh = data.find((row) => row.id === selected.id);
      if (fresh) setSelected(fresh);
    }
  };

  const wrap = async (fn: () => Promise<unknown>, fallback: string) => {
    setError(null);
    setBusy(true);
    try {
      await fn();
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : fallback);
    } finally {
      setBusy(false);
    }
  };

  const create = async (e: FormEvent) => {
    e.preventDefault();
    if (!canCreate) return;
    await wrap(
      () =>
        medicalApi.patientAdvances.create({
          branch: Number(branchId || branches.data?.[0]?.id || 0),
          patient: Number(patientId),
          treasury_account: Number(treasuryId || treasury.data?.[0]?.id || 0),
          amount: Number(amount || 0),
          advance_date: advanceDate,
        }),
      "تعذّر تسجيل السلفة",
    );
    setAmount("");
  };

  const allocate = async () => {
    if (!selected || !invoiceId) return;
    await wrap(
      () =>
        medicalApi.patientAdvances.allocate(selected.id, {
          invoice: Number(invoiceId),
          amount: allocateAmount ? Number(allocateAmount) : undefined,
        }),
      "تعذّر التخصيص",
    );
    setAllocateAmount("");
  };

  const refund = async () => {
    if (!selected) return;
    await wrap(
      () =>
        medicalApi.patientAdvances.refund(selected.id, {
          amount: Number(refundAmount || 0),
          refund_date: today(),
        }),
      "تعذّر الرد",
    );
    setRefundAmount("");
  };

  const reverse = async (row: PatientAdvance) => {
    const reason = window.prompt(`سبب عكس سلفة ${row.number}؟`) ?? "";
    if (!reason.trim()) return;
    await wrap(() => medicalApi.patientAdvances.reverse(row.id, reason), "تعذّر عكس السلفة");
  };

  const patientInvoices = (invoices.data ?? []).filter(
    (inv) => selected != null && inv.patient_name === selected.patient_name && inv.status === "POSTED",
  );

  return (
    <div>
      <PageHeader
        title="سلف المرضى"
        subtitle="دفعة مقدمة من المريض (إيراد مقدم 2145) تُخصم على فواتير الزيارات بعدها — أو تُرد له"
      />
      {error && <ErrorBox message={error} />}
      {canCreate && (
        <Card title="تسجيل سلفة">
          <form className="form-grid" onSubmit={create}>
            <label className="field">
              <span>المريض *</span>
              <select value={patientId} onChange={(e) => setPatientId(e.target.value)} required>
                <option value="">— اختر —</option>
                {(patients.data ?? []).map((p) => (
                  <option key={p.id} value={p.id}>{p.name}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>المبلغ *</span>
              <input type="number" step="0.01" min="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} required />
            </label>
            <label className="field">
              <span>التاريخ</span>
              <DateInput value={advanceDate} onChange={setAdvanceDate} />
            </label>
            <label className="field">
              <span>الفرع *</span>
              <select value={branchId} onChange={(e) => setBranchId(e.target.value)}>
                {(branches.data ?? []).map((b) => (
                  <option key={b.id} value={b.id}>{b.name}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>الخزينة *</span>
              <select value={treasuryId} onChange={(e) => setTreasuryId(e.target.value)}>
                {(treasury.data ?? []).map((t) => (
                  <option key={t.id} value={t.id}>{t.name}</option>
                ))}
              </select>
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={busy}>
                {busy ? "جارٍ الحفظ…" : "تسجيل السلفة"}
              </Button>
            </div>
          </form>
        </Card>
      )}
      {selected && (
        <Card title={`إجراءات السلفة ${selected.number} — المتبقي ${fmtMoney(selected.remaining_amount)}`}>
          {canPost && (
            <div className="form-grid">
              <label className="field">
                <span>فاتورة زيارة مرحّلة</span>
                <select value={invoiceId} onChange={(e) => setInvoiceId(e.target.value)}>
                  <option value="">— اختر —</option>
                  {patientInvoices.map((inv) => (
                    <option key={inv.id} value={inv.id}>
                      {inv.number} — {fmtMoney(inv.patient_share)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>مبلغ التخصيص (فارغ = المستحق كله)</span>
                <input type="number" step="0.01" min="0" value={allocateAmount} onChange={(e) => setAllocateAmount(e.target.value)} />
              </label>
              <div className="form-actions">
                <Button type="button" onClick={allocate} disabled={busy || !invoiceId}>
                  تخصيص على الفاتورة
                </Button>
              </div>
              <label className="field">
                <span>مبلغ الرد</span>
                <input type="number" step="0.01" min="0" value={refundAmount} onChange={(e) => setRefundAmount(e.target.value)} />
              </label>
              <div className="form-actions">
                <Button type="button" onClick={refund} disabled={busy || !refundAmount}>
                  رد للمريض
                </Button>
              </div>
            </div>
          )}
          {selected.allocations.filter((row) => !row.reversed).length > 0 && (
            <DataTable
              rows={selected.allocations.filter((row) => !row.reversed)}
              rowKey={(row) => row.id}
              tableClassName="table--mobile-cards"
              searchable={false}
              columns={[
                {
                  key: "invoice",
                  header: "الفاتورة",
                  // القيد جوّه خلية الفاتورة مش عمود جديد: الجدول ده جدول
                  // تفاصيل جوّه كارت، وعمود زيادة بيزوّد زحمة بلا فايدة.
                  render: (row) => (
                    <>
                      {row.invoice_number ?? row.invoice}
                      {row.journal_entry ? (
                        <div>
                          <JournalInlineLink
                            number={row.journal_number}
                            onClick={() =>
                              setJournalFor({ id: Number(row.journal_entry), title: "قيد تخصيص دفعة المريض" })
                            }
                          />
                        </div>
                      ) : null}
                      {row.fx_journal_entry ? (
                        <div>
                          <JournalInlineLink
                            number={row.fx_journal_number}
                            onClick={() =>
                              setJournalFor({ id: Number(row.fx_journal_entry), title: "قيد فرق العملة — التخصيص" })
                            }
                          />
                        </div>
                      ) : null}
                    </>
                  ),
                },
                { key: "date", header: "التاريخ", date: true, render: (row) => fmtDateDMY(row.allocation_date) },
                { key: "amount", header: "المبلغ", numeric: true, render: (row) => fmtMoney(row.amount) },
                { key: "origin", header: "المصدر", render: (row) => (row.origin === "AUTO" ? "تلقائي" : "يدوي") },
                {
                  key: "actions",
                  header: "إجراءات",
                  render: (row) =>
                    canReverse ? (
                      <Button
                        plain
                        type="button"
                        onClick={() =>
                          wrap(
                            () => medicalApi.patientAdvances.reverseAllocation(selected.id, row.id),
                            "تعذّر عكس التخصيص",
                          )
                        }
                      >
                        عكس التخصيص
                      </Button>
                    ) : null,
                },
              ]}
            />
          )}
          <div className="form-actions">
            <Button plain type="button" onClick={() => setSelected(null)}>
              إغلاق
            </Button>
          </div>
        </Card>
      )}
      {advances.loading && <Loading />}
      {advances.error && <ErrorBox message={advances.error} />}
      <Card title="السلف المسجلة">
        <DataTable
          rows={advances.data ?? []}
          rowKey={(row) => row.id}
          tableClassName="table--mobile-cards"
          emptyMessage="لا توجد سلف بعد."
          rowProps={(row) => ({ onClick: () => setSelected(row), style: { cursor: "pointer" } })}
          columns={[
            // اسم المريض هو العمود المرن (بلا عرض ثابت)، ورقم السلفة تحته
            // كسطر ثانوي — الجدول ١٢٨٠ كان يضغط الاسم لصفر لأن الأعمدة
            // الرقمية بأعراضها الثابتة كانت تستهلك عرض الكارت كله.
            {
              key: "patient",
              header: "المريض",
              emphasis: "name",
              render: (row) => row.patient_name ?? "—",
              secondary: (row) => row.number,
            },
            { key: "date", header: "التاريخ", date: true, width: "6.5rem", render: (row) => fmtDateDMY(row.advance_date) },
            { key: "amount", header: "المبلغ", numeric: true, width: "6.5rem", render: (row) => fmtMoney(row.amount) },
            {
              key: "allocated",
              header: "المخصص",
              numeric: true,
              width: "6.5rem",
              render: (row) => fmtMoney(row.allocated_amount),
            },
            {
              key: "remaining",
              header: "المتبقي",
              numeric: true,
              emphasis: "total",
              width: "8rem",
              render: (row) => fmtMoney(row.remaining_amount),
            },
            {
              key: "status",
              header: "الحالة",
              width: "8rem",
              render: (row) => <StatusPill status={row.status} labels={ADVANCE_STATUS_AR} />,
            },
            {
              key: "actions",
              header: "إجراءات",
              width: "6rem",
              render: (row) =>
                canReverse && row.status !== "REVERSED" ? (
                  <Button plain type="button" onClick={() => reverse(row)}>
                    عكس
                  </Button>
                ) : null,
            },
          ]}
        />
        {journalFor && (
        <JournalEntryCard entryId={journalFor.id} title={journalFor.title} onClose={() => setJournalFor(null)} />
      )}
    </Card>
    </div>
  );
}
