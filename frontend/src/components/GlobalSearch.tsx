/**
 * البحث العام Ctrl+K (Cmd+K على ماك): لوحة فوق أي شاشة.
 *
 * - debounce 200 مللي، فلا طلب لكل حرف.
 * - الخادم يرجّع النتائج مجمّعة بالنوع وبصلاحية المستخدم؛ الشاشات تُرشَّح
 *   هنا من قوائم المستخدم نفسها (لا شاشة لا يملك صلاحيتها).
 * - أسهم + Enter تنقّل، Esc يقفل، وكل نتيجة تفتح شاشتها ومعها الرقم.
 * - الاختصار يُقرأ بموضع المفتاح (`code`) لا بحرفه: لوحة المفاتيح العربية
 *   تعطي «ن» مكان K، فكان الاختصار يسقط ويفتح المتصفح بحثه هو.
 * - بديلان: Ctrl+Shift+K، و«/» حين لا يكون المؤشر في خانة كتابة.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { apiGet, companyIdOf } from "../api";
import { useAuth } from "../auth";
import { navSearchMatches } from "../nav";
import {
  isSearchShortcut,
  isSlashShortcut,
  isTypingTarget,
  keyboardScreenActive,
} from "../searchShortcut";

export type GlobalSearchItem = {
  kind: string;
  id: number;
  title: string;
  subtitle?: string;
};
type Group = { key: string; label: string; items: GlobalSearchItem[] };
export type SearchScreen = { label: string; path: string };

const DEBOUNCE_MS = 200;

function SearchIcon() {
  return (
    <svg
      className="global-search-icon"
      viewBox="0 0 24 24"
      aria-hidden="true"
      focusable="false"
    >
      <circle cx="11" cy="11" r="7" fill="none" stroke="currentColor" strokeWidth="2" />
      <line
        x1="16.4"
        y1="16.4"
        x2="21"
        y2="21"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
      />
    </svg>
  );
}

/** مسار كل نتيجة — معرفة المسارات تبقى في الواجهة وحدها. */
export function routeForItem(item: GlobalSearchItem): string {
  switch (item.kind) {
    case "customer":
      return `/partners?tab=customers&search=${encodeURIComponent(item.title)}`;
    case "supplier":
      return `/partners?tab=suppliers&search=${encodeURIComponent(item.title)}`;
    case "product":
      return `/retail/products/${item.id}/card`;
    case "sales_invoice":
      return `/retail/invoices/${item.id}`;
    case "purchase_invoice":
      return `/purchasing/invoices/${item.id}`;
    case "journal_entry":
      return `/accounting/journals?search=${encodeURIComponent(item.title)}`;
    case "account":
      return `/accounting/accounts?search=${encodeURIComponent(item.title.split(" — ")[0])}`;
    case "cheque":
      return `/cheques?search=${encodeURIComponent(item.title)}`;
    default:
      return "/";
  }
}

