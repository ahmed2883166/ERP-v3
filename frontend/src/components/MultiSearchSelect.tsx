// منتقي بحث متعدد (٣٠/١٢): بديل الـ<select multiple> — شرائح للمختارين
// وخانة بحث تحتها، والاختيار بالماوس أو بالكيبورد (↑/↓/Enter، وBackspace
// بيشيل آخر شريحة). نفس تطبيع البحث العربي المستخدم في SearchSelect.
import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";

export interface MultiSearchOption {
  value: string;
  label: string;
  /** كود أو أي نص إضافي يُبحث به. */
  code?: string;
  extra?: string;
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

export function MultiSearchSelect({
  label,
  values,
  onChange,
  options,
  placeholder = "اكتب اسم المورّد أو كوده",
  disabled = false,
  note,
  ariaLabel,
  className,
}: {
  label?: string;
  values: string[];
  onChange: (values: string[]) => void;
  options: MultiSearchOption[];
  placeholder?: string;
  disabled?: boolean;
  note?: string;
  ariaLabel?: string;
  className?: string;
}) {
  const listId = useId();
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const fieldLabel = ariaLabel ?? label ?? "";

  const chosen = useMemo(
    () => values.map((value) => options.find((option) => option.value === value) ?? { value, label: value }),
    [values, options],
  );

  const filtered = useMemo(() => {
    const needle = normalize(query);
    const rest = options.filter((option) => !values.includes(option.value));
    if (!needle) return rest.slice(0, 50);
    return rest
      .filter((option) =>
        normalize(`${option.code ?? ""} ${option.label} ${option.extra ?? ""}`).includes(needle),
      )
      .slice(0, 50);
  }, [options, values, query]);

  useEffect(() => {
    if (!open) return;
    setActive((prev) => (prev >= filtered.length ? 0 : prev));
  }, [filtered, open]);

  useEffect(() => {
    if (!open) return;
    const node = listRef.current?.querySelector<HTMLElement>(`[data-index="${active}"]`);
    node?.scrollIntoView?.({ block: "nearest" });
  }, [active, open]);

  const add = (value: string) => {
    if (!value || values.includes(value)) return;
    onChange([...values, value]);
    setQuery("");
    setOpen(true);
    inputRef.current?.focus();
  };

  const remove = (value: string) => {
    onChange(values.filter((item) => item !== value));
    inputRef.current?.focus();
  };

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (!open) {
        setOpen(true);
        setActive(0);
        return;
      }
      setActive((prev) => (prev + 1) % Math.max(filtered.length, 1));
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      if (!open) {
        setOpen(true);
        setActive(0);
        return;
      }
      setActive((prev) => (prev - 1 + filtered.length) % Math.max(filtered.length, 1));
      return;
    }
    if (event.key === "Enter") {
      if (open && filtered[active]) {
        event.preventDefault();
        event.stopPropagation();
        add(filtered[active].value);
      }
      return;
    }
    if (event.key === "Backspace" && !query && values.length > 0) {
      // مسح آخر شريحة من الكيبورد — بدون ماوس.
      event.preventDefault();
      remove(values[values.length - 1]);
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      setOpen(false);
      setQuery("");
    }
  };

  return (
    <div className={className ? `field ${className}` : "field"}>
      {label && <span>{label}</span>}

      {chosen.length > 0 && (
        <div style={{ display: "flex", flexWrap: "wrap", gap: "0.3rem" }}>
          {chosen.map((option) => (
            <span
              key={option.value}
              className="badge"
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: "0.35rem",
                border: "1px solid var(--border-strong)",
                borderRadius: "var(--radius-sm)",
                background: "var(--surface)",
                color: "var(--text)",
                padding: "0.15rem 0.4rem",
                fontSize: "0.82rem",
              }}
            >
              {option.code ? `${option.code} — ` : ""}
              {option.label}
              <button
                type="button"
                aria-label={`إزالة ${option.label}`}
                title="إزالة"
                disabled={disabled}
                onClick={() => remove(option.value)}
                style={{
                  border: "none",
                  background: "transparent",
                  color: "var(--muted)",
                  cursor: disabled ? "not-allowed" : "pointer",
                  fontSize: "0.9rem",
                  lineHeight: 1,
                  padding: "0 0.1rem",
                }}
              >
                ✕
              </button>
            </span>
          ))}
        </div>
      )}

      <input
        ref={inputRef}
        value={query}
        data-value={values.join(",")}
        type="text"
        autoComplete="off"
        role="combobox"
        aria-expanded={open}
        aria-controls={listId}
        aria-label={fieldLabel}
        placeholder={placeholder}
        disabled={disabled}
        onClick={() => setOpen(true)}
        onFocus={() => setOpen(true)}
        onChange={(event) => {
          setQuery(event.target.value);
          setOpen(true);
          setActive(0);
        }}
        onKeyDown={onKeyDown}
        onBlur={() => window.setTimeout(() => setOpen(false), 120)}
      />

      {open && !disabled && (
        <div
          id={listId}
          ref={listRef}
          role="listbox"
          aria-label={`${fieldLabel} — الخيارات`}
          style={{
            maxHeight: "210px",
            overflowY: "auto",
            border: "1px solid var(--border)",
            borderRadius: "var(--radius-sm)",
            background: "var(--surface)",
            padding: "0.2rem 0",
            zIndex: 20,
          }}
        >
          {filtered.length === 0 ? (
            <p className="muted" style={{ margin: "0.4rem 0.6rem" }}>
              لا يوجد مطابق.
            </p>
          ) : (
            filtered.map((option, index) => (
              <button
                key={option.value}
                type="button"
                data-index={index}
                role="option"
                aria-selected={index === active}
                className="account-picker-option"
                onMouseEnter={() => setActive(index)}
                onClick={() => add(option.value)}
                style={{
                  display: "block",
                  width: "100%",
                  textAlign: "start",
                  padding: "0.3rem 0.5rem",
                  border: "none",
                  background: index === active ? "var(--band-strong)" : "transparent",
                  color: "var(--text)",
                  cursor: "pointer",
                  fontSize: "0.85rem",
                }}
              >
                {option.code ? `${option.code} — ` : ""}
                {option.label}
              </button>
            ))
          )}
        </div>
      )}
      {note && <small className="muted">{note}</small>}
    </div>
  );
}
