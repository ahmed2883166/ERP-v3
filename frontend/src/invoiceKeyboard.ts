/**
 * اختصارات شاشة الفاتورة (بيع وشراء) — «من غير ما ترفع إيدك عن الكيبورد».
 *
 * الفكرة: الشاشة تعلّم حقولها بـ data-kbd (وداخل السطر data-line)، والخطّاف
 * هنا يعمل على DOM الشاشة لا على نسخة ثانية من الحالة. Enter يمشي على
 * ترتيب الحقول في DOM، وهو نفس ترتيب الجدول البصري في RTL — فلا حاجة
 * لقلب الاتجاه في أي مكان.
 *
 * قارئ الباركود يكتب حروفًا سريعة ثم Enter. لو تركنا الحروف تمرّ على عنصر
 * <select> مركز عليه، القائمة تقفز بين الخيارات؛ لذلك نلتقط التسلسل السريع
 * ونبتلع الحروف من ثالث حرف، ثم نسلّم الكود كاملًا عند Enter.
 */
import { useEffect, useRef } from "react";

export type InvoiceKeyboardOptions = {
  /** عدد السطور الحالي — لمعرفة آخر سطر عند إضافة سطر بـEnter. */
  lineCount: number;
  onSave: () => void;
  onAddLine: () => void;
  onClearLine: (index: number) => void;
  onDeleteLine: (index: number) => void;
  onQuantityStep: (index: number, delta: number) => void;
  onBarcode: (code: string) => void;
  onHelp: () => void;
  /** مفتوح الآن مودال (مساعدة/بحث)؟ لا نلتقط مفاتيحه. */
  suspended?: boolean;
};

export const FIELD_SELECTOR = "[data-kbd]";

export function kbdFields(root: ParentNode): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(FIELD_SELECTOR)).filter(
    (el) => !(el as HTMLButtonElement).disabled,
  );
}

/** رقم السطر النشط: من الحقل المركّز عليه، وإلا آخر سطر. */
export function activeLineIndex(fallback: number): number {
  const active = document.activeElement as HTMLElement | null;
  const holder = active?.closest?.("[data-line]") as HTMLElement | null;
  const raw = holder?.dataset.line;
  const value = raw == null ? NaN : Number(raw);
  return Number.isFinite(value) ? value : fallback;
}

/** تركيز حقل بالاسم، واختياريًا داخل سطر محدد. يعيد false لو غير موجود. */
export function focusField(name: string, line?: number): boolean {
  const selector =
    line == null
      ? `[data-kbd="${name}"]`
      : `[data-kbd="${name}"][data-line="${line}"]`;
  const element = document.querySelector<HTMLElement>(selector);
  if (!element) return false;
  element.focus();
  if (element instanceof HTMLInputElement && element.type !== "number") {
    element.select();
  }
  return true;
}

/** Enter: الحقل التالي في ترتيب DOM. "end" = آخر حقل في المستند. */
export function advanceFocus(root: ParentNode): "moved" | "end" {
  const fields = kbdFields(root);
  const index = fields.indexOf(document.activeElement as HTMLElement);
  if (index === -1) return "moved";
  const next = fields[index + 1];
  if (!next) return "end";
  next.focus();
  if (next instanceof HTMLInputElement && next.type !== "number") next.select();
  return "moved";
}

const SCAN_GAP_MS = 60;
const SCAN_MIN_LENGTH = 3;

export function useInvoiceKeyboard(options: InvoiceKeyboardOptions) {
  const optionsRef = useRef(options);
  optionsRef.current = options;

  useEffect(() => {
    let buffer = "";
    let lastAt = 0;

    const onKeyDown = (event: KeyboardEvent) => {
      const current = optionsRef.current;
      if (current.suspended) return;
      const target = event.target as HTMLElement | null;
      const typing =
        !!target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.isContentEditable);
      const line = activeLineIndex(Math.max(current.lineCount - 1, 0));

      // تسلسل قارئ الباركود: حروف متتابعة بفاصل أقل من 60 مللي.
      if (
        !typing &&
        event.key.length === 1 &&
        !event.ctrlKey &&
        !event.metaKey &&
        !event.altKey
      ) {
        const now = performance.now();
        buffer = now - lastAt < SCAN_GAP_MS ? buffer + event.key : event.key;
        lastAt = now;
        if (buffer.length >= SCAN_MIN_LENGTH) {
          // نبتلع الحروف: <select> مركّز عليه كان سيقفز بين خياراته.
          event.preventDefault();
        }
        return;
      }
      if (event.key === "Enter" && buffer.length >= SCAN_MIN_LENGTH) {
        event.preventDefault();
        const code = buffer;
        buffer = "";
        current.onBarcode(code);
        return;
      }

      switch (event.key) {
        case "F1":
          event.preventDefault();
          current.onHelp();
          return;
        case "F2":
          event.preventDefault();
          focusField("barcode", line) || focusField("product", line);
          return;
        case "F3":
          event.preventDefault();
          focusField("partner");
          return;
        case "F4":
          event.preventDefault();
          focusField("product", line);
          return;
        case "F9":
          event.preventDefault();
          current.onSave();
          return;
        case "Escape":
          event.preventDefault();
          buffer = "";
          current.onClearLine(line);
          focusField("barcode", line) || focusField("product", line);
          return;
        case "Delete":
          // داخل حقل كتابة Delete يحذف حرفًا — لا يحذف السطر.
          if (!typing) {
            event.preventDefault();
            current.onDeleteLine(line);
          }
          return;
        case "+":
        case "=":
        case "-":
          if (target?.getAttribute("data-kbd") === "qty") {
            event.preventDefault();
            current.onQuantityStep(line, event.key === "-" ? -1 : 1);
          }
          return;
        case "Enter":
          if (target?.getAttribute("data-kbd") && target.tagName !== "TEXTAREA") {
            event.preventDefault();
            if (advanceFocus(document) === "end") {
              current.onAddLine();
              window.requestAnimationFrame(() => {
                focusField("barcode", current.lineCount) ||
                  focusField("product", current.lineCount);
              });
            }
          }
          return;
        default:
          return;
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);
}