export function GlobalSearch({ screens }: { screens: SearchScreen[] }) {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [groups, setGroups] = useState<Group[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [cursor, setCursor] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const requestId = useRef(0);

  // الالتقاط في مرحلة capture على document: يسبق أي خطّاف آخر على الشاشة،
  // ويوقف انتشار المفتاح فلا يراه المتصفح ولا شاشة الفاتورة.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (isSearchShortcut(event)) {
        event.preventDefault();
        event.stopPropagation();
        setOpen((value) => !value);
        return;
      }
      if (open) {
        // اللوحة مفتوحة: Esc يقفلها وحدها، وبقية المفاتيح للخانة كما هي.
        if (event.key === "Escape") {
          event.preventDefault();
          event.stopPropagation();
          setOpen(false);
        }
        return;
      }
      if (
        isSlashShortcut(event) &&
        !isTypingTarget(event.target) &&
        !keyboardScreenActive()
      ) {
        event.preventDefault();
        event.stopPropagation();
        setOpen(true);
      }
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => document.removeEventListener("keydown", onKeyDown, true);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    setCursor(0);
    window.setTimeout(() => inputRef.current?.focus(), 0);
  }, [open]);

  const trimmed = query.trim();
  useEffect(() => {
    if (!open) return;
    if (trimmed.length < 2 || !companyId) {
      setGroups([]);
      setLoading(false);
      setError(null);
      return;
    }
    const id = requestId.current + 1;
    requestId.current = id;
    setLoading(true);
    const timer = window.setTimeout(() => {
      apiGet<{ groups: Group[] }>(
        `/core/global-search/?company=${companyId}&q=${encodeURIComponent(trimmed)}`,
      )
        .then((payload) => {
          if (requestId.current !== id) return;
          setGroups(payload.groups ?? []);
          setError(null);
        })
        .catch((err: unknown) => {
          if (requestId.current !== id) return;
          setGroups([]);
          setError(err instanceof Error ? err.message : "تعذّر البحث");
        })
        .finally(() => {
          if (requestId.current === id) setLoading(false);
        });
    }, DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [open, trimmed, companyId]);

  const screenMatches = useMemo(() => {
    if (trimmed.length === 0) return [];
    return screens.filter((screen) => navSearchMatches(screen.label, trimmed)).slice(0, 5);
  }, [screens, trimmed]);

  const flat = useMemo(() => {
    const items: { label: string; path: string }[] = screenMatches.map((screen) => ({
      label: screen.label,
      path: screen.path,
    }));
    for (const group of groups) {
      for (const item of group.items) {
        items.push({ label: `${group.label}: ${item.title}`, path: routeForItem(item) });
      }
    }
    return items;
  }, [groups, screenMatches]);

  const go = (path: string) => {
    setOpen(false);
    setQuery("");
    navigate(path);
  };

  if (!open) {
    return (
      <button
        type="button"
        className="global-search-hint"
        onClick={() => setOpen(true)}
        aria-label="بحث عام (Ctrl+K)"
        title="بحث عام — Ctrl+K أو Ctrl+Shift+K أو /"
      >
        <SearchIcon />
        <span className="global-search-hint-text">بحث</span>
        <kbd>Ctrl K</kbd>
      </button>
    );
  }

  return (
    <div className="global-search-backdrop" role="presentation" onClick={() => setOpen(false)}>
      <div
        className="global-search"
        role="dialog"
        aria-modal="true"
        aria-label="بحث عام"
        onClick={(event) => event.stopPropagation()}
      >
        <input
          ref={inputRef}
          className="global-search-input"
          type="search"
          placeholder="ابحث في العملاء، الموردين، الأصناف، الفواتير، القيود، الشيكات، الحسابات، الشاشات…"
          aria-label="نص البحث"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Escape") {
              event.preventDefault();
              setOpen(false);
            } else if (event.key === "ArrowDown") {
              event.preventDefault();
              setCursor((value) => Math.min(value + 1, Math.max(flat.length - 1, 0)));
            } else if (event.key === "ArrowUp") {
              event.preventDefault();
              setCursor((value) => Math.max(value - 1, 0));
            } else if (event.key === "Enter") {
              event.preventDefault();
              const hit = flat[cursor];
              if (hit) go(hit.path);
            }
          }}
        />
        <div className="global-search-results">
          {loading && <p className="muted small">جارٍ البحث…</p>}
          {error && <p className="global-search-error">{error}</p>}
          {!loading && !error && trimmed.length >= 2 && flat.length === 0 && (
            <p className="muted small">لا نتائج مطابقة.</p>
          )}
          {screenMatches.length > 0 && (
            <section className="global-search-group">
              <h4>الشاشات</h4>
              {screenMatches.map((screen) => (
                <button
                  key={screen.path}
                  type="button"
                  className={`global-search-item${flat[cursor]?.path === screen.path ? " is-active" : ""}`}
                  onMouseEnter={() => setCursor(flat.findIndex((f) => f.path === screen.path))}
                  onClick={() => go(screen.path)}
                >
                  <span>{screen.label}</span>
                </button>
              ))}
            </section>
          )}
          {groups.map((group) => (
            <section className="global-search-group" key={group.key}>
              <h4>{group.label}</h4>
              {group.items.map((item) => {
                const path = routeForItem(item);
                return (
                  <button
                    key={`${group.key}-${item.id}`}
                    type="button"
                    className={`global-search-item${flat[cursor]?.path === path ? " is-active" : ""}`}
                    onMouseEnter={() => setCursor(flat.findIndex((f) => f.path === path))}
                    onClick={() => go(path)}
                  >
                    <span>{item.title}</span>
                    {item.subtitle && <small className="muted">{item.subtitle}</small>}
                  </button>
                );
              })}
            </section>
          ))}
        </div>
        <div className="global-search-foot muted small">
          <span>↑ ↓ تنقّل</span>
          <span>Enter فتح</span>
          <span>Esc إغلاق</span>
          <span>Ctrl+K أو / للفتح</span>
        </div>
      </div>
    </div>
  );
}
