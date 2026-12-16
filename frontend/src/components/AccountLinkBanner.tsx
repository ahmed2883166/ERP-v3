// بانر الحسابات غير المربوطة: يعرض حسابات الدليل التي لا تصلها أي فئة،
// بزر «أضِفه كفئة» لكل حساب و«ربط الكل» — ويختفي تمامًا حين لا يبقى
// حساب غير مربوط، فلا يشغل مساحة في شاشة نظيفة.
import { Button } from "./Button";

export type UnlinkedAccount = {
  id: number;
  code: string;
  name_ar: string;
  /** الدور المطلوب ربطه (حساب الأصل / المخزون / الإيراد…) — يظهر في الزر. */
  role?: string;
};

export function AccountLinkBanner({
  title,
  hint,
  accounts,
  addLabel = "أضِفه كفئة",
  addAllLabel = "ربط الكل",
  onAdd,
  onAddAll,
  busy = false,
  error = null,
}: {
  title: string;
  hint?: string;
  accounts: UnlinkedAccount[];
  addLabel?: string;
  addAllLabel?: string;
  onAdd: (account: UnlinkedAccount) => void | Promise<void>;
  onAddAll: () => void | Promise<void>;
  busy?: boolean;
  error?: string | null;
}) {
  if (accounts.length === 0) return null;
  return (
    <div
      role="status"
      style={{
        background: "var(--warning-soft, #fffbeb)",
        border: "1px solid var(--warning, #d97706)",
        borderRadius: "0.5rem",
        padding: "0.75rem 1rem",
        marginBottom: "0.75rem",
      }}
    >
      <strong>{title}</strong>
      {hint ? <p className="muted" style={{ margin: "0.25rem 0 0.5rem" }}>{hint}</p> : null}
      <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem", alignItems: "center" }}>
        {accounts.map((account) => (
          <Button
            key={`${account.role ?? "role"}-${account.id}`}
            variant="outline-secondary"
            size="sm"
            type="button"
            disabled={busy}
            onClick={() => void onAdd(account)}
            title={account.role ? `ربط ${account.code} كـ${account.role}` : undefined}
          >
            {account.code} {account.name_ar}
            {account.role ? ` — ${account.role}` : ""} — {addLabel}
          </Button>
        ))}
        <Button variant="primary" size="sm" type="button" disabled={busy} onClick={() => void onAddAll()}>
          {busy ? "جارٍ الربط…" : addAllLabel}
        </Button>
      </div>
      {error ? <p style={{ color: "var(--bs-danger, #b91c1c)", margin: "0.4rem 0 0" }}>{error}</p> : null}
    </div>
  );
}
