// ضريبة الزكاة السعودية: وعاء من مكوّنات الميزانية قابلة للتعديل،
// اعتماد بقيد استحقاق ثم سداد من الخزينة. للشركات السعودية فقط.
import { useState, type FormEvent } from "react";
import { apiGet, apiPost, apiPostNoBody, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad } from "../../components/ui";

interface ZakatReturn {
  id: number;
  period_start: string;
  period_end: string;
  base: string;
  rate: string;
  amount: string;
  status: string;
  status_display: string;
}

interface TreasuryAccount { id: number; name: string }

const COMPONENTS: [string, string][] = [
  ["equity", "حقوق الملكية"],
  ["long_term_liabilities", "التزامات طويلة الأجل"],
  ["provisions", "المخصصات"],
  ["fixed_assets", "الأصول الثابتة (تُخصم)"],
  ["long_term_investments", "استثمارات طويلة الأجل (تُخصم)"],
  ["adjustments", "تسويات أخرى (+/-)"],
];

export function ZakatPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canManage = hasPerm("tax:manage");
  const companyId = companyIdOf(user);
  const [values, setValues] = useState<Record<string, string>>({ period_start: "", period_end: "" });
  const [treasury, setTreasury] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);

  const returns = useLoad<ZakatReturn[]>(async () => apiGet<ZakatReturn[]>(`/integrations/zakat-returns/?company=${companyId}`), [companyId, refreshKey]);
  const accounts = useLoad<TreasuryAccount[]>(async () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`), [companyId]);

  const act = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر التنفيذ");
    }
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    void act(async () => {
      await apiPost("/integrations/zakat-returns/", values);
      setValues({ period_start: "", period_end: "" });
    });
  };

  const fromBooks = () =>
    void act(async () => {
      const data = await apiGet<Record<string, string>>(
        `/integrations/zakat-returns/from-books/?company=${companyId}&as_of=${values.period_end}`,
      );
      setValues({ ...values, ...data });
    });

  if (returns.loading) return <Loading />;
  return (
    <>
      <PageHeader title="ضريبة الزكاة" subtitle="للشركات السعودية — الوعاء 2.5% من مكوّنات الميزانية القابلة للتعديل" />
      <ErrorBox message={error ?? returns.error} />
      {canManage && (
        <Card title="إقرار زكاة جديد">
          <form onSubmit={submit}>
            <div className="row g-3">
              <div className="col-md-3">
                <label className="form-label">بداية الفترة</label>
                <input className="form-control" type="date" required value={values.period_start}
                  onChange={(e) => setValues({ ...values, period_start: e.target.value })} />
              </div>
              <div className="col-md-3">
                <label className="form-label">نهاية الفترة</label>
                <input className="form-control" type="date" required value={values.period_end}
                  onChange={(e) => setValues({ ...values, period_end: e.target.value })} />
              </div>
              {COMPONENTS.map(([key, label]) => (
                <div className="col-md-3" key={key}>
                  <label className="form-label">{label}</label>
                  <input className="form-control" inputMode="decimal" value={values[key] ?? ""}
                    onChange={(e) => setValues({ ...values, [key]: e.target.value })} />
                </div>
              ))}
            </div>
            <button className="btn btn-primary mt-3" type="submit">إنشاء الإقرار</button>
            <button className="btn btn-outline-secondary mt-3 ms-2" type="button" disabled={!values.period_end} onClick={fromBooks}>
              ملء المكوّنات من الدفاتر
            </button>
          </form>
        </Card>
      )}
      <Card title="الإقرارات">
        {(returns.data ?? []).length === 0 ? (
          <p className="muted">لا إقرارات زكاة بعد.</p>
        ) : (
          <div className="table-wrap"><table className="table">
            <thead><tr><th>الفترة</th><th>الوعاء</th><th>النسبة</th><th>المستحق</th><th>الحالة</th>{canManage && <th>إجراءات</th>}</tr></thead>
            <tbody>
              {(returns.data ?? []).map((r) => (
                <tr key={r.id}>
                  <td>{r.period_start} ← {r.period_end}</td>
                  <td className="num">{fmtMoney(r.base)}</td><td>{r.rate}%</td><td className="num">{fmtMoney(r.amount)}</td>
                  <td><StatusBadge tone={r.status === "paid" ? "green" : r.status === "approved" ? "amber" : "grey"}>{r.status_display}</StatusBadge></td>
                  {canManage && (
                    <td className="row-actions">
                      {r.status === "draft" && (
                        <button className="btn btn-sm btn-outline-primary" onClick={() => void act(() => apiPostNoBody(`/integrations/zakat-returns/${r.id}/approve/`))}>اعتماد</button>
                      )}
                      {r.status === "approved" && (
                        <>
                          <select className="form-select form-select-sm d-inline-block w-auto" value={treasury} onChange={(e) => setTreasury(e.target.value)}>
                            <option value="">اختر الخزينة</option>
                            {(accounts.data ?? []).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
                          </select>
                          <button className="btn btn-sm btn-outline-success ms-1" disabled={!treasury}
                            onClick={() => {
                              const account = (accounts.data ?? []).find((a) => String(a.id) === treasury);
                              if (!window.confirm(
                                `سداد الزكاة عن الفترة ${r.period_start} ← ${r.period_end} بمبلغ ${fmtMoney(r.amount)} من ${account?.name ?? "الخزينة"}؟ سيُرحَّل قيد صرف من الخزينة، ولا يُردّ إلا بقيد عكسي.`,
                              )) return;
                              void act(() => apiPost(`/integrations/zakat-returns/${r.id}/pay/`, { treasury_account: Number(treasury) }));
                            }}>سداد</button>
                        </>
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table></div>
        )}
      </Card>
    </>
  );
}
