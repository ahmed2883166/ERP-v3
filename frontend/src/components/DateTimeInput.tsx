// خانة تاريخ ووقت موحّدة: تُعرض وتُكتب DD/MM/YYYY HH:MM بأرقام لاتينية و24 ساعة،
// وتُرجع للـAPI نفس الصيغة التي كان يرسلها <input type="datetime-local">
// (YYYY-MM-DDTHH:MM) — فلا يتغيّر أي استدعاء.
//
// لماذا ليست <input type="datetime-local">: المتصفح يرسمها بصيغة لغته
// (mm/dd/yyyy, hh:mm AM/PM في الإنجليزية)، فيرى العميل موعدًا أمريكيًا داخل
// واجهة عربية. هذه خانة نصية بنمط ثابت، ومثل DateInput فيها زر تقويم يفتح
// منتقي المتصفح مع بقاء النص بالصيغة المصرية.
import { useEffect, useRef, useState } from "react";
import { isoToDMYTimeInput, parseDateTimeInput, toLatinDigits } from "../dates";

export interface DateTimeInputProps {
  /** القيمة بصيغة YYYY-MM-DDTHH:MM أو "" — نفس ما يُرسل للـAPI. */
  value: string;
  /** يُستدعى بقيمة صالحة أو "" فقط؛ لا يخرج منه نص نصف مكتوب. */
  onChange: (iso: string) => void;
  id?: string;
  name?: string;
  className?: string;
  required?: boolean;
  disabled?: boolean;
  ariaLabel?: string;
  placeholder?: string;
  /** زر «اختيار من التقويم» (يفتح منتقي المتصفح ويبقى النص مصريًا). */
  withPicker?: boolean;
  title?: string;
  testId?: string;
}

export function DateTimeInput({
  value,
  onChange,
  id,
  name,
  className,
  required,
  disabled,
  ariaLabel,
  placeholder = "يوم/شهر/سنة ساعة:دقيقة",
  withPicker = true,
  title,
  testId,
}: DateTimeInputProps) {
  const [text, setText] = useState<string>(() => isoToDMYTimeInput(value));
  const [invalid, setInvalid] = useState(false);
  const emitted = useRef<string>(value ?? "");
  const nativeRef = useRef<HTMLInputElement>(null);
  const fieldRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const next = value ?? "";
    if (next === emitted.current) return;
    emitted.current = next;
    setText(isoToDMYTimeInput(next));
    setInvalid(false);
  }, [value]);

  useEffect(() => {
    fieldRef.current?.setCustomValidity(
      invalid ? "تاريخ ووقت غير صالحين — اكتبهما بصيغة يوم/شهر/سنة ساعة:دقيقة" : "",
    );
  }, [invalid]);

  const emit = (iso: string) => {
    if (iso === emitted.current) return;
    emitted.current = iso;
    onChange(iso);
  };

  const apply = (raw: string) => {
    const latin = toLatinDigits(raw);
    const iso = parseDateTimeInput(latin);
    const isoPasted = /^\d{4}-\d{1,2}-\d{1,2}[T ]\d{1,2}:\d{1,2}/.test(latin.trim());
    setText(iso && isoPasted ? isoToDMYTimeInput(iso) : latin);
    setInvalid(latin.trim() !== "" && iso === null);
    emit(iso ?? "");
  };

  const handleBlur = () => {
    const iso = parseDateTimeInput(text);
    if (iso) {
      setText(isoToDMYTimeInput(iso));
      setInvalid(false);
      emit(iso);
      return;
    }
    if (text.trim() === "") {
      setInvalid(false);
      emit("");
      return;
    }
    setInvalid(true);
  };

  const isoText = parseDateTimeInput(text) ?? "";

  const openPicker = () => {
    const el = nativeRef.current;
    if (!el) return;
    const picker = el as HTMLInputElement & { showPicker?: () => void };
    if (typeof picker.showPicker === "function") {
      try {
        picker.showPicker();
        return;
      } catch {
        // بعض المتصفحات ترفض الفتح البرمجي؛ نكمل بالتركيز والضغط.
      }
    }
    el.focus();
    el.click();
  };

  return (
    <span
      className={`date-input${invalid ? " date-input-invalid" : ""}${
        className ? ` ${className}` : ""
      }`}
    >
      <input
        ref={fieldRef}
        type="text"
        className="date-input-field"
        dir="ltr"
        inputMode="numeric"
        autoComplete="off"
        id={id}
        name={name}
        value={text}
        onChange={(e) => apply(e.target.value)}
        onBlur={handleBlur}
        placeholder={placeholder}
        required={required}
        disabled={disabled}
        aria-label={ariaLabel}
        title={title ?? "التاريخ والوقت بصيغة يوم/شهر/سنة ساعة:دقيقة — مثال: 29/12/2026 14:30"}
        aria-invalid={invalid || undefined}
        data-testid={testId}
      />
      {withPicker && (
        <>
          <input
            ref={nativeRef}
            type="datetime-local"
            className="date-input-native"
            tabIndex={-1}
            aria-hidden="true"
            value={isoText}
            disabled={disabled}
            onChange={(e) => apply(e.target.value)}
          />
          <button
            type="button"
            className="date-input-picker"
            onClick={openPicker}
            disabled={disabled}
            tabIndex={-1}
            aria-label="اختيار التاريخ والوقت من التقويم"
          >
            <svg
              width="14"
              height="14"
              viewBox="0 0 16 16"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.4"
              aria-hidden="true"
            >
              <rect x="2" y="3" width="12" height="11" rx="2" />
              <path d="M2 6.5h12M5.5 1.8v2.6M10.5 1.8v2.6" />
            </svg>
          </button>
        </>
      )}
    </span>
  );
}
