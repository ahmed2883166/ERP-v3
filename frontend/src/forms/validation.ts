// تحقق موحّد للفورم: نص عربي واحد لكل حالة، بدل شروط متكررة في كل شاشة.
// كل دالة ترجّع رسالة الخطأ أو null، وfirstError بترجّع أول رسالة.

export function requiredText(value: string | null | undefined, label: string): string | null {
  return (value ?? "").trim() === "" ? `${label}: مطلوب.` : null;
}

export function requiredNumber(
  value: string | number | null | undefined,
  label: string,
  opts: { min?: number; max?: number; integer?: boolean; allowZero?: boolean } = {},
): string | null {
  const raw = typeof value === "string" ? value.trim() : value;
  if (raw === "" || raw === null || raw === undefined) return `${label}: مطلوب.`;
  const num = Number(raw);
  if (!Number.isFinite(num)) return `${label}: رقم غير صحيح.`;
  if (opts.integer && !Number.isInteger(num)) return `${label}: لازم يكون عدد صحيح.`;
  if (!opts.allowZero && num === 0) return `${label}: لازم يكون أكبر من صفر.`;
  if (opts.min !== undefined && num < opts.min) return `${label}: لازم يكون ${opts.min} أو أكثر.`;
  if (opts.max !== undefined && num > opts.max) return `${label}: لازم يكون ${opts.max} أو أقل.`;
  return null;
}

export function firstError(...errors: (string | null | undefined)[]): string | null {
  for (const error of errors) if (error) return error;
  return null;
}

/** حقول مطلوبة قبل ما الزرار يتفعّل: بيرجّع سبب التعطيل بالعربي أو null. */
export function missingReason(
  checks: { label: string; ok: boolean }[],
): string | null {
  const missing = checks.filter((c) => !c.ok).map((c) => c.label);
  return missing.length ? `لسه محتاج: ${missing.join("، ")}.` : null;
}
