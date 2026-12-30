// منتقي حسابات من دليل الحسابات: يعرض الشجرة بمستوياتها (بمسافات بادئة)
// ويعرض مسار الحساب كاملًا، ويقترح أولًا حسابات النوع المناسب
// (مصروف للاستحقاق، التزام للاستقطاع) مع حرية اختيار أي حساب.
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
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
  // الخيار النشط بالكيبورد: ↑/↓ يحركانه وEnter يختاره — البحث بالكتابة
  // وحده كان محتاج ماوس بعد ما تلاقي الحساب (قرار أحمد ٢٩/١٢).
  const [activeIndex, setActiveIndex] = useState(0);
  const listRef = useRef<HTMLDivElement | null>(null);
  // بعد الاختيار نركّز على صندوق الاختيار نفسه (tabIndex=-1) حتى يكمل Tab
  // من نفس المكان بدل ما يرجع لأول الصفحة.
  const chipRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  // القائمة المغلقة: تُفتح بطلب المستخدم وتُغلق بعد الاختيار.
  const [picking, setPicking] = useState(false);
  const listOpen = !collapsible || picking;
  const choose = (accountId: string) => {
    onChange(accountId);
    // نرجع لصندوق العرض بعد أي اختيار — القيمة ظاهرة بكودها واسمها.
    setPicking(false);
    window.setTimeout(() => chipRef.current?.focus(), 0);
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

  // ترتيب العرض نفسه (المقترح ثم الباقي) — التنقل يمشي عليه.
  const flatVisible = useMemo(() => [...suggested, ...rest], [suggested, rest]);

  useEffect(() => {
    setActiveIndex((prev) => (prev >= flatVisible.length ? 0 : prev));
  }, [flatVisible]);

  useEffect(() => {
    const node = listRef.current?.querySelector<HTMLElement>(`[data-index="${activeIndex}"]`);
    node?.scrollIntoView?.({ block: "nearest" });
  }, [activeIndex]);

  const onSearchKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActiveIndex((prev) => (prev + 1) % Math.max(flatVisible.length, 1));
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      setActiveIndex((prev) => (prev - 1 + flatVisible.length) % Math.max(flatVisible.length, 1));
      return;
    }
    if (event.key === "Enter") {
      const node = flatVisible[activeIndex];
      if (node) {
        event.preventDefault();
        event.stopPropagation();
        choose(String(node.account.id));
      }
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      setQuery("");
      return;
    }
  };

  const option = (node: AccountTreeNode) => {
    const active = String(node.account.id) === value;
    const focused = flatVisible[activeIndex] === node;
    return (
      <button
        key={node.account.id}
        type="button"
        className="account-picker-option"
        aria-pressed={active}
        data-index={flatVisible.indexOf(node)}
        disabled={disabled}
        onMouseEnter={() => setActiveIndex(flatVisible.indexOf(node))}
        onClick={() => choose(String(node.account.id))}
        style={{
          display: "block",
          width: "100%",
          textAlign: "start",
          padding: "0.3rem 0.5rem",
          paddingInlineStart: `${0.5 + node.level * 1.1}rem`,
          border: "none",
          background: active || focused ? "var(--band-strong)" : "transparent",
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
      {selected && !picking ? (
        <div
          ref={chipRef}
          tabIndex={0}
          role="button"
          aria-label={`تغيير ${label} — المختار ${selected.account.code} ${selected.account.name_ar}`}
          title="اضغط لتغيير الحساب — الاختيار الحالي يفضل لحد ما تختار غيره"
          onClick={() => {
            if (disabled) return;
            setQuery("");
            setPicking(true);
            window.setTimeout(() => inputRef.current?.focus(), 0);
          }}
          onKeyDown={(event) => {
            if (disabled) return;
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              setQuery("");
              setPicking(true);
              window.setTimeout(() => inputRef.current?.focus(), 0);
            }
          }}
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
            onClick={(event) => {
              event.stopPropagation();
              setQuery("");
              onChange("");
              setPicking(true);
              window.setTimeout(() => inputRef.current?.focus(), 0);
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
          ref={inputRef}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setActiveIndex(0);
          }}
          onKeyDown={onSearchKeyDown}
          placeholder="ابحث بالكود أو الاسم — ↑/↓ ثم Enter"
          aria-label={`بحث ${label}`}
          aria-controls={`${label}-account-list`}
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
      {selected && picking && (
        <small className="muted">
          الحالي: {selected.account.code} — {selected.account.name_ar} — يفضل لحد ما
          تختار غيره.
        </small>
      )}
      {listOpen && (
      <div
        role="listbox"
        aria-label={label}
        id={`${label}-account-list`}
        ref={listRef}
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
