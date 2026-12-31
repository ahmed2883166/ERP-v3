// خانة وقت موحّدة: 24 ساعة HH:MM بأرقام لاتينية، وتُرجع "HH:MM" كما هو.
//
// لماذا ليست <input type="time">: المتصفح يرسمها بنظام 12 ساعة مع AM/PM في
// اللغات الإنجليزية، وواجهة عربية بتوقيت مصري تقرأ 24 ساعة. الخانة نصية،
// والكتابة بلا فاصل (1430) تُقبل.
import { useEffect, useRef, useState } from "react";
import { isoToTimeInput, parseTimeInput, toLatinDigits } from "../dates";

export interface TimeInputProps {
  /** القيمة "HH:MM" أو "" — نفس ما يُرسل للـAPI. */
  value: string;
  onChange: (time: string) => void;
  id?: string;
  name?: string;
  className?: string;
  required?: boolean;
  disabled?: boolean;
  ariaLabel?: string;
  placeholder?: string;
  title?: string;
  testId?: string;
}

export function TimeInput({
  value,
  onChange,
  id,
  name,
  className,
  required,
  disabled,
  ariaLabel,
  placeholder = "ساعة:دقيقة",
  title,
  testId,
}: TimeInputProps) {
  const [text, setText] = useState<string>(() => isoToTimeInput(value));
  const [invalid, setInvalid] = useState(false);
  const emitted = useRef<string>(value ?? "");
  const fieldRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const next = value ?? "";
    if (next === emitted.current) return;
    emitted.current = next;
    setText(isoToTimeInput(next));
    setInvalid(false);
  }, [value]);

  useEffect(() => {
    fieldRef.current?.setCustomValidity(invalid ? "وقت غير صالح — اكتبه بصيغة 24 ساعة، مثال 14:30" : "");
  }, [invalid]);

  const emit = (time: string) => {
    if (time === emitted.current) return;
    emitted.current = time;
    onChange(time);
  };

  const apply = (raw: string) => {
    const latin = toLatinDigits(raw);
    const parsed = parseTimeInput(latin);
    setText(latin);
    setInvalid(latin.trim() !== "" && parsed === null);
    emit(parsed ?? "");
  };

  const handleBlur = () => {
    const parsed = parseTimeInput(text);
    if (parsed) {
      setText(parsed);
      setInvalid(false);
      emit(parsed);
      return;
    }
    if (text.trim() === "") {
      setInvalid(false);
      emit("");
      return;
    }
    setInvalid(true);
  };

  return (
    <input
      ref={fieldRef}
      type="text"
      className={`date-input-field${className ? ` ${className}` : ""}${
        invalid ? " date-input-invalid" : ""
      }`}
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
      title={title ?? "الوقت بنظام 24 ساعة — مثال: 14:30"}
      aria-invalid={invalid || undefined}
      data-testid={testId}
    />
  );
}
