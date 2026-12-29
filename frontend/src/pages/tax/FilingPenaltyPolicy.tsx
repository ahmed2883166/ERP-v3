// سياسة غرامة تأخير تقديم إقرار القيمة المضافة (هـ١٢).
//
// القيم تُضبط هنا لا في الكود: قانون الضرائب يتغير، والبرنامج يحسب غرامة
// الإقرار المتأخر بالقيم السارية. الحسابان ربط صريح في دليل الشركة — بلا
// إنشاء صامت، وغيابهما يمنع تقييد غرامة مستحقة (لا يمنع تقديم إقرار في موعده).
import { useEffect, useState } from "react";
import { apiGet, apiPut, companyIdOf, type Account } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox } from "../../components/ui";
import { Button } from "../../components/Button";

interface PenaltyPolicy {
  fixed_amount: string;
  percent_per_month: string;
  expense_account: number | null;
  payable_account: number | null;
}

const EMPTY: PenaltyPolicy = {
  fixed_amount: "0",
  percent_per_month: "0",
  expense_account: null,
  payable_account: null,
};

export function FilingPenaltyPolicyCard({ canManage }: { canManage: boolean }) {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [policy, setPolicy] = useState<PenaltyPolicy>(EMPTY);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!companyId) return;
    let alive = true;
    (async () => {
      try {
        const [loaded, chart] = await Promise.all([
          apiGet<PenaltyPolicy>(`/tax/vat-filing-penalty-policy/?company=${companyId}`),
          apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
        ]);
        if (!alive) return;
        setPolicy({ ...EMPTY, ...loaded });
        setAccounts(chart ?? []);
      } catch (err) {
        if (alive) setError(err instanceof Error ? err.message : "تعذّر تحميل سياسة الغرامة");
      }
    })();
    return () => {
      alive = false;
    };
  }, [companyId]);

  const save = async () => {
    if (!canManage || busy) return;
    setError(null);
    setNote(null);
    setBusy(true);
    try {
      const saved = await apiPut<PenaltyPolicy>("/tax/vat-filing-penalty-policy/", {
        fixed_amount: policy.fixed_amount || "0",
        percent_per_month: policy.percent_per_month || "0",
        expense_account: policy.expense_account,
        payable_account: policy.payable_account,
      });
      setPolicy({ ...EMPTY, ...saved });
      setNote("اتحفظت السياسة — تُطبَّق على الإقرارات المتأخرة من الآن.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حفظ السياسة");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card title="غرامة تأخير تقديم الإقرار">
      <p className="muted small">
        تُقيَّم لحظة التقديم مقابل تاريخ استحقاق الإقرار: مبلغ ثابت + نسبة من الضريبة المستحقة لكل شهر تأخير أو جزء
        منه. صفر = بلا غرامة. الحسابان من دليل حسابات الشركة — وغيابهما يمنع تقييد غرامة مستحقة.
      </p>
      {error && <ErrorBox message={error} />}
      {note && <div className="note">{note}</div>}
      <div className="d-flex flex-wrap gap-2 align-items-end">
        <label className="field">
          <span>غرامة ثابتة</span>
          <input
            type="number"
            min="0"
            step="0.01"
            value={policy.fixed_amount}
            disabled={!canManage}
            onChange={(e) => setPolicy({ ...policy, fixed_amount: e.target.value })}
          />
        </label>
        <label className="field">
          <span>نسبة لكل شهر تأخير %</span>
          <input
            type="number"
            min="0"
            step="0.001"
            value={policy.percent_per_month}
            disabled={!canManage}
            onChange={(e) => setPolicy({ ...policy, percent_per_month: e.target.value })}
          />
        </label>
        <label className="field">
          <span>حساب مصروف الغرامات</span>
          <select
            value={policy.expense_account ? String(policy.expense_account) : ""}
            disabled={!canManage}
            onChange={(e) => setPolicy({ ...policy, expense_account: e.target.value ? Number(e.target.value) : null })}
          >
            <option value="">— بلا ربط —</option>
            {accounts.map((account) => (
              <option key={account.id} value={String(account.id)}>
                {account.code} — {account.name_ar}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>حساب الغرامات المستحقة</span>
          <select
            value={policy.payable_account ? String(policy.payable_account) : ""}
            disabled={!canManage}
            onChange={(e) => setPolicy({ ...policy, payable_account: e.target.value ? Number(e.target.value) : null })}
          >
            <option value="">— بلا ربط —</option>
            {accounts.map((account) => (
              <option key={account.id} value={String(account.id)}>
                {account.code} — {account.name_ar}
              </option>
            ))}
          </select>
        </label>
        <Button onClick={save} disabled={!canManage || busy}>
          {busy ? "بيتحفظ…" : "حفظ السياسة"}
        </Button>
      </div>
    </Card>
  );
}
