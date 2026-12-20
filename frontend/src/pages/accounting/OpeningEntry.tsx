// القيد الافتتاحي العام: أرصدة افتتاحية لكل الحسابات في قيد واحد.
// أرصدة العملاء (1100) والمورّدين (2000) والخزينة (1000/1010) مغطاة
// بتدفقاتها الخاصة (قيود افتتاحية عند الإنشاء / رصيد افتتاحي للحساب)
// فتُستبعد من هذه الشاشة حتى لا تُرحَّل مرتين — وتُعرض مجاميعها للقراءة.
// الواجهة تحسب سطر 3100 «رصيد افتتاحي» كفرق موازِن وتُرسله ضمن السطور؛
// الخادم يرفض القيد إن لم يكن متوازنًا (مدين = دائن) أو بلا 3100.
// قيد افتتاحي واحد لكل نطاق: فرع مستقل لكل فرع، وواحد بلا فرع
// للأصول/الالتزامات المشتركة (المقر) يظهر في ميزان كل الفروع فقط.
import { useMemo, useState, type FormEvent } from "react";
import {
  apiGet,
  apiPost,
  companyIdOf,
  getActiveBranch,
  fmtMoney,
  type Account,
  type Branch,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { today } from "../commercial";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

interface OpeningStatus {
  already_posted: boolean;
  journal_number: string | null;
  journal_id: number | null;
  scope?: "branch" | "company";
  branch_id?: number | null;
  entries?: { branch_id: number | null; branch_name: string | null; journal_number: string }[];
  excluded_codes: string[];
  /** فحص السنة المالية للتاريخ المختار — null/غائب = الخادم القديم. */
  period_open?: boolean | null;
  period_name?: string | null;
  covered: {
    customers_opening: string;
    suppliers_opening: string;
    treasury_opening: string;
    note_ar: string;
  };
}

interface JournalCreated {
  id: number;
  number: string;
  source_type: string;
}

// حسابات مغطاة بتدفق افتتاحي آخر: 1100/2000 (عملاء/موردون)، وكل حساب
// مرتبط بخزينة (1000/1010 وأي حساب مخصص مثل 1025 — يأتي من الخادم في
// excluded_codes)، و3100 سطر فرق الموازنة.
const EXCLUDED = new Set(["1100", "2000", "1000", "1010", "3100"]);

export function OpeningEntryPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyWide = hasPerm("core:branch_all");
  const userBranch = user?.branch == null ? null : String(user.branch);
  const canPost = hasPerm("accounting:post") && (companyWide || userBranch !== null);
  const companyId = companyIdOf(user);

  // نطاق القيد: "" = قيد الشركة بلا فرع (المقر)، أو معرّف فرع.
  const activeBranch = getActiveBranch();
  const [selectedScope, setScope] = useState<string>(
    activeBranch && activeBranch !== "all" ? String(activeBranch) : "",
  );
  const scope = companyWide ? selectedScope : userBranch;
  const [entryDate, setEntryDate] = useState(today());
  const [amounts, setAmounts] = useState<Record<string, { debit: string; credit: string }>>({});
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  const branches = useLoad<Branch[]>(
    async () => apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );

  const status = useLoad<OpeningStatus | null>(
    async () =>
      scope === null ? null : apiGet<OpeningStatus>(
        `/accounting/opening-entry/?company=${companyId}&branch=${scope === "" ? "company" : scope}&date=${entryDate}`,
      ),
    [companyId, refreshKey, scope, entryDate],
  );
  const accounts = useLoad<Account[]>(
    async () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    [companyId],
  );

  const excludedCodes = useMemo(
    () => new Set([...EXCLUDED, ...(status.data?.excluded_codes ?? [])]),
    [status.data],
  );

  const rows = useMemo(
    () => (accounts.data ?? []).filter((a) => !excludedCodes.has(a.code)),
    [accounts.data, excludedCodes],
  );

  const totals = useMemo(() => {
    let debit = 0;
    let credit = 0;
    for (const a of rows) {
      const v = amounts[a.code];
      if (!v) continue;
      debit += Number(v.debit || 0);
      credit += Number(v.credit || 0);
    }
    return { debit, credit, diff: debit - credit };
  }, [amounts, rows]);

  // تغيير النطاق (فرع ↔ شركة) كان يُبقي المبالغ المكتوبة كما هي، فتُرحَّل
  // أرصدة كُتبت لفرع على نطاق آخر بلا أي تحذير. المبالغ تُمسح مع تأكيد
  // صريح إن كان فيها شيء.
  const changeScope = (next: string) => {
    if (next === (scope ?? "")) return;
    const hasAmounts = Object.values(amounts).some(
      (v) => Number(v.debit || 0) !== 0 || Number(v.credit || 0) !== 0,
    );
    if (
      hasAmounts &&
      !window.confirm(
        "تغيير نطاق القيد يمسح المبالغ المكتوبة — المبالغ تُرحَّل على النطاق المعروض فقط. أكمل؟",
      )
    )
      return;
    setAmounts({});
    setError(null);
    setNote(null);
    setScope(next);
  };

  const setAmount = (code: string, side: "debit" | "credit", value: string) => {
    setAmounts((a) => ({
      ...a,
      [code]: { debit: a[code]?.debit ?? "", credit: a[code]?.credit ?? "", [side]: value },
    }));
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canPost || scope === null) return;
    // الشبكة الخلفية تبقى في الخادم (يرفض بـ400)؛ هنا نمنع الإرسال المحكوم
    // بالفشل ونقول السبب قبل الضغط.
    if (status.data?.period_open === false) return;
    setError(null);
    setNote(null);
    const lines: { account: string; debit: string; credit: string }[] = [];
    for (const a of rows) {
      const v = amounts[a.code];
      if (!v) continue;
      if (Number(v.debit || 0) > 0 || Number(v.credit || 0) > 0) {
        lines.push({ account: a.code, debit: v.debit || "0", credit: v.credit || "0" });
      }
    }
    if (lines.length === 0) {
      setError("أدخل رصيدًا افتتاحيًا لحساب واحد على الأقل.");
      return;
    }
    // سطر 3100 فرق الموازنة (الواجهة تحسبه؛ الخادم يتحقق من التوازن).
    if (totals.diff > 0) {
      lines.push({ account: "3100", debit: "0", credit: String(totals.diff) });
    } else if (totals.diff < 0) {
      lines.push({ account: "3100", debit: String(-totals.diff), credit: "0" });
    } else {
      setError("إجمالي المدين يساوي إجمالي الدائن بلا فرق — أدخل أرصدة مختلفة عن الصفر.");
      return;
    }
    setSaving(true);
    try {
      const created = await apiPost<JournalCreated>("/accounting/opening-entry/", {
        company: companyId,
        entry_date: entryDate,
        // نطاق القيد: فرع محدد أو قيد الشركة بلا فرع (المقر).
        branch: scope === "" ? null : Number(scope),
        lines,
      });
      setNote(`تم ترحيل القيد الافتتاحي ${created.number}.`);
      setAmounts({});
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر ترحيل القيد الافتتاحي");
    } finally {
      setSaving(false);
    }
  };

  const covered = status.data?.covered;
  return (
    <div>
      <PageHeader
        title="القيد الافتتاحي العام"
        subtitle="أرصدة افتتاحية لكل الحسابات في قيد واحد متوازن مقابل 3100 — مرة واحدة لكل شركة"
      />
      <Card title="أرصدة مغطاة بتدفقات أخرى (لا تُدخل هنا)">
        {status.loading ? (
          <Loading />
        ) : status.error ? (
          <ErrorBox message={status.error} />
        ) : !covered ? (
          <EmptyState title="لا توجد بيانات." />
        ) : (
          <>
            <div className="table-wrap">
              <table className="table">
                <tbody>
                  <tr>
                    <td>أرصدة افتتاحية — عملاء (1100)</td>
                    <td className="num">{fmtMoney(covered.customers_opening)}</td>
                  </tr>
                  <tr>
                    <td>أرصدة افتتاحية — مورّدون (2000)</td>
                    <td className="num">{fmtMoney(covered.suppliers_opening)}</td>
                  </tr>
                  <tr>
                    <td>أرصدة افتتاحية — خزينة وبنوك (كل حساب مرتبط بخزينة)</td>
                    <td className="num">{fmtMoney(covered.treasury_opening)}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p className="muted">{covered.note_ar}</p>
            {(status.data?.entries ?? []).length > 0 && (
              <p className="muted">
                الافتتاحيات القائمة:{" "}
                {(status.data?.entries ?? [])
                  .map((e) => `${e.branch_name ?? "قيد الشركة (بلا فرع)"} — ${e.journal_number}`)
                  .join("، ")}
              </p>
            )}
          </>
        )}
      </Card>
      {status.data?.already_posted ? (
        <Card title="القيد الافتتاحي مرحّل">
          <div className="success-box">
            القيد الافتتاحي العام مرحّل بالفعل — رقم القيد {status.data.journal_number}.
            لتصحيحه اعكس القيد من صفحة القيود ثم أدخل قيدًا افتتاحيًا جديدًا.
          </div>
        </Card>
      ) : (
        <Card title="الأرصدة الافتتاحية">
          {accounts.loading ? (
            <Loading />
          ) : accounts.error ? (
            <ErrorBox message={accounts.error} />
          ) : (
            <form onSubmit={submit}>
              <div className="form-grid">
                <label className="field">
                  <span>نطاق القيد</span>
                  <select
                    value={scope ?? ""}
                    onChange={(e) => changeScope(e.target.value)}
                    disabled={!canPost || !companyWide}
                  >
                    {companyWide && <option value="">قيد الشركة (بلا فرع) — أصول والتزامات مشتركة</option>}
                    {(branches.data ?? []).filter((b) => companyWide || String(b.id) === userBranch).map((b) => (
                      <option key={b.id} value={String(b.id)}>
                        {b.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span>تاريخ القيد</span>
                  <DateInput value={entryDate} onChange={setEntryDate} disabled={!canPost} />
                </label>
              </div>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>الحساب</th>
                      <th>مدين</th>
                      <th>دائن</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((a) => (
                      <tr key={a.code}>
                        <td>
                          {a.code} — {a.name_ar}
                        </td>
                        <td>
                          <input
                            type="number"
                            min="0"
                            step="0.01"
                            style={{ width: "9em" }}
                            value={amounts[a.code]?.debit ?? ""}
                            onChange={(e) => setAmount(a.code, "debit", e.target.value)}
                            disabled={!canPost}
                          />
                        </td>
                        <td>
                          <input
                            type="number"
                            min="0"
                            step="0.01"
                            style={{ width: "9em" }}
                            value={amounts[a.code]?.credit ?? ""}
                            onChange={(e) => setAmount(a.code, "credit", e.target.value)}
                            disabled={!canPost}
                          />
                        </td>
                      </tr>
                    ))}
                    <tr>
                      <td>
                        <strong>3100 — رصيد افتتاحي (فرق الموازنة، يُحسب تلقائيًا)</strong>
                      </td>
                      <td className="num">{totals.diff < 0 ? fmtMoney(-totals.diff) : "—"}</td>
                      <td className="num">{totals.diff > 0 ? fmtMoney(totals.diff) : "—"}</td>
                    </tr>
                    <tr>
                      <td>
                        <strong>الإجمالي</strong>
                      </td>
                      <td className="num">
                        <strong>{fmtMoney(totals.debit + (totals.diff < 0 ? -totals.diff : 0))}</strong>
                      </td>
                      <td className="num">
                        <strong>{fmtMoney(totals.credit + (totals.diff > 0 ? totals.diff : 0))}</strong>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              {error && <ErrorBox message={error} />}
              {note && <div className="success-box">{note}</div>}
              {status.data?.period_open === false && (
                <p style={{ color: "var(--danger)" }}>
                  السنة المالية مقفولة
                  {status.data?.period_name ? ` (${status.data.period_name})` : ""} — اختر
                  تاريخًا في فترة مفتوحة، أو افتح السنة من شاشة السنوات المالية.
                </p>
              )}
              <div className="form-actions">
                <Button
                  variant="primary"
                  type="submit"
                  disabled={!canPost || saving || status.data?.period_open === false}
                >
                  {saving ? "جارٍ الترحيل…" : "ترحيل القيد الافتتاحي"}
                </Button>
              </div>
              <p className="muted">
                القيد متوازن دائمًا بسطر 3100 كفرق موازِن؛ الخادم يرفض الحفظ إن
                لم تتطابق المجاميع. الحسابات المستبعدة (1100/2000/1000/1010)
                مغطاة بتدفقاتها الخاصة أعلاه.
              </p>
            </form>
          )}
        </Card>
      )}
    </div>
  );
}
