/**
 * خانة الباركود/الكود داخل سطر الفاتورة.
 *
 * Enter يبحث بالباركود أولًا (مطابقة تامة)، ثم بكود الصنف/اسمه. لو النتيجة
 * أكتر من صنف تظهر قايمة تختار منها بـ↑/↓ ثم Enter — بدل ما تاخد أول نتيجة
 * على طول (قرار أحمد ٢٩/١٢: «أول نتيجة» كانت بتختار الصنف الغلط).
 * النتيجة تُسلَّم للشاشة الأم لتضع الصنف والوحدة والسعر الافتراضي في السطر.
 * الشاشة هي التي تعرف كيف تكتب في بنودها، فلا نسخة ثانية من الحالة هنا.
 */
import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { apiGet, type Product } from "../api";

const MAX_RESULTS = 10;

export function BarcodeLineInput({
  companyId,
  lineIndex,
  disabled,
  onPick,
  onError,
}: {
  companyId: number | null;
  lineIndex: number;
  disabled?: boolean;
  onPick: (product: Product) => void;
  onError: (message: string) => void;
}) {
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  // نتائج البحث لما يكون فيه أكتر من صنف مطابق.
  const [results, setResults] = useState<Product[] | null>(null);
  const [active, setActive] = useState(0);
  const [anchor, setAnchor] = useState<{ top: number; left: number; width: number } | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);

  // القايمة تظهر فوق الجدول (fixed) — خلية السطر بتقص أي عنصر جواها.
  useEffect(() => {
    if (!results) return;
    const update = () => {
      const rect = inputRef.current?.getBoundingClientRect();
      if (!rect) return;
      setAnchor({ top: rect.bottom + 2, left: rect.left, width: rect.width });
    };
    update();
    window.addEventListener("scroll", update, true);
    window.addEventListener("resize", update);
    return () => {
      window.removeEventListener("scroll", update, true);
      window.removeEventListener("resize", update);
    };
  }, [results]);

  useEffect(() => {
    if (!results) return;
    const node = listRef.current?.querySelector<HTMLElement>(`[data-index="${active}"]`);
    node?.scrollIntoView?.({ block: "nearest" });
  }, [active, results]);

  const pick = (product: Product) => {
    onPick(product);
    setValue("");
    setResults(null);
  };

  const resolve = async () => {
    const code = value.trim();
    if (!code || !companyId) return;
    setBusy(true);
    try {
      const byBarcode = await apiGet<Product[]>(
        `/retail/products/?company=${companyId}&barcode=${encodeURIComponent(code)}`,
      );
      const exact = (byBarcode ?? [])[0];
      if (exact) {
        pick(exact);
        return;
      }
      const bySearch = await apiGet<Product[]>(
        `/retail/products/?company=${companyId}&search=${encodeURIComponent(code)}`,
      );
      const found = (bySearch ?? []).slice(0, MAX_RESULTS);
      if (found.length === 0) {
        onError(`لا يوجد صنف بالباركود أو الكود «${code}».`);
        return;
      }
      if (found.length === 1) {
        pick(found[0]);
        return;
      }
      setResults(found);
      setActive(0);
    } catch (err) {
      onError(err instanceof Error ? err.message : "تعذّر البحث عن الصنف");
    } finally {
      setBusy(false);
    }
  };

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (results && results.length > 0) {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        event.stopPropagation();
        setActive((prev) => (prev + 1) % results.length);
        return;
      }
      if (event.key === "ArrowUp") {
        event.preventDefault();
        event.stopPropagation();
        setActive((prev) => (prev - 1 + results.length) % results.length);
        return;
      }
      if (event.key === "Enter") {
        event.preventDefault();
        event.stopPropagation();
        const product = results[active];
        if (product) pick(product);
        return;
      }
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        setResults(null);
        return;
      }
    }
    if (event.key === "Enter") {
      event.preventDefault();
      event.stopPropagation();
      void resolve();
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      setValue("");
      return;
    }
  };

  return (
    <>
      <input
        ref={inputRef}
        className="invoice-barcode-input"
        data-kbd="barcode"
        data-line={lineIndex}
        type="text"
        inputMode="text"
        autoComplete="off"
        dir="ltr"
        aria-label="باركود أو كود الصنف"
        aria-expanded={Boolean(results)}
        placeholder={busy ? "…" : "باركود / كود"}
        value={value}
        disabled={disabled}
        onChange={(event) => {
          setValue(event.target.value);
          if (results) setResults(null);
        }}
        onKeyDown={onKeyDown}
        onBlur={() => {
          window.setTimeout(() => setResults(null), 150);
        }}
      />
      {results && (
        <div
          ref={listRef}
          role="listbox"
          aria-label="نتائج البحث عن الصنف"
          style={{
            position: "fixed",
            top: anchor?.top ?? 0,
            left: anchor?.left ?? 0,
            width: anchor?.width,
            maxHeight: "240px",
            overflowY: "auto",
            border: "1px solid var(--border)",
            borderRadius: "var(--radius-sm)",
            background: "var(--surface)",
            padding: "0.2rem 0",
            zIndex: 1000,
            boxShadow: "0 6px 18px rgba(0, 0, 0, 0.18)",
            direction: "rtl",
          }}
        >
          {results.map((product, index) => (
            <button
              key={product.id}
              type="button"
              data-index={index}
              role="option"
              aria-selected={index === active}
              className="account-picker-option"
              onMouseEnter={() => setActive(index)}
              onClick={() => pick(product)}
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
              {product.sku ? `${product.sku} — ` : ""}
              {product.name}
            </button>
          ))}
        </div>
      )}
    </>
  );
}
