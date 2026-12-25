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
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink,
  DataTable,
} from "../../components/ui";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { labelOfStatus } from "../../labels";

function today(): string {
  return todayISO();
}

const SETTLEMENT_STATUS_AR: Record<string, string> = {
  draft: "مسودة",
  DRAFT: "مسودة",
  posted: "مرحّلة",
  POSTED: "مرحّلة",
  reversed: "معكوسة",
  REVERSED: "معكوسة",
};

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

  const balance = useLoad(() => hrApi.settlements.availableBalance());
  const entityDues = useLoad<EntityDues>(() => hrApi.settlements.entityDues());
  const settlements = useLoad<PayrollLiabilitySettlement[]>(
    () => hrApi.settlements.list(companyId ?? 0),
    [companyId],
  );
  // عمود الإجراءات يظهر فقط لو فيه صف فعلًا ليه إجراء — عمود فاضي على الموبايل
  // بيبان كحقل بعنوان «إجراءات» وقيمة فاضية.
  const canAct =
    canReverse &&
    (settlements.data ?? []).some((row) => String(row.status).toLowerCase() === "posted");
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
        liability,
        // جديد-م3: تخصيص السداد على دورة/شهر متاح للجهة أيضًا (2110/2210)
        // لا لصافي الموظفين وحده — بلا تخصيص لا يُعرف سداد أي شهر.
        cycle: cycle ? Number(cycle) : null,
        treasury_account: Number(treasuryAccount),
        amount: Number(amount),
        settlement_date: settlementDate,
        description: description || "",
      });
      setCycle("");
      setLiability("net");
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
        subtitle={
          isNew
            ? "املأ البيانات واحفظ — ترجع للسجل تلقائيًا"
            : "سداد أي التزام مرتب (مرتبات · تأمينات · ضريبة) لجهة من الخزينة. سداد التأمينات شهرًا بشهر له شاشته الخاصة: «سداد تأمينات الموظفين»"
        }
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
          <>
          <DataTable
            columns={[
              { key: "c1", header: "مستحق الجهة", text: true, render: (row) => row.label_ar },
              { key: "c2", header: "الحساب", render: (row) => row.account_code },
              { key: "c3", header: "المستحق", numeric: true, render: (row) => fmtMoney(row.due) },
            ]}
            rows={(["tax", "insurance"] as const)
              .map((key) => entityDues.data?.[key])
              .filter((row): row is NonNullable<typeof row> => Boolean(row))}
            rowKey={(row) => row.account_code}
            tableClassName="table--mobile-cards"
          />
            <p className="muted small">
              مستحق الجهة يُسدَّد من شاشة «تسوية جديدة» باختيار نوع الالتزام، وبسقف المستحق المعروض هنا.
            </p>
          </>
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
          <DataTable
            columns={[
              {
                key: "c1",
                header: "التاريخ",
                className: "nowrap",
                render: (s) => fmtDateDMY(s.settlement_date),
              },
              { key: "c2", header: "المبلغ", numeric: true, render: (s) => fmtMoney(s.amount) },
              { key: "c3", header: "الدورة", render: (s) => s.cycle ?? "—" },
              { key: "c4", header: "البيان", render: (s) => s.description ?? "—" },
              {
                key: "c5",
                header: "الحالة",
                render: (s) => labelOfStatus(SETTLEMENT_STATUS_AR, s.status),
              },
              ...(canAct
                ? [{
                    key: "actions",
                    header: "إجراءات",
                    render: (s: PayrollLiabilitySettlement) =>
                      String(s.status).toLowerCase() === "posted" ? (
                        <Button variant="outline-danger" size="sm" type="button" disabled={acting === s.id} onClick={() => void reverse(s)}
                        >
                          عكس التسوية
                        </Button>
                      ) : null,
                  }]
                : []),
            ]}
            rows={settlements.data ?? []}
            rowKey={(s) => s.id}
  tableClassName="table--mobile-cards"
/>
        )}
      </Card>
        </>
      )}
    </div>
  );
}
