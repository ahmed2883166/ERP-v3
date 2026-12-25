// منتقي حسابات من دليل الحسابات: يعرض الشجرة بمستوياتها (بمسافات بادئة)
// ويعرض مسار الحساب كاملًا، ويقترح أولًا حسابات النوع المناسب
// (مصروف للاستحقاق، التزام للاستقطاع) مع حرية اختيار أي حساب.
import { useMemo, useState } from "react";
import type { Account } from "../api";

export interface AccountTreeNode {
  account: Account;
  /** مستوى الحساب في الشجرة — 0 للجذر. دليل مسطّح كله مستوى 0. */
  level: number;
  /** مسار الحساب كاملًا من الجذر حتى الحساب نفسه. */
  path: Account[];
}

function byCode(a: Account, b: Account): number {
  return a.code.localeCompare(b.code, "ar", { numeric: true });
}

/** ترتيب الحسابات شجرةً: الجذور أولًا ثم أبناؤها بالكود.
 *  حساب أبوه غير موجود (أو هو نفسه) يُعامَل كجذر — دليل مسطّح يعمل كما هو. */
export function buildAccountTree(accounts: Account[]): AccountTreeNode[] {
  const byId = new Map<number, Account>();
  for (const account of accounts) byId.set(account.id, account);
  const children = new Map<number, Account[]>();
  const roots: Account[] = [];
  for (const account of accounts) {
    const parentId = account.parent ?? null;
    if (parentId != null && parentId !== account.id && byId.has(parentId)) {
      const list = children.get(parentId) ?? [];
      list.push(account);
      children.set(parentId, list);
    } else {
      roots.push(account);
    }
  }
  const nodes: AccountTreeNode[] = [];
  const seen = new Set<number>();
  const walk = (account: Account, level: number, path: Account[]) => {
    if (seen.has(account.id)) return;
    seen.add(account.id);
    const nextPath = [...path, account];
    nodes.push({ account, level, path: nextPath });
    for (const child of (children.get(account.id) ?? []).slice().sort(byCode)) {
      walk(child, level + 1, nextPath);
    }
  };
  for (const root of roots.slice().sort(byCode)) walk(root, 0, []);
  // حساب في دورة آباء غير طبيعية لا يُترك خارج القائمة.
  for (const account of accounts) if (!seen.has(account.id)) walk(account, 0, []);
  return nodes;
}

/** مسار الحساب كنص واحد: «1000 أصول ← 1200 مخزون». */
export function accountPathLabel(node: AccountTreeNode): string {
  return node.path.map((part) => `${part.code} ${part.name_ar}`).join(" ← ");
}

function normalize(value: string): string {
  return value
    .trim()
    .toLocaleLowerCase("ar")
    .replace(/[\u064B-\u065F\u0670]/g, "")
    .replace(/[إأآ]/g, "ا")
    .replace(/ى/g, "ي")
    .replace(/ة/g, "ه");
}

const KIND_LABELS: Record<string, string> = {
  expense: "حسابات المصروفات",
  liability: "حسابات الالتزام (الخصوم)",
  asset: "حسابات الأصول",
  equity: "حسابات حقوق الملكية",
  revenue: "حسابات الإيرادات",
};

export interface AccountPickerProps {
  accounts: Account[];
  /** معرّف الحساب المختار كنص، أو "" لغير مختار. */
  value: string;
  onChange: (value: string) => void;
  label: string;
  required?: boolean;
  /** نوع الحساب المقترح (يُعرض أولًا) — expense أو liability. */
  preferredKind?: string;
  /** ملاحظة تظهر أسفل الحقل. */
  note?: string;
  disabled?: boolean;
  /**
   * قائمة مغلقة: الشجرة لا تُعرض إلا بعد طلب المستخدم (زر «اختيار» أو مسح
   * الاختيار). الافتراضي مفتوح كما هو في بقية الشاشات — الفرق مقصود حتى لا
   * تتغير شاشة «بنود المرتب» التي تعتمد الشكل المفتوح.
   */
  collapsible?: boolean;
}

