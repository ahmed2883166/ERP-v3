// خانة تاريخ موحّدة للبرنامج: تُعرض وتُكتب DD/MM/YYYY بأرقام لاتينية، وتُرجع ISO للـAPI.
//
// لماذا ليست <input type="date">: المتصفح يرسمها بصيغة لغته (mm/dd/yyyy في
// الإنجليزية)، فيرى العميل تاريخًا بصيغة غير مصرية في كل شاشة. هذه خانة نصية
// بنمط ثابت: العرض dd/mm/yyyy دائمًا، والإدخال يقبل / أو - أو . أو بلا فاصل
// (15122026) أو لصق ISO (2026-12-15). القيمة الخارجة دائمًا YYYY-MM-DD أو ""
// — وهي نفس ما يرسله البرنامج للـAPI اليوم، فلا يتغيّر أي استدعاء.
//
// RTL: اتجاه الكتابة داخل الخانة ltr ليبقى ترتيب الأرقام صحيحًا، والمحاذاة
// يمين مثل باقي حقول النموذج، والعنوان العربي حولها يبقى RTL.
// الأرقام لاتينية دائمًا: ما يُكتب بالأرقام الهندية (٠١٢) يُحوَّل لحظة الكتابة.
import { useEffect, useRef, useState } from "react";
import { isoToDMYInput, parseDateInput, toLatinDigits } from "../dates";

export interface DateInputProps {
  /** القيمة بصيغة ISO (YYYY-MM-DD) أو "" — نفس ما يُرسل للـAPI. */
  value: string;
  /** يُستدعى بـISO صالح أو "" فقط؛ لا يخرج منه نص نصف مكتوب. */
  onChange: (iso: string) => void;
  id?: string;
  name?: string;
  /** صنف إضافي على الغلاف (مثل date-input-compact في شريط الفلاتر). */
  className?: string;
  required?: boolean;
  disabled?: boolean;
  /** اسم الخانة لقارئ الشاشة حين لا يكون حولها <label>. */
  ariaLabel?: string;
  placeholder?: string;
  /** زر «اختيار من التقويم» (يفتح تقويم المتصفح ويبقى النص dd/mm/yyyy). */
  withPicker?: boolean;
  /** تلميح الخانة حين يكون للتاريخ معنى خاص في الشاشة (اختياري). */
  title?: string;
  testId?: string;
}

export function DateInput({
  value,
  onChange,
  id,
  name,
  className,
  required,
  disabled,
  ariaLabel,
  // النص الإرشادي عربي: «dd/mm/yyyy» الإنجليزي داخل واجهة عربية كان يقرأ
  // كأنه صيغة أجنبية. الصيغة نفسها لم تتغيّر: يوم/شهر/سنة.
  placeholder = "يوم/شهر/سنة",
  withPicker = true,
  title,
  testId,
}: DateInputProps) {
  const [text, setText] = useState<string>(() => isoToDMYInput(value));
  const [invalid, setInvalid] = useState(false);
  // آخر قيمة أخرجها المكوّن، حتى لا يُعاد ضبط النص أثناء الكتابة حين يعيد
  // الأب تمرير نفس القيمة ("" مثلًا بين حرفين).
  const emitted = useRef<string>(value ?? "");
  const nativeRef = useRef<HTMLInputElement>(null);
  const fieldRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const next = value ?? "";
    if (next === emitted.current) return;
    emitted.current = next;
    setText(isoToDMYInput(next));
    setInvalid(false);
  }, [value]);

  // تاريخ غير صالح كان يُرسل "" بصمت فيمر نموذج مطلوب بلا تاريخ. القيمة
  // المخصصة تمنع الإرسال وتُظهر رسالة المتصفح.
  useEffect(() => {
    fieldRef.current?.setCustomValidity(invalid ? "تاريخ غير صالح — اكتبه بصيغة يوم/شهر/سنة" : "");
  }, [invalid]);

  const emit = (iso: string) => {
    if (iso === emitted.current) return;
    emitted.current = iso;
    onChange(iso);
  };

  const apply = (raw: string) => {
    const latin = toLatinDigits(raw);
    const iso = parseDateInput(latin);
    // تاريخ ISO ملصوق (2026-12-15) يُعرض فورًا بالصيغة المعتمدة dd/mm/yyyy.
    const isoPasted = /^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}$/.test(latin.trim());
    setText(iso && isoPasted ? isoToDMYInput(iso) : latin);
    setInvalid(latin.trim() !== "" && iso === null);
    emit(iso ?? "");
  };

  const handleBlur = () => {
    const iso = parseDateInput(text);
    if (iso) {
      setText(isoToDMYInput(iso));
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

  const isoText = parseDateInput(text) ?? "";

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
        title={title ?? "التاريخ بصيغة يوم/شهر/سنة — مثال: 16/12/2026"}
        aria-invalid={invalid || undefined}
        data-testid={testId}
      />
      {withPicker && (
        <>
          <input
            ref={nativeRef}
            type="date"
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
            aria-label="اختيار التاريخ من التقويم"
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
