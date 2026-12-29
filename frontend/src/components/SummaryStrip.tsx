/**
 * شريط ملخّص رقيق: سطر واحد مضغوط فوق الجدول.
 *
 * قرار أحمد (٢٨ ديسمبر ٢٠٢٦): بلوكات البطاقات الكبيرة بتاخد نص الشاشة على
 * محتوى قليل — الجدول هو البطل. الشريط ده هو الشكل الموحّد في كشف الحساب
 * وأعمار الذمم: «عنوان قيمة» متجاورين، خط فاصل رقيق، والقيمة المهمة
 * (الصافي/الإجمالي) أبرز درجة واحدة. على الشاشات الضيقة بيلف سطرين
 * (`flexWrap`) فلا يحتاج تمريرًا أفقيًا.
 */
export interface SummaryStripItem {
  label: string;
  value: string;
  /** القيمة الأبرز (الصافي/الإجمالي) — درجة أكبر واحدة، مش لون جديد. */
  strong?: boolean;
}

export function SummaryStrip({ items, className }: { items: SummaryStripItem[]; className?: string }) {
  return (
    <div
      className={`summary-strip${className ? ` ${className}` : ""}`}
      style={{
        display: "flex",
        flexWrap: "wrap",
        alignItems: "baseline",
        gap: "0.25rem 1.1rem",
        padding: "0.3rem 0.1rem",
        marginBottom: "0.5rem",
        borderBottom: "1px solid #e5e7eb",
        fontSize: "0.85rem",
      }}
    >
      {items.map((item) => (
        <span key={item.label}>
          <span className="muted">{item.label} </span>
          <strong style={item.strong ? { fontSize: "1.05em" } : undefined}>{item.value}</strong>
        </span>
      ))}
    </div>
  );
}
