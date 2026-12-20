import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  hrApi,
  type PayrollCycle,
  type PayrollLiabilitySettlement,
  type EntityDues,
  type TreasuryAccount,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

function today(): string {
  return todayISO();
}

export default function SettlementsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canPost = hasPerm("hr:post");
  const canReverse = hasPerm("hr:reverse");
  const companyId = companyIdOf(user);
  // شاشتان: الرصيد والسجل، وإنشاء التسوية في مسار مستقل.
  const isNew = Boolean(useMatch("/hr/settlements/new"));
  const navigate = useNavigate();

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [acting, setActing] = useState<number | null>(null);

  // نوع الالتزام: صافي الموظفين (2200) أو مستحق الجهة (2110/2210).
  const [liability, setLiability] = useState<"net" | "tax" | "insurance">("net");
  const [cycle, setCycle] = useState("");
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [amount, setAmount] = useState("");
  const [settlementDate, setSettlementDate] = useState(today());
  const [description, setDescription] = useState("");
  // سداد التأمينات يُنسب لجهة وشهر: ٢٢١٠ لا يُقفل بلا الشهرين (حراسة
  // hr.insurance_payments ترفض الصرف بدونهما).
  const [insuranceAuthority, setInsuranceAuthority] = useState("");
  const [insurancePeriod, setInsurancePeriod] = useState("");

  const balance = useLoad(() => hrApi.settlements.availableBalance());
  const entityDues = useLoad<EntityDues>(() => hrApi.settlements.entityDues());
  const settlements = useLoad<PayrollLiabilitySettlement[]>(
    () => hrApi.settlements.list(companyId ?? 0),
    [companyId],
  );
  const cycles = useLoad<PayrollCycle[]>(
    () => hrApi.cycles.list(companyId ?? 0),
    [companyId],
  );
  const treasuryAccounts = useLoad<TreasuryAccount[]>(
    () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
    [companyId],
  );

  const refresh = async () => {
    settlements.setData(await hrApi.settlements.list(companyId ?? 0));
    balance.setData(await hrApi.settlements.availableBalance());
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (liability === "insurance" && (!insuranceAuthority.trim() || !insurancePeriod.trim())) {
      setFormError("سداد التأمينات يحتاج الجهة والشهر (YYYY-MM) — بدونهما لا يُقفل مستحق ٢٢١٠.");
      return;
    }
    setFormError(null);
    setSaving(true);
    try {
      await hrApi.settlements.create({
        liability,
        cycle: liability === "net" && cycle ? Number(cycle) : null,
        treasury_account: Number(treasuryAccount),
        amount: Number(amount),
        settlement_date: settlementDate,
        description: description || "",
        ...(liability === "insurance"
          ? {
              insurance_authority: insuranceAuthority.trim(),
              insurance_period: insurancePeriod.trim(),
            }
          : {}),
      });
      setCycle("");
      setLiability("net");
      setInsuranceAuthority("");
      setInsurancePeriod("");
      setAmount("");
      setDescription("");
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للسجل.
      navigate("/hr/settlements");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ التسوية");
    } finally {
      setSaving(false);
    }
  };

  const reverse = async (s: PayrollLiabilitySettlement) => {
    if (!window.confirm(`عكس تسوية ${fmtMoney(s.amount)} بتاريخ ${fmtDateDMY(s.settlement_date)}؟`)) return;
    setActing(s.id);
    setFormError(null);
    try {
      await hrApi.settlements.reverse(s.id);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر عكس التسوية");
    } finally {
      setActing(null);
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "تسوية التزامات جديدة" : "تسويات الالتزامات"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للسجل تلقائيًا" : "سداد مستحقات المرتبات من الخزينة وعكس التسويات"}
      />

      {!isNew && (
      <Card title="الرصيد المتاح للتسوية">
        {balance.loading ? (
          <Loading />
        ) : balance.error ? (
          <ErrorBox message={balance.error} />
        ) : (
          <p className="big-amount">{fmtMoney(balance.data?.available_balance ?? 0)}</p>
        )}
        <p className="muted small">إجمالي التزامات المرتبات المرحّلة وغير المسددة بعد.</p>
        {!entityDues.loading && !entityDues.error && entityDues.data && (
          <div className="table-wrap" style={{ marginTop: "0.75rem" }}>
            <table className="table">
              <thead>
                <tr>
                  <th>مستحق الجهة</th>
                  <th>الحساب</th>
                  <th>المستحق</th>
                </tr>
              </thead>
              <tbody>
                {(["tax", "insurance"] as const).map((key) => {
                  const row = entityDues.data?.[key];
                  if (!row) return null;
                  return (
                    <tr key={key}>
                      <td>{row.label_ar}</td>
                      <td>{row.account_code}</td>
                      <td className="num">{fmtMoney(row.due)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            <p className="muted small">
              مستحق الجهة يُسدَّد من شاشة «تسوية جديدة» باختيار نوع الالتزام، وبسقف المستحق المعروض هنا.
            </p>
          </div>
        )}
      </Card>
      )}

      {isNew && canPost && (
        <Card title="بيانات التسوية">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>نوع الالتزام *</span>
              <select value={liability} onChange={(e) => setLiability(e.target.value as "net" | "tax" | "insurance")}>
                <option value="net">صافي الموظفين (2200)</option>
                <option value="tax">ضريبة كسب العمل للجهة (2110)</option>
                <option value="insurance">التأمينات الاجتماعية للجهة (2210)</option>
              </select>
              {liability !== "net" && entityDues.data && (
                <span className="muted small">
                  المستحق الحالي: {fmtMoney(entityDues.data[liability].due)} — لا يُقبل أكثر منه.
                </span>
              )}
            </label>
            {liability === "insurance" && (
              <>
                <label className="field">
                  <span>جهة التأمينات *</span>
                  <input
                    value={insuranceAuthority}
                    onChange={(e) => setInsuranceAuthority(e.target.value)}
                    placeholder="الهيئة القومية للتأمين الاجتماعي"
                  />
                </label>
                <label className="field">
                  <span>شهر التأمينات * (YYYY-MM)</span>
                  <input
                    value={insurancePeriod}
                    onChange={(e) => setInsurancePeriod(e.target.value)}
                    placeholder="2026-11"
                  />
                </label>
                <p className="muted small" style={{ gridColumn: "1 / -1" }}>
                  سداد التأمينات بقفل شهرًا محددًا للجهة (لا «كل المستحق»)، ولا يُقبل أكثر من
                  اشتراكات ذلك الشهر المرحّلة.
                </p>
              </>
            )}
            <label className="field">
              <span>الدورة (اختياري)</span>
              <select
                value={liability === "net" ? cycle : ""}
                onChange={(e) => setCycle(e.target.value)}
                disabled={liability !== "net"}
              >
                <option value="">— بدون دورة محددة —</option>
                {(cycles.data ?? []).map((c) => (
                  <option key={c.id} value={String(c.id)}>
                    {c.period_start} — {c.period_end} ({c.status})
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>حساب الخزينة *</span>
              <select value={treasuryAccount} onChange={(e) => setTreasuryAccount(e.target.value)} required>
                <option value="">— اختر حساب الخزينة —</option>
                {(treasuryAccounts.data ?? []).map((a) => (
                  <option key={a.id} value={String(a.id)}>
                    {a.name} ({a.kind}) — الرصيد {fmtMoney(a.current_balance)}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>المبلغ *</span>
              <input type="number" step="0.01" min="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} required />
            </label>
            <label className="field">
              <span>تاريخ التسوية *</span>
              <DateInput value={settlementDate} onChange={(v) => setSettlementDate(v)} required />
            </label>
            <label className="field">
              <span>البيان</span>
              <input value={description} onChange={(e) => setDescription(e.target.value)} />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "تسجيل التسوية"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/hr/settlements">رجوع للسجل</Link>
            </div>
          </form>
          <ErrorBox message={formError} />
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="التسويات">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/hr/settlements/new">+ تسوية جديدة</CreateLink>
        </div>
        {settlements.loading ? (
          <Loading />
        ) : settlements.error ? (
          <ErrorBox message={settlements.error} />
        ) : (settlements.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد تسويات بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>التاريخ</th>
                  <th className="num">المبلغ</th>
                  <th>الدورة</th>
                  <th>البيان</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(settlements.data ?? []).map((s) => (
                  <tr key={s.id}>
                    <td className="nowrap">{fmtDateDMY(s.settlement_date)}</td>
                    <td className="num">{fmtMoney(s.amount)}</td>
                    <td>{s.cycle ?? "—"}</td>
                    <td>{s.description ?? "—"}</td>
                    <td>{s.status === "reversed" ? "معكوسة" : s.status === "posted" ? "مرحّلة" : s.status ?? "—"}</td>
                    <td>
                      {canReverse && s.status === "posted" && (
                        <Button variant="outline-danger" size="sm" type="button" disabled={acting === s.id} onClick={() => void reverse(s)}
                        >
                          عكس التسوية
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
        </>
      )}
    </div>
  );
}