export function AccountPicker({
  accounts,
  value,
  onChange,
  label,
  required = false,
  preferredKind,
  note,
  disabled = false,
  collapsible = false,
}: AccountPickerProps) {
  const [query, setQuery] = useState("");
  // القائمة المغلقة: تُفتح بطلب المستخدم وتُغلق بعد الاختيار.
  const [picking, setPicking] = useState(false);
  const listOpen = !collapsible || picking;
  const choose = (accountId: string) => {
    onChange(accountId);
    if (collapsible) setPicking(false);
  };
  const nodes = useMemo(() => buildAccountTree(accounts), [accounts]);

  const visible = useMemo(() => {
    const needle = normalize(query);
    if (!needle) return nodes;
    return nodes.filter((node) =>
      normalize(
        `${node.account.code} ${node.account.name_ar} ${accountPathLabel(node)}`,
      ).includes(needle),
    );
  }, [nodes, query]);

  const suggested = preferredKind
    ? visible.filter((node) => node.account.kind === preferredKind)
    : [];
  const rest = preferredKind
    ? visible.filter((node) => node.account.kind !== preferredKind)
    : visible;
  const selected = nodes.find((node) => String(node.account.id) === value) ?? null;

  const option = (node: AccountTreeNode) => {
    const active = String(node.account.id) === value;
    return (
      <button
        key={node.account.id}
        type="button"
        className="account-picker-option"
        aria-pressed={active}
        disabled={disabled}
        onClick={() => choose(String(node.account.id))}
        style={{
          display: "block",
          width: "100%",
          textAlign: "start",
          padding: "0.3rem 0.5rem",
          paddingInlineStart: `${0.5 + node.level * 1.1}rem`,
          border: "none",
          background: active ? "var(--band-strong)" : "transparent",
          fontWeight: active ? 600 : 400,
          color: "var(--text)",
          cursor: disabled ? "not-allowed" : "pointer",
          fontSize: "0.85rem",
        }}
        title={accountPathLabel(node)}
      >
        {active ? "✓ " : ""}
        {node.account.code} — {node.account.name_ar}
      </button>
    );
  };

  return (
    <div className="field">
      <span>
        {label}
        {required ? " *" : ""}
      </span>
      {selected ? (
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: "0.5rem",
            border: "1px solid var(--border-strong)",
            borderRadius: "var(--radius-sm)",
            background: "var(--surface)",
            padding: "0.35rem 0.5rem",
          }}
        >
          <button
            type="button"
            aria-label={`مسح ${label}`}
            title="مسح الاختيار واختيار حساب آخر"
            onClick={() => {
              setQuery("");
              onChange("");
              if (collapsible) setPicking(true);
            }}
            disabled={disabled}
            style={{
              border: "none",
              background: "transparent",
              color: "var(--muted)",
              cursor: disabled ? "not-allowed" : "pointer",
              fontSize: "1rem",
              lineHeight: 1,
              padding: "0.1rem 0.2rem",
            }}
          >
            ✕
          </button>
          <div style={{ minWidth: 0 }}>
            <div style={{ fontWeight: 600 }}>
              {selected.account.code} — {selected.account.name_ar}
            </div>
            <small className="muted">المسار: {accountPathLabel(selected)}</small>
          </div>
        </div>
      ) : listOpen ? (
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="ابحث في دليل الحسابات بالكود أو الاسم"
          aria-label={`بحث ${label}`}
          disabled={disabled}
        />
      ) : (
        <button
          type="button"
          className="btn btn-outline-secondary"
          onClick={() => setPicking(true)}
          disabled={disabled}
        >
          اختيار {label}
        </button>
      )}
      {listOpen && (
      <div
        role="listbox"
        aria-label={label}
        style={{
          maxHeight: "210px",
          overflowY: "auto",
          border: "1px solid var(--border)",
          borderRadius: "var(--radius-sm)",
          background: "var(--surface)",
          padding: "0.2rem 0",
        }}
      >
        {visible.length === 0 ? (
          <p className="muted" style={{ margin: "0.4rem 0.6rem" }}>
            لا يوجد حساب مطابق.
          </p>
        ) : (
          <>
            {suggested.length > 0 && (
              <div className="account-picker-group">
                <small
                  className="muted"
                  style={{ display: "block", padding: "0.2rem 0.6rem" }}
                >
                  مقترح — {KIND_LABELS[preferredKind ?? ""] ?? "حسابات مناسبة"}
                </small>
                {suggested.map(option)}
              </div>
            )}
            {rest.length > 0 && (
              <div className="account-picker-group">
                <small
                  className="muted"
                  style={{ display: "block", padding: "0.2rem 0.6rem" }}
                >
                  {suggested.length > 0 ? "بقية الحسابات" : "كل الحسابات"}
                </small>
                {rest.map(option)}
              </div>
            )}
          </>
        )}
      </div>
      )}
      {!selected && listOpen && (
        <small className="muted">
          {preferredKind
            ? `لم تختر حسابًا بعد — المقترح ${KIND_LABELS[preferredKind] ?? "الحسابات المناسبة"}.`
            : "لم تختر حسابًا بعد — اختر من شجرة دليل الحسابات."}
        </small>
      )}
      {note && <small className="muted">{note}</small>}
    </div>
  );
}
