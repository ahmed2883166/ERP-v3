// ضريبة الزكاة السعودية: وعاء من مكوّنات الميزانية قابلة للتعديل،
// اعتماد بقيد استحقاق ثم سداد من الخزينة. للشركات السعودية فقط.
import { useState, type FormEvent } from "react";
import { useBusyGuard } from "../../hooks/useBusyGuard";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { apiGet, apiPost, apiPostNoBody, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad, CreateLink } from "../../components/ui";
import { DateInput } from "../../components/DateInput";
import { fmtDateDMY } from "../../dates";
import { Button } from "../../components/Button";
import { TableEmpty } from "../../components/TableEmpty";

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
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/integrations/zakat/new"));
  const navigate = useNavigate();
  const companyId = companyIdOf(user);
  const [values, setValues] = useState<Record<string, string>>({ period_start: "", period_end: "" });
  const [treasury, setTreasury] = useState("");
  const [error, setError] = useState<string | null>(null);
  // بند ٦٦: ضغطتان كانتا تُنشئان إقرارين.
  const { busy, guard } = useBusyGuard();
  const [refreshKey, setRefreshKey] = useState(0);

  const returns = useLoad<ZakatReturn[]>(async () => apiGet<ZakatReturn[]>(`/integrations/zakat-returns/?company=${companyId}`), [companyId, refreshKey]);
  const accounts = useLoad<TreasuryAccount[]>(async () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`), [companyId]);

  const act = async (fn: () => Promise<unknown>) => {
    // بند ٦٦: حارس انشغال — ضغطتان كانتا تُنشئان إقرارين.
    await guard(async () => {
      setError(null);
      try {
        await fn();
        setRefreshKey((k) => k + 1);
      } catch (err) {
        setError(err instanceof Error ? err.message : "تعذّر التنفيذ");
      }
    });
  };

  // مكوّنات الإقرار أرقام Decimal في الخادم: القيمة الممسوحة ("") كانت
  // تُرسل كما هي فيرفضها، فنحوّلها رقمًا ونحذف الفارغ.
  const componentsPayload = (): Record<string, unknown> => {
    const body: Record<string, unknown> = {
      period_start: values.period_start,
      period_end: values.period_end,
    };
    for (const [key] of COMPONENTS) {
      const raw = (values[key] ?? "").trim();
      if (raw === "") continue;
      body[key] = Number(raw);
    }
    return body;
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    void act(async () => {
      await apiPost("/integrations/zakat-returns/", componentsPayload());
      setValues({ period_start: "", period_end: "" });
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/integrations/zakat");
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
      <PageHeader
        title={isNew ? "إقرار زكاة جديد" : "ضريبة الزكاة"}
        subtitle={isNew ? "حدّد الفترة والمكوّنات — الإقرار يُعتمد بعد الحفظ" : "للشركات السعودية — الوعاء 2.5% من مكوّنات الميزانية القابلة للتعديل"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/integrations/zakat">← رجوع للقائمة</Link>
        </div>
      )}
      <ErrorBox message={error ?? returns.error} />
      {isNew && canManage && (
        <Card title="بيانات الإقرار">
          <form onSubmit={submit}>
            <div className="row g-3">
              <div className="col-md-3">
                <label className="form-label">بداية الفترة</label>
                <DateInput value={values.period_start} onChange={(v) => setValues({ ...values, period_start: v })} required />
              </div>
              <div className="col-md-3">
                <label className="form-label">نهاية الفترة</label>
                <DateInput value={values.period_end} onChange={(v) => setValues({ ...values, period_end: v })} required />
              </div>
              {COMPONENTS.map(([key, label]) => (
                <div className="col-md-3" key={key}>
                  <label className="form-label">{label}</label>
                  <input className="form-control" inputMode="decimal" value={values[key] ?? ""}
                    onChange={(e) => setValues({ ...values, [key]: e.target.value })} />
                </div>
              ))}
            </div>
            <button className="btn btn-primary mt-3" type="submit" disabled={busy}>
              {busy ? "جارٍ الإنشاء…" : "إنشاء الإقرار"}
            </button>
            <Button variant="outline-secondary" className="mt-3 ms-2" type="button" disabled={!values.period_end} onClick={fromBooks}>
              ملء المكوّنات من الدفاتر
            </Button>
          </form>
        </Card>
      )}
{!isNew && (
        <>
      <Card title="الإقرارات">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/integrations/zakat/new">+ إقرار زكاة</CreateLink>
        </div>
        {(returns.data ?? []).length === 0 ? (
          <p className="muted">لا إقرارات زكاة بعد.</p>
        ) : (
          <div className="table-wrap"><table className="table">
            <thead><tr><th>الفترة</th><th>الوعاء</th><th>النسبة</th><th>المستحق</th><th>الحالة</th>{canManage && <th>إجراءات</th>}</tr></thead>
            <tbody>
              {(returns.data ?? []).length === 0 && (
                <TableEmpty colSpan={6} text="لا توجد بيانات بعد." />
              )}
              {(returns.data ?? []).map((r) => (
                <tr key={r.id}>
                  <td className="nowrap">{fmtDateDMY(r.period_start)} ← {fmtDateDMY(r.period_end)}</td>
                  <td className="num">{fmtMoney(r.base)}</td><td className="num">{r.rate}%</td><td className="num">{fmtMoney(r.amount)}</td>
                  <td><StatusBadge tone={r.status === "paid" ? "green" : r.status === "approved" ? "amber" : "grey"}>{r.status_display}</StatusBadge></td>
                  {canManage && (
                    <td className="row-actions">
                      {r.status === "draft" && (
                        <button type="button" className="btn btn-sm btn-outline-primary" onClick={() => {
                          if (!window.confirm(`اعتماد إقرار الزكاة عن الفترة ${fmtDateDMY(r.period_start)} ← ${fmtDateDMY(r.period_end)} بمبلغ ${fmtMoney(r.amount)}؟`)) return;
                          void act(() => apiPostNoBody(`/integrations/zakat-returns/${r.id}/approve/`));
                        }}>اعتماد</button>
                      )}
                      {r.status === "approved" && (
                        <>
                          <select className="form-select form-select-sm d-inline-block w-auto" value={treasury} onChange={(e) => setTreasury(e.target.value)}>
                            <option value="">اختر الخزينة</option>
                            {(accounts.data ?? []).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
                          </select>
                          <Button variant="primary" size="sm" className="btn-outline-success ms-1" type="button" disabled={!treasury} onClick={() => {
                              const account = (accounts.data ?? []).find((a) => String(a.id) === treasury);
                              if (!window.confirm(
                                `سداد الزكاة عن الفترة ${fmtDateDMY(r.period_start)} ← ${fmtDateDMY(r.period_end)} بمبلغ ${fmtMoney(r.amount)} من ${account?.name ?? "الخزينة"}؟ سيُرحَّل قيد صرف من الخزينة، ولا يُردّ إلا بقيد عكسي.`,
                              )) return;
                              void act(() => apiPost(`/integrations/zakat-returns/${r.id}/pay/`, { treasury_account: Number(treasury) }));
                            }}>سداد</Button>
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
      )}
    </>
  );
}
