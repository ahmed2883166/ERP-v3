import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  hrApi,
  type PayrollCycle,
  type PayrollLiabilitySettlement,
  type TreasuryAccount,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";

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

  const [cycle, setCycle] = useState("");
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [amount, setAmount] = useState("");
  const [settlementDate, setSettlementDate] = useState(today());
  const [description, setDescription] = useState("");

  const balance = useLoad(() => hrApi.settlements.availableBalance());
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
    setFormError(null);
    setSaving(true);
    try {
      await hrApi.settlements.create({
        cycle: cycle ? Number(cycle) : null,
        treasury_account: Number(treasuryAccount),
        amount: Number(amount),
        settlement_date: settlementDate,
        description: description || "",
      });
      setCycle("");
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
    if (!window.confirm(`عكس تسوية ${fmtMoney(s.amount)} بتاريخ ${s.settlement_date}؟`)) return;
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
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/hr/settlements">← رجوع للسجل</Link>
        </div>
      )}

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
      </Card>
      )}

      {isNew && canPost && (
        <Card title="بيانات التسوية">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>الدورة (اختياري)</span>
              <select value={cycle} onChange={(e) => setCycle(e.target.value)}>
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
              <button className="btn btn-primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "تسجيل التسوية"}
              </button>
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
          <Link className="btn btn-primary" to="/hr/settlements/new">+ تسوية جديدة</Link>
        </div>
        {settlements.loading ? (
          <Loading />
        ) : settlements.error ? (
          <ErrorBox message={settlements.error} />
        ) : (settlements.data ?? []).length === 0 ? (
          <p className="muted">لا توجد تسويات بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>التاريخ</th>
                  <th>المبلغ</th>
                  <th>الدورة</th>
                  <th>البيان</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(settlements.data ?? []).map((s) => (
                  <tr key={s.id}>
                    <td>{fmtDateDMY(s.settlement_date)}</td>
                    <td>{fmtMoney(s.amount)}</td>
                    <td>{s.cycle ?? "—"}</td>
                    <td>{s.description ?? "—"}</td>
                    <td>{s.status === "reversed" ? "معكوسة" : s.status === "posted" ? "مرحّلة" : s.status ?? "—"}</td>
                    <td>
                      {canReverse && s.status === "posted" && (
                        <button
                          type="button"
                          className="btn btn-sm btn-outline-danger"
                          disabled={acting === s.id}
                          onClick={() => void reverse(s)}
                        >
                          عكس التسوية
                        </button>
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
