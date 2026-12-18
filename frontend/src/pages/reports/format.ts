// فورمارترات الأرقام غير المالية في التقارير: الكمية والنسبة.
// القاعدة (docs/ui-table-standard-ar.md): كل خلية رقمية تحمل `num`، لكن `num`
// يعني «محاذاة وأرقام جدولية» لا «فلوس». الفلوس لها fmtMoney، والكميات ٣ خانات
// عشرية بفاصلة آلاف، والنسب خانة عشرية وعلامة %.
export function fmtQty(value: number | string | null | undefined): string {
  const n = typeof value === "string" ? parseFloat(value) : value;
  if (n == null || !Number.isFinite(n)) return "—";
  return n.toLocaleString("en-US", { minimumFractionDigits: 3, maximumFractionDigits: 3 });
}

/** نسبة مئوية: علامة + للموجب، وخانتان عشريتان (نفس عُرف شاشات البرنامج واختباراتها). */
export function fmtPct(value: number | string | null | undefined, digits = 2): string {
  const n = typeof value === "string" ? parseFloat(value) : value;
  if (n == null || !Number.isFinite(n)) return "—";
  const body = n.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
  return `${n > 0 ? "+" : ""}${body}%`;
}
