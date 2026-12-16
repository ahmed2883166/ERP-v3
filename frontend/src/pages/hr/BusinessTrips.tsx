import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { apiGet, apiPost, companyIdOf, fmtMoney, type Currency, type Employee, type TreasuryAccount } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { DateInput } from "../../components/DateInput";
import { fmtDateDMY } from "../../dates";
import { Button } from "../../components/Button";
import { TableEmpty } from "../../components/TableEmpty";

// مهمات العمل: بدل يومي بعملة وسعر صرف، سلفة، تسوية ورد/صرف الفرق (فجوة HR 9).

interface Trip {
  id: number; employee_name: string; destination: string; start_date: string; end_date: string;
  days: number; daily_allowance: string; currency_code: string; exchange_rate: string;
  allowance_total: string; allowance_total_base: string; advance_amount: string; status: string;
  actual_amount: string | null; actual_amount_base: string | null; difference_amount: string | null;
}

const STATUS: Record<string, string> = {
  draft: "مسودة", advance_paid: "صُرفت السلفة", settled: "سُوّيت — الفرق بانتظار الرد/الصرف",
  closed: "مقفلة", cancelled: "ملغاة",
};

export default function BusinessTripsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/hr/business-trips/new"));
  const navigate = useNavigate();
  const canCreate = hasPerm("hr:create");
  const canPost = hasPerm("hr:post");
  const canReverse = hasPerm("hr:reverse");
  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const trips = useLoad<Trip[]>(() => apiGet(`/hr/business-trips/?company=${companyId}`), [companyId, reloadKey]);
  const employees = useLoad<Employee[]>(() => apiGet(`/hr/employees/?company=${companyId}`), [companyId]);
  const currencies = useLoad<Currency[]>(() => apiGet("/core/currencies/"));
  const treasury = useLoad<TreasuryAccount[]>(() => apiGet(`/treasury/accounts/?company=${companyId}`), [companyId]);

  const [employee, setEmployee] = useState("");
  const [destination, setDestination] = useState("");
  const [purpose, setPurpose] = useState("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [dailyAllowance, setDailyAllowance] = useState("");
  const [currency, setCurrency] = useState("");
  const [exchangeRate, setExchangeRate] = useState("1");
  const [advance, setAdvance] = useState("0");
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [actualByTrip, setActualByTrip] = useState<Record<number, string>>({});

  const run = async (fn: () => Promise<unknown>) => {
    setError(null); setBusy(true);
    try { await fn(); setReloadKey((k) => k + 1); }
    catch (err) { setError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء"); }
    finally { setBusy(false); }
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      await apiPost("/hr/business-trips/", {
        employee: Number(employee), destination, purpose, start_date: startDate, end_date: endDate,
        daily_allowance: Number(dailyAllowance), currency: Number(currency),
        exchange_rate: Number(exchangeRate), advance_amount: Number(advance),
      });
      setDestination(""); setPurpose(""); setDailyAllowance(""); setAdvance("0");
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/hr/business-trips");
    });
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "مهمة جديدة" : "مهمات العمل"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "بدل يومي بعملة المهمة وسعر صرفها، سلفة من الخزينة على عهدة الموظف، ثم تسوية الفعلي ورد/صرف الفرق"}
      />
      <ErrorBox message={error} />
      {isNew && canCreate && (
        <Card title="بيانات المهمة">
          <form className="form-grid" onSubmit={submit}>
            <label className="field"><span>الموظف *</span>
              <select value={employee} onChange={(e) => setEmployee(e.target.value)} required>
                <option value="">— اختر الموظف —</option>
                {(employees.data ?? []).map((emp) => <option key={emp.id} value={String(emp.id)}>{emp.full_name_ar} ({emp.code})</option>)}
              </select></label>
            <label className="field"><span>الوجهة *</span><input value={destination} onChange={(e) => setDestination(e.target.value)} required /></label>
            <label className="field"><span>الغرض</span><input value={purpose} onChange={(e) => setPurpose(e.target.value)} /></label>
            <label className="field"><span>من *</span><DateInput value={startDate} onChange={(v) => setStartDate(v)} required /></label>
            <label className="field"><span>إلى *</span><DateInput value={endDate} onChange={(v) => setEndDate(v)} required /></label>
            <label className="field"><span>البدل اليومي (بعملة المهمة) *</span><input type="number" step="0.01" min="0" value={dailyAllowance} onChange={(e) => setDailyAllowance(e.target.value)} required /></label>
            <label className="field"><span>عملة المهمة *</span>
              <select value={currency} onChange={(e) => setCurrency(e.target.value)} required>
                <option value="">— اختر العملة —</option>
                {(currencies.data ?? []).map((c) => <option key={c.id} value={String(c.id)}>{c.code} — {c.name_ar ?? c.name ?? ""}</option>)}
              </select></label>
            <label className="field"><span>سعر الصرف (أساسي لكل وحدة) *</span><input type="number" step="0.000001" min="0" value={exchangeRate} onChange={(e) => setExchangeRate(e.target.value)} required /></label>
            <label className="field"><span>السلفة (بالعملة الأساسية)</span><input type="number" step="0.01" min="0" value={advance} onChange={(e) => setAdvance(e.target.value)} /></label>
            <div className="form-actions"><button className="btn btn-primary" type="submit" disabled={busy}>إنشاء المهمة</button><Link className="btn btn-outline-secondary" to="/hr/business-trips">رجوع للقائمة</Link></div>
          </form>
        </Card>
      )}
      {!isNew && (
        <>
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/hr/business-trips/new">+ جديد</CreateLink>
        </div>
        <div className="form-grid" style={{ maxWidth: "24rem", marginBottom: "0.75rem" }}>
          <label className="field">
            <span>حساب الخزينة (للسلفة ورد/صرف الفرق)</span>
            <select value={treasuryAccount} onChange={(e) => setTreasuryAccount(e.target.value)}>
              <option value="">— اختر حساب الخزينة —</option>
              {(treasury.data ?? []).map((t) => <option key={t.id} value={String(t.id)}>{t.name}</option>)}
            </select>
          </label>
        </div>
        {trips.loading ? <Loading /> : trips.error ? <ErrorBox message={trips.error} /> : (
          <div className="table-wrap"><table className="table dense">
            <thead><tr><th>الموظف</th><th style={{ maxWidth: "4.6rem" }}>الوجهة</th><th style={{ minWidth: "11rem" }}>الفترة</th><th>البدل المستحق</th><th>السلفة</th><th>الفعلي</th><th>الفرق</th><th>الحالة</th><th>إجراءات</th></tr></thead>
            <tbody>
              {(trips.data ?? []).length === 0 && (
                <tr>
                  <TableEmpty colSpan={9} text="لا توجد بيانات بعد." />
                </tr>
              )}
              {(trips.data ?? []).map((t) => (
                <tr key={t.id}>
                  <td>{t.employee_name}</td><td style={{ maxWidth: "4.6rem" }}>{t.destination}</td>
                  <td className="nowrap"><span className="nowrap">{fmtDateDMY(t.start_date)}</span> ← <span className="nowrap">{fmtDateDMY(t.end_date)}</span> <span className="nowrap">({t.days} يوم)</span></td>
                  <td>{Number(t.exchange_rate) === 1
                    ? <span className="nowrap">{fmtMoney(t.allowance_total)} {t.currency_code}</span>
                    : <><span className="nowrap">{fmtMoney(t.allowance_total)} {t.currency_code}</span>{" = "}{fmtMoney(t.allowance_total_base)}</>}</td>
                  <td className="num">{fmtMoney(t.advance_amount)}</td>
                  <td className="num">{t.actual_amount_base ? fmtMoney(t.actual_amount_base) : "—"}</td>
                  <td className="num">{t.difference_amount ? fmtMoney(t.difference_amount) : "—"}</td>
                  <td>{STATUS[t.status] ?? t.status}</td>
                  <td>
                    {t.status === "draft" && Number(t.advance_amount) > 0 && canPost && (
                      <Button variant="primary" size="sm" type="button" disabled={busy || !treasuryAccount} onClick={() => {
                          const account = (treasury.data ?? []).find((x) => String(x.id) === treasuryAccount);
                          if (
                            !window.confirm(
                              `صرف سلفة مهمة ${t.employee_name} — ${t.destination} بمبلغ ${fmtMoney(t.advance_amount)}` +
                                ` من ${account?.name ?? "الخزينة"}؟ سيُرحَّل صرف من الخزينة على عهدة الموظف.`,
                            )
                          )
                            return;
                          void run(() => apiPost(`/hr/business-trips/${t.id}/pay-advance/`, { treasury_account: Number(treasuryAccount) }));
                        }}>
                        صرف السلفة
                      </Button>
                    )}{" "}
                    {(t.status === "draft" || t.status === "advance_paid") && canPost && (
                      <>
                        <input type="number" step="0.01" min="0" placeholder={`الفعلي (${t.currency_code})`}
                          value={actualByTrip[t.id] ?? ""} style={{ width: 130 }}
                          onChange={(e) => setActualByTrip({ ...actualByTrip, [t.id]: e.target.value })} />{" "}
                        <Button variant="primary" size="sm" type="button" disabled={busy} onClick={() => {
                            const raw = actualByTrip[t.id];
                            const actual = raw === undefined || raw === "" ? null : Number(raw);
                            if (
                              !window.confirm(
                                `تسوية مهمة ${t.employee_name} — ${t.destination} بالفعلي ` +
                                  (actual === null
                                    ? `${fmtMoney(t.allowance_total)} ${t.currency_code} (إجمالي البدل المستحق)`
                                    : `${fmtMoney(actual)} ${t.currency_code}`) +
                                  "؟ تُقفل بها مرحلة السلفة ويُحسب الفرق على عهدة الموظف.",
                              )
                            )
                              return;
                            void run(() => apiPost(`/hr/business-trips/${t.id}/settle/`, {
                              actual_amount: actual,
                            }));
                          }}>
                          تسوية
                        </Button>
                      </>
                    )}{" "}
                    {t.status === "settled" && canPost && (
                      <Button variant="primary" size="sm" type="button" disabled={busy || !treasuryAccount} onClick={() => {
                          const account = (treasury.data ?? []).find((x) => String(x.id) === treasuryAccount);
                          const diff = Number(t.difference_amount);
                          if (
                            !window.confirm(
                              (diff > 0
                                ? `صرف فرق مهمة ${t.employee_name} بمبلغ ${fmtMoney(Math.abs(diff))} له من ${account?.name ?? "الخزينة"}`
                                : `استلام رد فرق مهمة ${t.employee_name} بمبلغ ${fmtMoney(Math.abs(diff))} إلى ${account?.name ?? "الخزينة"}`) +
                                "؟ سيُرحَّل حركة خزينة نهائية.",
                            )
                          )
                            return;
                          void run(() => apiPost(`/hr/business-trips/${t.id}/settle-difference/`, { treasury_account: Number(treasuryAccount) }));
                        }}>
                        {Number(t.difference_amount) > 0 ? "صرف الفرق للموظف" : "استلام رد الفرق"}
                      </Button>
                    )}{" "}
                    {(t.status === "settled" || t.status === "advance_paid") && canReverse && (
                      <Button variant="primary" size="sm" type="button" disabled={busy} onClick={() => { if (window.confirm("عكس آخر مرحلة من المهمة؟")) void run(() => apiPost(`/hr/business-trips/${t.id}/reverse/`, {})); }}>
                        عكس
                      </Button>
                    )}{" "}
                    {t.status === "draft" && canCreate && (
                      <button type="button" className="btn btn-sm" disabled={busy}
                        onClick={() => void run(() => apiPost(`/hr/business-trips/${t.id}/cancel/`, {}))}>إلغاء</button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table></div>
        )}
        <p className="muted small">التسوية بلا مبلغ فعلي تعتمد إجمالي البدل المستحق. الفرق الموجب مستحق للموظف على حساب المستحقات، والسالب يبقى بعهدته حتى يرده.</p>
      </Card>
        </>
      )}
    </div>
  );
}
