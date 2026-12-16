import { apiGet, type Account } from "../api";
import { useLoad } from "./ui";

/**
 * حساب الدليل داخل شجرة واحدة (الجذر وكل فروعه) — نمط مشترك بين
 * شاشات المقدمات والمستحقات والعهد والدفعات المقدمة.
 *
 * القاعدة: المستند يحمل حسابه من دليل الحسابات، والانتماء بالأب لا
 * بالكود؛ فارغ = جذر الشجرة كما كان قبل وجود الحقل.
 */

/** حسابات الشجرة (الجذر وكل فروعه) مرتبة بالكود — قائمة اختيار فقط. */
export function useLedgerTree(companyId: number | null, root: string) {
  return useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}&tree=${root}`),
    [companyId, root],
  );
}

/** حقل اختيار حساب الدليل: الفارغ يعني الجذر، ويُعرض باسمه لا بكوده فقط. */
export function LedgerAccountField({
  label,
  value,
  onChange,
  accounts,
  hint,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  accounts: Account[];
  hint?: string;
}) {
  const root = accounts.find((a) => !accounts.some((x) => x.id === a.parent));
  return (
    <label className="field">
      <span>{label}</span>
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">
          {root ? `الجذر — ${root.code} ${root.name_ar}` : "— الجذر —"}
        </option>
        {accounts
          .filter((a) => a.id !== root?.id)
          .map((a) => (
            <option key={a.id} value={String(a.id)}>
              {a.code} — {a.name_ar}
            </option>
          ))}
      </select>
      {hint ? <small className="muted">{hint}</small> : null}
    </label>
  );
}

/** عمود «حساب الدليل» في الجداول: الكود والاسم، والقديم يعلن الجذر. */
export function LedgerAccountCell({
  code,
  name,
}: {
  code?: string | null;
  name?: string | null;
}) {
  if (!code) return <td className="nowrap">—</td>;
  return <td className="nowrap">{name ? `${code} — ${name}` : code}</td>;
}

/**
 * تنبيه إعلامي: فيه حسابات فرعية داخل الشجرة لسه مفيش مستند استخدمها.
 * إعلامي فقط — هنا مفيش سجل بيتولد، المستخدم هو اللي يختار في المستند.
 */
export function UnusedSubAccountsNotice({
  accounts,
  usedIds,
}: {
  accounts: Account[];
  usedIds: (number | null | undefined)[];
}) {
  const root = accounts.find((a) => !accounts.some((x) => x.id === a.parent));
  const used = new Set(usedIds.filter((id): id is number => typeof id === "number"));
  const unused = accounts.filter((a) => a.id !== root?.id && !used.has(a.id));
  if (!root || unused.length === 0) return null;
  return (
    <div className="alert alert-info" style={{ marginBottom: "0.75rem" }}>
      حسابات فرعية تحت «{root.code} — {root.name_ar}» لسه مفيش مستند استخدمها:{" "}
      {unused.map((a) => `${a.code} — ${a.name_ar}`).join("، ")}. اختارها من «حساب الدليل» في
      المستند الجديد لو ده الحساب الصح.
    </div>
  );
}
