// منتقي بحث بالكتابة (قرار أحمد ٢٩/١٢): بديل الـ<select> الطويل.
// يبحث بالكود والاسم معًا، ويُستخدم بالكيبورد بالكامل:
// ↑/↓ للتنقل · Enter للاختيار · Esc للمسح · Tab يخرج للخانة اللي بعدها.
// الخانة نفسها لا تختفي بعد الاختيار — التركيز يفضل مكانه فالكيبورد ما ينقطعش.
import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";

export interface SearchOption {
  value: string;
  label: string;
  /** الكود المعروض والبحث به (كود الحساب/الصنف) — اختياري. */
  code?: string;
  /** نص إضافي للبحث فقط (هاتف/رقم ضريبي/نوع) — اختياري. */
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

export function SearchSelect({
  options,
  value,
  onChange,
  label,
  placeholder = "اكتب للبحث بالكود أو الاسم",
  required = false,
  disabled = false,
  emptyLabel = "— بدون —",
  note,
  dataKbd,
  ariaLabel,
  className,
  bare = false,
  inputClassName,
  id,
  dataTestId,
  overlay = "flow",
  hideClear = false,
  dataLine,
  title,
}: {
  options: SearchOption[];
  value: string;
  onChange: (value: string) => void;
  /** عنوان الخانة الظاهر — مطلوب في الوضع العادي، وبيغني عنه ariaLabel في bare. */
  label?: string;
  placeholder?: string;
  required?: boolean;
  disabled?: boolean;
  /** خيار «بدون» — يُعرض أول القائمة حين يُمرَّر. */
  emptyLabel?: string | null;
  note?: string;
  dataKbd?: string;
  ariaLabel?: string;
  /** صنف إضافي للحاوية (تخطيط شاشة الفاتورة مثلًا). */
  className?: string;
  /** بلا حاوية field ولا عنوان — للتركيب داخل label/خلية موجودة. */
  bare?: boolean;
  /** صنف على الخانة نفسها (form-select مثلًا). */
  inputClassName?: string;
  /** معرّف الخانة — لربط <label htmlFor>. */
  id?: string;
  dataTestId?: string;
  /** موضع القائمة: flow داخل التخطيط، أو fixed فوق الجدول (خلية ما تقصّهاش). */
  overlay?: "flow" | "fixed";
  /** إخفاء زر تفريغ الخانة (✕) لما يكون جنبها زر حذف للسطر نفسه. */
  hideClear?: boolean;
  /** رقم السطر لاختصارات الشاشة (data-line). */
  dataLine?: number;
  title?: string;
}) {
  const listId = useId();
  const [query, setQuery] = useState("");
  // false = الخانة بتعرض المختار (كود + اسم)، true = المستخدم بيكتب بحثًا جديدًا.
  // القيمة المحفوظة لا تتمسح بالكتابة — تتغيّر بالاختيار أو بزر × فقط.
  const [typing, setTyping] = useState(false);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  // موضع القائمة لوضع fixed — يُحسب من الخانة نفسها، ويتحدّث مع التمرير.
  const [anchor, setAnchor] = useState<{ top: number; left: number; width: number } | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  // بعد الاختيار نُعيد التركيز لنفس الخانة؛ لا نفتح القائمة تاني بسببها.
  const justChose = useRef(false);
  // مؤقّت إغلاق القايمة بعد فقد التركيز. لازم يتشال عند الـunmount: مؤقّت
  // سايب بعد ما الشاشة تقفل بيضرب على window بعد ما بيئة الاختبار (jsdom)
  // تتشال، فيطلع ReferenceError: window is not defined ويفشل الرن كله.
  const blurTimer = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (blurTimer.current !== null) {
        window.clearTimeout(blurTimer.current);
        blurTimer.current = null;
      }
    },
    [],
  );

  const fieldLabel = ariaLabel ?? label ?? "";
  const selected = options.find((option) => option.value === value) ?? null;
  // نص العرض الثابت: الكود ثم الاسم — «1200 — المخزون».
  const display = selected
    ? selected.code
      ? `${selected.code} — ${selected.label}`
      : selected.label
    : "";

  const filtered = useMemo(() => {
    const needle = normalize(query);
    const base = emptyLabel
      ? [{ value: "", label: emptyLabel }, ...options]
      : options;
    if (!needle) return base.slice(0, 50);
    return base
      .filter((option) =>
        normalize(
          `${option.code ?? ""} ${option.label} ${option.extra ?? ""}`,
        ).includes(needle),
      )
      .slice(0, 50);
  }, [options, query, emptyLabel]);

  useEffect(() => {
    if (!open) return;
    setActive((prev) => (prev >= filtered.length ? 0 : prev));
  }, [filtered, open]);

  // إبقاء الخيار النشط ظاهرًا داخل القائمة.
  useEffect(() => {
    if (!open) return;
    const node = listRef.current?.querySelector<HTMLElement>(
      `[data-index="${active}"]`,
    );
    node?.scrollIntoView?.({ block: "nearest" });
  }, [active, open]);

  useEffect(() => {
    if (!open || overlay !== "fixed") return;
    const update = () => {
      const rect = inputRef.current?.getBoundingClientRect();
      if (!rect) return;
      setAnchor({
        top: rect.bottom + 2,
        left: rect.left,
        width: rect.width,
      });
    };
    update();
    window.addEventListener("scroll", update, true);
    window.addEventListener("resize", update);
    return () => {
      window.removeEventListener("scroll", update, true);
      window.removeEventListener("resize", update);
    };
  }, [open, overlay]);

  const choose = (next: string) => {
    onChange(next);
    setQuery("");
    setTyping(false);
    setOpen(false);
    justChose.current = true;
    inputRef.current?.focus();
    window.setTimeout(() => {
      justChose.current = false;
    }, 0);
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
      setActive(
        (prev) => (prev - 1 + filtered.length) % Math.max(filtered.length, 1),
      );
      return;
    }
    if (event.key === "Enter") {
      // Enter يختار من القائمة؛ لا يترك الحدث يمر لاختصار الشاشة العام.
      if (open && filtered[active]) {
        event.preventDefault();
        event.stopPropagation();
        choose(filtered[active].value);
      }
      return;
    }
    if (event.key === "Escape") {
      // إلغاء البحث: نرجع لعرض القيمة المختارة بدل ما نمسحها.
      event.preventDefault();
      event.stopPropagation();
      setOpen(false);
      setQuery("");
      setTyping(false);
      return;
    }
    if (event.key === "Tab") {
      setOpen(false);
      setQuery("");
      setTyping(false);
      return;
    }
  };

  const inputNode = (
    <input
      ref={inputRef}
      id={id}
      value={typing ? query : display}
      data-kbd={dataKbd}
      data-testid={dataTestId}
      data-line={dataLine}
      data-value={value}
      title={title}
      className={inputClassName}
      type="text"
      autoComplete="off"
      role="combobox"
      aria-expanded={open}
      aria-controls={listId}
      // الاسم المتاح = عنوان الخانة نفسه: هو اللي بيقرأه قارئ الشاشة
      // وبيدور عليه الاختبار، ومفيش <label> مربوط يزاحمه.
      aria-label={fieldLabel}
      placeholder={placeholder}
      disabled={disabled}
      // مطلوب فقط ما دام ما فيه اختيار — الخانة تفضل فاضية بعد الاختيار.
      required={required && !selected}
      style={bare ? { width: "100%", minWidth: 0 } : { flex: 1, minWidth: 0 }}
      onFocus={(event) => {
        // تحديد النص كله: أول حرف يكتبه المستخدم يستبدل العرض ويبدأ بحثًا
        // جديدًا، والقيمة المحفوظة تفضل كما هي لحد ما يختار أو يدوس ×.
        event.currentTarget.select();
        if (justChose.current) return;
        setOpen(true);
      }}
      onChange={(event) => {
        const next = event.target.value;
        // لو الخانة كانت بتعرض المختار، نشيل نص العرض من أول القيمة.
        const typed =
          !typing && display && next.startsWith(display)
            ? next.slice(display.length)
            : next;
        setTyping(true);
        setQuery(typed);
        setOpen(true);
        setActive(0);
      }}
      // نقرة على الخانة تفتح القايمة حتى لو التركيز فيها أصلًا (بعد اختيار
      // سابق مثلًا) — من غير ما تمسح القيمة المعروضة.
      onClick={() => setOpen(true)}
      onKeyDown={onKeyDown}
      onBlur={() => {
        // تأخير بسيط حتى يلحق النقر على الخيار قبل الإغلاق.
        if (blurTimer.current !== null) window.clearTimeout(blurTimer.current);
        blurTimer.current = window.setTimeout(() => {
          blurTimer.current = null;
          setOpen(false);
          setTyping(false);
          setQuery("");
        }, 120);
      }}
    />
  );

  const clearNode = selected && !hideClear && (
    <button
      type="button"
      aria-label={`مسح ${fieldLabel}`}
      title="مسح الاختيار"
      disabled={disabled}
      onClick={() => {
        onChange("");
        setQuery("");
        setTyping(false);
        setOpen(true);
        inputRef.current?.focus();
      }}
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
  );

  const listNode = open && !disabled && (
    <div
      id={listId}
      ref={listRef}
      role="listbox"
      aria-label={`${fieldLabel} — الخيارات`}
      style={
        overlay === "fixed"
          ? {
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
            }
          : {
              maxHeight: "210px",
              overflowY: "auto",
              border: "1px solid var(--border)",
              borderRadius: "var(--radius-sm)",
              background: "var(--surface)",
              padding: "0.2rem 0",
              zIndex: 20,
            }
      }
    >
      {filtered.length === 0 ? (
        <p className="muted" style={{ margin: "0.4rem 0.6rem" }}>
          لا يوجد مطابق.
        </p>
      ) : (
        filtered.map((option, index) => {
          const isActive = index === active;
          const isSelected = option.value === value;
          return (
            <button
              key={`${option.value}-${index}`}
              type="button"
              data-index={index}
              role="option"
              aria-selected={isSelected}
              className="account-picker-option"
              onMouseEnter={() => setActive(index)}
              // الاختيار بالماوس كان بيضيع: mousedown على الخيار بيسحب التركيز
              // من الخانة → onBlur يجدول الإغلاق → والقايمة تتقفل قبل ما
              // onClick يوصل، فيفضل السطر مش متضاف (شكوى أحمد ٢ يناير).
              // منع الـdefault على pointerdown/mousedown يخلّي التركيز في
              // الخانة، فالنقر يوصل كامل. اللمس كمان بيغطّيه pointerdown.
              onPointerDown={(event) => event.preventDefault()}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => choose(option.value)}
              style={{
                display: "block",
                width: "100%",
                textAlign: "start",
                padding: "0.3rem 0.5rem",
                border: "none",
                background: isActive ? "var(--band-strong)" : "transparent",
                fontWeight: isSelected ? 600 : 400,
                color: "var(--text)",
                cursor: "pointer",
                fontSize: "0.85rem",
              }}
            >
              {isSelected ? "✓ " : ""}
              {option.code ? `${option.code} — ` : ""}
              {option.label}
            </button>
          );
        })
      )}
    </div>
  );

  if (bare) {
    return (
      <div style={{ width: "100%", minWidth: 0 }}>
        <div style={{ display: "flex", alignItems: "center", gap: "0.3rem" }}>
          {inputNode}
          {clearNode}
        </div>
        {listNode}
      </div>
    );
  }

  return (
    <div className={className ? `field ${className}` : "field"}>
      <span>
        {fieldLabel}
        {required ? " *" : ""}
      </span>
      <div style={{ display: "flex", alignItems: "center", gap: "0.4rem" }}>
        {inputNode}
        {clearNode}
      </div>

      {listNode}
      {note && <small className="muted">{note}</small>}
    </div>
  );
}
