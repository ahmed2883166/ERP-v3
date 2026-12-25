// جدول أقساط مصروف مستحق: مجموع الأقساط = إجمالي الاستحقاق،
// والدفعات تُوزَّع على الأقدم استحقاقًا أولًا. المنسّق يركّب هذا
// المكوّن في صفحة المصروفات المستحقة.
import { useEffect, useState } from "react";
import { apiGet, apiPost, fmtMoney } from "../../api";
import { Card, ErrorBox } from "../../components/ui";
import { DateInput } from "../../components/DateInput";
import { fmtDateDMY } from "../../dates";
import { Button } from "../../components/Button";

interface Installment {
  id: number;
  sequence: number;
  due_date: string;
  amount: string;
  paid_amount: string;
  remaining_balance: string;
  status: string;
  overdue: boolean;
}
interface Schedule {
  amount: string;
  paid_amount: string;
  remaining_balance: string;
  installments: Installment[];
}

const STATUS: Record<string, string> = {
  OPEN: "مفتوح",
  PARTIALLY_PAID: "مسدد جزئيًا",
  PAID: "مسدد",
  REVERSED: "ملغي مع الاستحقاق",
};

export function AccrualInstallmentsPanel({
  accrualId,
  totalAmount,
  canEdit,
  onDone,
}: {
  accrualId: number;
  totalAmount: string;
  canEdit: boolean;
  onDone?: () => void;
}) {
  const [schedule, setSchedule] = useState<Schedule | null>(null);
  const [draft, setDraft] = useState<{ due_date: string; amount: string }[]>([
    { due_date: "", amount: "" },
  ]);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const url = `/accruals/accruals/${accrualId}/installments/`;

  useEffect(() => {
    let alive = true;
    apiGet<Schedule>(url)
      .then((s) => alive && setSchedule(s))
      .catch((e) => alive && setError(e instanceof Error ? e.message : "تعذّر التحميل."));
    return () => {
      alive = false;
    };
  }, [url]);

  const draftTotal = draft.reduce((sum, r) => sum + (parseFloat(r.amount) || 0), 0);

  const save = async () => {
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      const s = await apiPost<Schedule>(url, { installments: draft });
      setSchedule(s);
      setNote("حُفظ جدول الأقساط.");
      onDone?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر حفظ الجدول.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card title="جدول أقساط الاستحقاق">
      {error && <ErrorBox message={error} />}
      {note && <div className="success-box">{note}</div>}
      {schedule && schedule.installments.length > 0 ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr><th>القسط</th><th>الاستحقاق</th><th>المبلغ</th><th>المدفوع</th><th>المتبقي</th><th>الحالة</th></tr>
            </thead>
            <tbody>
              {schedule.installments.map((i) => (
                <tr key={i.id}>
                  <td>{i.sequence}</td>
                  <td className="nowrap">{fmtDateDMY(i.due_date)}{i.overdue ? " (متأخر)" : ""}</td>
                  <td className="num">{fmtMoney(i.amount)}</td>
                  <td className="num">{fmtMoney(i.paid_amount)}</td>
                  <td className="num">{fmtMoney(i.remaining_balance)}</td>
                  <td>{STATUS[i.status] ?? i.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="muted">لا جدول أقساط بعد — مجموع الأقساط يجب أن يساوي {fmtMoney(totalAmount)}.</p>
      )}
      {canEdit && (
        <>
          {draft.map((row, idx) => (
            <div className="form-grid" key={idx}>
              <label className="field">
                <span>تاريخ استحقاق القسط {idx + 1}</span>
                <DateInput
                  value={row.due_date}
                  onChange={(v) =>
                    setDraft(draft.map((r, i) => (i === idx ? { ...r, due_date: v } : r)))
                  }
                />
              </label>
              <label className="field">
                <span>المبلغ</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={row.amount}
                  onChange={(e) =>
                    setDraft(draft.map((r, i) => (i === idx ? { ...r, amount: e.target.value } : r)))
                  }
                />
              </label>
            </div>
          ))}
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => setDraft([...draft, { due_date: "", amount: "" }])}>
              إضافة قسط
            </Button>
            <Button variant="primary" type="button" disabled={busy} onClick={save}>
              حفظ الجدول (المجموع {fmtMoney(draftTotal)} من {fmtMoney(totalAmount)})
            </Button>
          </div>
        </>
      )}
    </Card>
  );
}
