import { useEffect, useRef, useState, type FormEvent } from "react";
import { apiGet, companyIdOf, fmtMoney, type TrialBalance } from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, Loading, PageHeader } from "../components/ui";

/** تاريخ محلي بصيغة YYYY-MM-DD (بلا إزاحة منطقة زمنية من toISOString). */
function isoDate(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

export default function TrialBalancePage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  // الافتراضي: الشهر الحالي (من أوله حتى اليوم) ويُعرض الميزان فور الفتح.
  const [dateFrom, setDateFrom] = useState(() => {
    const now = new Date();
    return isoDate(new Date(now.getFullYear(), now.getMonth(), 1));
  });
  const [dateTo, setDateTo] = useState(() => isoDate(new Date()));
  const [data, setData] = useState<TrialBalance | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const autoRan = useRef(false);

  const load = async (e?: FormEvent) => {
    e?.preventDefault();
    if (!companyId) return;
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams({ company: String(companyId) });
      if (dateFrom) params.set("date_from", dateFrom);
      if (dateTo) params.set("date_to", dateTo);
      const tb = await apiGet<TrialBalance>(`/accounting/trial-balance/?${params.toString()}`);
      setData(tb);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تحميل ميزان المراجعة");
    } finally {
      setLoading(false);
    }
  };

  // تشغيل تلقائي مرة واحدة عند توفر الشركة (لا يتكرر مع إعادة التصيير).
  useEffect(() => {
    if (!companyId || autoRan.current) return;
    autoRan.current = true;
    void load();
    // load تقرأ التواريخ الافتراضية الحالية؛ التشغيل مرة واحدة مقصود.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [companyId]);

  return (
    <div>
      <PageHeader title="ميزان المراجعة" subtitle="أرصدة الحسابات في فترة محددة" />
      <Card title="الفترة">
        <form className="form-grid" onSubmit={(e) => void load(e)}>
          <label className="field">
            <span>من تاريخ</span>
            <input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
          </label>
          <label className="field">
            <span>إلى تاريخ</span>
            <input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
          </label>
          <div className="form-actions">
            <button className="btn btn-primary" type="submit" disabled={loading}>
              {loading ? "جارٍ التحميل…" : "عرض الميزان"}
            </button>
          </div>
        </form>
        <ErrorBox message={error} />
      </Card>

      {loading ? (
        <Loading />
      ) : data ? (
        <Card title="النتيجة">
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الحساب</th>
                  <th>الكود</th>
                  <th>النوع</th>
                  <th>مدين</th>
                  <th>دائن</th>
                  <th>الرصيد</th>
                </tr>
              </thead>
              <tbody>
                {data.rows.map((r, i) => (
                  <tr key={`${r.code ?? r.account}-${i}`}>
                    <td>{r.account}</td>
                    <td>{r.code ?? "—"}</td>
                    <td>{r.kind ?? "—"}</td>
                    <td>{fmtMoney(r.debit)}</td>
                    <td>{fmtMoney(r.credit)}</td>
                    <td>{fmtMoney(r.balance)}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr>
                  <td colSpan={3}>
                    <strong>الإجمالي</strong>
                  </td>
                  <td>
                    <strong>{fmtMoney(data.totals.debit)}</strong>
                  </td>
                  <td>
                    <strong>{fmtMoney(data.totals.credit)}</strong>
                  </td>
                  <td>
                    <strong>{fmtMoney(data.totals.debit - data.totals.credit)}</strong>
                  </td>
                </tr>
              </tfoot>
            </table>
          </div>
          {data.rows.length === 0 && <p className="muted">لا توجد أرصدة في هذه الفترة.</p>}
        </Card>
      ) : (
        <p className="muted">اختر الفترة ثم اضغط «عرض الميزان».</p>
      )}
    </div>
  );
}
