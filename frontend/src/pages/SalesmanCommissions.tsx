// عمولات المندوبين (ه٢): النسب المستحقة لكل مندوب، وكشف السداد.
//
// الحساب والترحيل في الخادم: النسبة تُنسخ على الفاتورة، والعمولة تُستحق
// على صافي الإيراد، والسداد يُرحّل من الخزينة ولا يتجاوز المستحق.
import { useMemo, useState } from "react";
import { apiGet, apiPost, companyIdOf } from "../api";
import { Button } from "../components/Button";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { DateInput } from "../components/DateInput";
import { SectionTabPanel, SectionTabs } from "../components/SectionTabs";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";

type CommissionRow = {
  id: number;
  salesman: number;
  salesman_name: string;
  rate: string;
  is_active: boolean;
  outstanding: string;
};

type SettlementRow = {
  id: number;
  number: string;
  salesman: number;
  salesman_name: string;
  settlement_date: string;
  amount: string;
  status: string;
  treasury_account_name?: string;
  journal_entry?: number | null;
};

type UserOption = { id: number; username: string; full_name_ar?: string };
type TreasuryOption = { id: number; name: string };

const TABS = [
  { key: "rates", label: "النسب" },
  { key: "settlements", label: "السداد" },
] as const;

type Tab = (typeof TABS)[number]["key"];

