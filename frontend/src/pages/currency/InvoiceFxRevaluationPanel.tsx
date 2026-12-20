// إعادة تقييم عملة لكل فاتورة مفتوحة (ذمم 1100/2000) — تحل محل جزء
// الذمم في إعادة تقييم الحساب، التي أصبحت للخزينة/البنك فقط، فلا
// يُحسب الفرق مرتين. المنسّق يركّب هذا المكوّن في صفحة العملات.
import { useState } from "react";
import { apiGet, apiPost, fmtMoney } from "../../api";
import { Card, ErrorBox, StatusBadge } from "../../components/ui";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";

interface Detail {
  invoice_kind: string;
  invoice_id: number;
  invoice_number: string;
  partner_name: string;
  remaining_fc: string;
  carrying_base: string;
  target_base: string;
  cumulative_difference: string;
  difference: string;
}
interface Preview {
  currency: string;
  rate: string;
  as_of_date: string;
  details: Detail[];
  total_difference: string;
  invoices_with_difference: number;
}
interface Row {
  id: number;
  invoice_kind: string;
  invoice_number: string;
  as_of_date: string;
  difference: string;
  cumulative_difference: string;
  journal_number: string | null;
  status: string;
}

export function InvoiceFxRevaluationPanel({
  currencies,
  canManage,
}: {
  currencies: { code: string; name_ar: string }[];
  canManage: boolean;
}) {
  const [currency, setCurrency] = useState("");
  const [date, setDate] = useState(todayISO());
  const [preview, setPreview] = useState<Preview | null>(null);
  const [rows, setRows] = useState<Row[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر التنفيذ.");
    } finally {
      setBusy(false);
    }
  };

  const loadPreview = () =>
    run(async () => {
      setPreview(
        await apiGet<Preview>(`/currency/invoice-revaluation/?currency=${currency}&date=${date}`),
      );
    });

  const post = () =>
    run(async () => {
      // المعاينة أولًا (نقطة قراءة فقط): تُظهر أثر الترحيل قبل كتابة القيد.
      const fresh =
        preview && preview.currency === currency && preview.as_of_date === date
          ? preview
          : await apiGet<Preview>(`/currency/invoice-revaluation/?currency=${currency}&date=${date}`);
      setPreview(fresh);
      if (!fresh.invoices_with_difference) {
        setNote("لا فرق بهذا السعر — لم يُرحَّل شيء.");
        return;
      }
      if (
        !window.confirm(
          `ترحيل إعادة تقييم ${fresh.currency} بسعر ${fresh.rate} في ${fmtDateDMY(fresh.as_of_date)}: ` +
            `${fresh.invoices_with_difference} فاتورة بإجمالي فرق ${fmtMoney(fresh.total_difference)}؟ ` +
            "سيُرحَّل قيد لكل فاتورة بفرق (4710/5710).",
        )
      )
        return;
      const r = await apiPost<{ posted: number; preview: Preview }>("/currency/invoice-revaluation/", {
        currency,
        date,
      });
      setPreview(r.preview);
      setNote(r.posted ? `رُحّلت فروق ${r.posted} فاتورة.` : "لا فرق بهذا السعر — لم يُرحَّل شيء.");
      setRows(await apiGet<Row[]>("/currency/invoice-revaluations/"));
    });

  const loadRows = () =>
    run(async () => setRows(await apiGet<Row[]>("/currency/invoice-revaluations/")));

  const reverse = (id: number) =>
    run(async () => {
      const row = rows.find((r) => r.id === id);
      if (
        !window.confirm(
          `عكس إعادة تقييم ${row?.invoice_number ?? id} بتاريخ ${fmtDateDMY(row?.as_of_date)} ` +
            `بفرق ${fmtMoney(row?.difference ?? 0)}؟ سيُعكس قيد الفرق ولا يمكن التراجع عن العكس.`,
        )
      )
        return;
      await apiPost(`/currency/invoice-revaluations/${id}/reverse/`, {});
      setNote("عُكس صف إعادة التقييم.");
      setRows(await apiGet<Row[]>("/currency/invoice-revaluations/"));
    });

  return (
    <Card title="إعادة تقييم عملة لكل فاتورة مفتوحة">
      <p className="muted">
        الذمم المدينة/الدائنة تُعاد تقييمها فاتورةً فاتورة (فرقها على 4710/5710)؛
        إعادة تقييم الحساب أعلاه للخزينة/البنك فقط حتى لا يُحسب الفرق مرتين.
        إعادة التشغيل بالسعر نفسه لا ترحّل شيئًا.
      </p>
      <div className="form-grid">
        <label className="field">
          <span>العملة</span>
          <select value={currency} onChange={(e) => setCurrency(e.target.value)}>
            <option value="">اختر عملة…</option>
            {currencies.map((c) => (
              <option key={c.code} value={c.code}>{c.code} — {c.name_ar}</option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>بتاريخ</span>
          <DateInput value={date} onChange={setDate} />
        </label>
        <div className="form-actions">
          <Button plain className="btn" type="button" disabled={!currency || busy} onClick={loadPreview}>
            معاينة
          </Button>
          <Button variant="primary" type="button" disabled={!currency || !canManage || busy} onClick={post}>
            ترحيل فروق الفواتير
          </Button>
          <Button plain className="btn" type="button" disabled={busy} onClick={loadRows}>
            السجل
          </Button>
        </div>
      </div>
      {error && <ErrorBox message={error} />}
      {note && <div className="success-box">{note}</div>}
      {preview && (
        <>
          <p className="muted">
            السعر {preview.rate} في {fmtDateDMY(preview.as_of_date)} — {preview.invoices_with_difference} فاتورة بفرق.
          </p>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr><th>الفاتورة</th><th>الشريك</th><th>المتبقي أجنبي</th><th>الدفتري</th><th>المستهدف</th><th>التراكمي السابق</th><th>الفرق</th></tr>
              </thead>
              <tbody>
                {preview.details.map((d) => (
                  <tr key={`${d.invoice_kind}-${d.invoice_id}`}>
                    <td>{d.invoice_kind === "SALES" ? "بيع" : d.invoice_kind === "SHIPMENT" ? "شحنة" : "شراء"} {d.invoice_number}</td>
                    <td>{d.partner_name}</td>
                    <td className="num">{fmtMoney(d.remaining_fc)} {preview.currency}</td>
                    <td className="num">{fmtMoney(d.carrying_base)}</td>
                    <td className="num">{fmtMoney(d.target_base)}</td>
                    <td className="num">{fmtMoney(d.cumulative_difference)}</td>
                    <td className="num">{fmtMoney(d.difference)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      {rows.length > 0 && (
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th>الفاتورة</th><th>التاريخ</th><th>الفرق</th><th>التراكمي</th><th>القيد</th><th>الحالة</th><th>إجراءات</th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}>
                  <td>{r.invoice_kind === "SALES" ? "بيع" : r.invoice_kind === "SHIPMENT" ? "شحنة" : "شراء"} {r.invoice_number}</td>
                  <td className="nowrap">{fmtDateDMY(r.as_of_date)}</td><td className="num">{fmtMoney(r.difference)}</td>
                  <td className="num">{fmtMoney(r.cumulative_difference)}</td><td>{r.journal_number ?? "—"}</td>
                  <td>
                    <StatusBadge tone={r.status === "POSTED" ? "blue" : "grey"}>
                      {r.status === "POSTED" ? "مرحّلة" : "معكوسة"}
                    </StatusBadge>
                  </td>
                  <td>
                    {r.status === "POSTED" && (
                      <Button plain className="btn btn-ghost" type="button" disabled={!canManage || busy} onClick={() => reverse(r.id)}>
                        عكس
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
