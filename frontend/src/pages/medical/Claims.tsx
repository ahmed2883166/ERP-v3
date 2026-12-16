import { useState } from "react";
import {
  fmtMoney,
  medicalApi,
  type InsuranceClaim,
} from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import {
  CLAIM_STATUS_AR,
  StatusPill,
  useMedicalLookups,
} from "./shared";
import { fmtDateDMY } from "../../dates";
import { docNumber } from "../../labels";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

export default function ClaimsPage() {
  const { hasPerm } = usePermissions();
  const canApprove = hasPerm("medical:approve");
  const { companyId } = useMedicalLookups();

  const [formError, setFormError] = useState<string | null>(null);
  const [selected, setSelected] = useState<InsuranceClaim | null>(null);
  const [decision, setDecision] = useState("APPROVED");
  const [approvedAmount, setApprovedAmount] = useState("");
  const [decisionNotes, setDecisionNotes] = useState("");
  const [busy, setBusy] = useState(false);

  const claims = useLoad<InsuranceClaim[]>(
    () => medicalApi.claims.list(companyId ?? 0),
    [companyId],
  );

  const refresh = async () => {
    const data = await medicalApi.claims.list(companyId ?? 0);
    claims.setData(data);
    if (selected) {
      const fresh = data.find((c) => c.id === selected.id);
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

  const submitDecision = async () => {
    if (!selected) return;
    if (decision === "PARTIALLY_APPROVED") {
      const amt = Number(approvedAmount);
      if (!approvedAmount || Number.isNaN(amt) || amt <= 0 || amt >= Number(selected.claimed_amount)) {
        setFormError("القبول الجزئي يتطلب مبلغًا معتمدًا أكبر من صفر وأقل من المبلغ المطالب به.");
        return;
      }
    }
    const decisionLabels: Record<string, string> = {
      APPROVED: "قبول كامل",
      PARTIALLY_APPROVED: "قبول جزئي",
      REJECTED: "رفض",
    };
    if (
      !window.confirm(
        `قرار مطالبة ${docNumber(selected)}: ${decisionLabels[decision] ?? decision}` +
          (decision === "PARTIALLY_APPROVED" ? ` بمبلغ ${fmtMoney(Number(approvedAmount) || 0)}` : "") +
          (decision === "REJECTED" ? " — المرفوض يرجع على حساب المريض" : " — يُثبت حصة التأمين") +
          "؟ القرار نهائي ولا يُعاد إلا بقرار جديد مسجّل.",
      )
    )
      return;
    await wrap(() =>
      medicalApi.claims.decide(selected.id, {
        decision,
        approved_amount: decision === "PARTIALLY_APPROVED" ? Number(approvedAmount) : undefined,
        decision_notes: decisionNotes || undefined,
      }),
    );
    setApprovedAmount("");
    setDecisionNotes("");
  };

  return (
    <div>
      <PageHeader title="مطالبات التأمين" subtitle="مطالبة واحدة لكل فاتورة — تُرسل ثم تُقرّر: قبول كامل / قبول جزئي / رفض، والمرفوض يرجع على حساب المريض" />

      {selected && (
        <Card title={`مطالبة ${docNumber(selected)} — ${selected.patient_name ?? ""}`}>
          <p className="muted">
            المبلغ المطالب به {fmtMoney(selected.claimed_amount)} — المبلغ المعتمد {fmtMoney(selected.approved_amount ?? 0)} — الحالة {" "}
            <StatusPill status={selected.status} labels={CLAIM_STATUS_AR} />
            {selected.submitted_date && ` — أُرسلت ${fmtDateDMY(selected.submitted_date)}`}
            {selected.decision_date && ` — قُررت ${fmtDateDMY(selected.decision_date)}`}
          </p>
          {selected.decision_notes && <p>ملاحظات القرار: {selected.decision_notes}</p>}
          {selected.status === "SUBMITTED" && canApprove && (
            <div className="form-grid">
              <label className="field">
                <span>القرار</span>
                <select value={decision} onChange={(e) => setDecision(e.target.value)}>
                  <option value="APPROVED">قبول كامل</option>
                  <option value="PARTIALLY_APPROVED">قبول جزئي</option>
                  <option value="REJECTED">رفض</option>
                </select>
              </label>
              {decision === "PARTIALLY_APPROVED" && (
                <label className="field">
                  <span>المبلغ المعتمد *</span>
                  <input type="number" step="0.01" min="0" value={approvedAmount} onChange={(e) => setApprovedAmount(e.target.value)} />
                </label>
              )}
              <label className="field">
                <span>ملاحظات القرار</span>
                <input value={decisionNotes} onChange={(e) => setDecisionNotes(e.target.value)} />
              </label>
              <div className="form-actions">
                <Button variant="primary" type="button" onClick={() => void submitDecision()} disabled={busy}>
                  {busy ? "جارٍ الحفظ…" : "حفظ القرار"}
                </Button>
              </div>
            </div>
          )}
          <ErrorBox message={formError} />
        </Card>
      )}

      <Card title="قائمة المطالبات">
        {claims.loading ? (
          <Loading />
        ) : claims.error ? (
          <ErrorBox message={claims.error} />
        ) : (claims.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد مطالبات بعد — تُنشأ من فاتورة زيارة لها حصة تأمين." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>رقم المطالبة</th>
                  <th>الفاتورة</th>
                  <th>المريض</th>
                  <th>المبلغ المطالب به</th>
                  <th>المبلغ المعتمد</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(claims.data ?? []).map((c) => (
                  <tr key={c.id}>
                    <td>{docNumber(c)}</td>
                    <td>{c.invoice_number || `#${c.invoice}`}</td>
                    <td>{c.patient_name ?? "—"}</td>
                    <td className="num">{fmtMoney(c.claimed_amount)}</td>
                    <td className="num">{c.approved_amount != null ? fmtMoney(c.approved_amount) : "—"}</td>
                    <td><StatusPill status={c.status} labels={CLAIM_STATUS_AR} /></td>
                    <td>
                      <Button variant="outline-primary" size="sm" type="button" onClick={() => setSelected(c)}>
                        التفاصيل
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