export default function SalesmanCommissionsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user) ?? 0;
  const canEdit = hasPerm("retail:edit");
  const canPost = hasPerm("retail:post");
  const [tab, setTab] = useState<Tab>("rates");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const commissions = useLoad<CommissionRow[]>(
    () => apiGet<CommissionRow[]>(`/retail/salesman-commissions/?company=${companyId}`),
    [companyId],
  );
  const settlements = useLoad<SettlementRow[]>(
    () => apiGet<SettlementRow[]>(`/retail/salesman-commission-settlements/?company=${companyId}`),
    [companyId],
  );
  const users = useLoad<UserOption[]>(() => apiGet<UserOption[]>(`/api/core/users/?company=${companyId}`), [companyId]);
  const treasuries = useLoad<TreasuryOption[]>(
    () => apiGet<TreasuryOption[]>(`/treasury/accounts/?company=${companyId}`),
    [companyId],
  );

  const [salesman, setSalesman] = useState("");
  const [rate, setRate] = useState("");
  const [settleSalesman, setSettleSalesman] = useState("");
  const [settleTreasury, setSettleTreasury] = useState("");
  const [settleAmount, setSettleAmount] = useState("");
  const [settleDate, setSettleDate] = useState(() => new Date().toISOString().slice(0, 10));

  const rows = useMemo(() => commissions.data ?? [], [commissions.data]);
  const outstandingOf = (salesmanId: number) =>
    rows.find((row) => row.salesman === salesmanId)?.outstanding ?? "0.00";

  const saveRate = async () => {
    setError(null);
    setBusy(true);
    try {
      await apiPost("/retail/salesman-commissions/", {
        company: companyId,
        salesman: Number(salesman),
        rate,
        is_active: true,
      });
      setSalesman("");
      setRate("");
      commissions.setData(await apiGet<CommissionRow[]>(`/retail/salesman-commissions/?company=${companyId}`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر الحفظ");
    } finally {
      setBusy(false);
    }
  };

  const saveSettlement = async () => {
    setError(null);
    setBusy(true);
    try {
      await apiPost("/retail/salesman-commission-settlements/", {
        company: companyId,
        salesman: Number(settleSalesman),
        treasury_account: Number(settleTreasury),
        settlement_date: settleDate,
        amount: settleAmount,
      });
      setSettleSalesman("");
      setSettleAmount("");
      settlements.setData(
        await apiGet<SettlementRow[]>(`/retail/salesman-commission-settlements/?company=${companyId}`),
      );
      commissions.setData(await apiGet<CommissionRow[]>(`/retail/salesman-commissions/?company=${companyId}`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر السداد");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <PageHeader title="عمولات المندوبين" subtitle="نسبة كل مندوب، ورصيده المستحق، وسداد العمولة من الخزينة" />
      <ErrorBox message={error} />
      <SectionTabs
        tabs={TABS}
        active={tab}
        onChange={setTab}
        idPrefix="salesman-commission"
        ariaLabel="أقسام عمولات المندوبين"
      />

      <SectionTabPanel tab="rates" active={tab === "rates"} idPrefix="salesman-commission">
        <Card title="نسب العمولة">
          {commissions.loading && rows.length === 0 ? (
            <Loading />
          ) : rows.length === 0 ? (
            <p className="muted">لا نسب مسجّلة بعد.</p>
          ) : (
            <div className="table-wrap">
              <table className="table table--compact">
                <thead>
                  <tr>
                    <th>المندوب</th>
                    <th>النسبة %</th>
                    <th>المستحق</th>
                    <th>الحالة</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.id}>
                      <td>{row.salesman_name || row.salesman}</td>
                      <td className="num">{row.rate}</td>
                      <td className="num">{row.outstanding}</td>
                      <td>{row.is_active ? "نشط" : "موقوف"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {canEdit && (
            <form
              className="form-grid"
              style={{ marginTop: "0.75rem" }}
              onSubmit={(event) => {
                event.preventDefault();
                void saveRate();
              }}
            >
              <label className="field">
                <span>المندوب</span>
                <select value={salesman} onChange={(e) => setSalesman(e.target.value)} required>
                  <option value="">— اختر —</option>
                  {(users.data ?? []).map((option) => (
                    <option key={option.id} value={option.id}>
                      {option.full_name_ar || option.username}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>النسبة %</span>
                <input value={rate} onChange={(e) => setRate(e.target.value)} required inputMode="decimal" />
              </label>
              <div>
                <Button type="submit" size="sm" disabled={busy}>
                  حفظ النسبة
                </Button>
              </div>
            </form>
          )}
        </Card>
      </SectionTabPanel>

      <SectionTabPanel tab="settlements" active={tab === "settlements"} idPrefix="salesman-commission">
        <Card title="سداد العمولات">
          {(settlements.data ?? []).length === 0 ? (
            <p className="muted">لا سدادات مسجّلة.</p>
          ) : (
            <div className="table-wrap">
              <table className="table table--compact">
                <thead>
                  <tr>
                    <th>السند</th>
                    <th>المندوب</th>
                    <th>التاريخ</th>
                    <th>المبلغ</th>
                    <th>الخزينة</th>
                  </tr>
                </thead>
                <tbody>
                  {(settlements.data ?? []).map((row) => (
                    <tr key={row.id}>
                      <td>{row.number}</td>
                      <td>{row.salesman_name || row.salesman}</td>
                      <td>{row.settlement_date}</td>
                      <td className="num">{row.amount}</td>
                      <td>{row.treasury_account_name || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {canPost && (
            <form
              className="form-grid"
              style={{ marginTop: "0.75rem" }}
              onSubmit={(event) => {
                event.preventDefault();
                void saveSettlement();
              }}
            >
              <label className="field">
                <span>المندوب</span>
                <select value={settleSalesman} onChange={(e) => setSettleSalesman(e.target.value)} required>
                  <option value="">— اختر —</option>
                  {rows.map((row) => (
                    <option key={row.salesman} value={row.salesman}>
                      {row.salesman_name || row.salesman} — مستحق {row.outstanding}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>خزينة الصرف</span>
                <select value={settleTreasury} onChange={(e) => setSettleTreasury(e.target.value)} required>
                  <option value="">— اختر —</option>
                  {(treasuries.data ?? []).map((option) => (
                    <option key={option.id} value={option.id}>
                      {option.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>المبلغ</span>
                <input
                  value={settleAmount}
                  onChange={(e) => setSettleAmount(e.target.value)}
                  required
                  inputMode="decimal"
                  placeholder={settleSalesman ? outstandingOf(Number(settleSalesman)) : ""}
                />
              </label>
              <label className="field">
                <span>التاريخ</span>
                <DateInput value={settleDate} onChange={setSettleDate} required withPicker />
              </label>
              <div>
                <Button type="submit" size="sm" disabled={busy}>
                  تسجيل سداد
                </Button>
              </div>
            </form>
          )}
        </Card>
      </SectionTabPanel>
    </div>
  );
}
