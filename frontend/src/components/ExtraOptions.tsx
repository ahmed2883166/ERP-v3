// الحقول الثانوية والفلترة الزيادة: مخفية افتراضيًا ورا زرار — تدوس تظهر،
// تقفله تختفي (قاعدة أحمد ٢ يناير، نفس فكرة بلوكات شرائح الضريبة).
//
// القاعدة: البيانات الأساسية تفضل ظاهرة دايمًا، وأي حقل ثانوي أو فلترة زيادة
// تبقى ورا الزرار ده — الشاشة تبقى نضيفة وكل حاجة موجودة. القيم المخفية تفضل
// في حالة الفورم، فالحفظ ما بيتأثرش بالطي.
import { useId, useState, type ReactNode } from "react";

import { Button } from "./Button";

export function ExtraOptions({
  label = "خيارات إضافية",
  children,
  className = "",
  activeCount = 0,
  action,
}: {
  label?: string;
  children: ReactNode;
  className?: string;
  /** زرار إضافي جنب زرار الفلتر (مثال: «كل الموظفين» يمسح الفلترة). */
  action?: ReactNode;
  /** عدد الفلاتر المفعّلة — يظهر جنب الزرار حتى لو البلوك مقفول،
   *  فما ينفعش حد ينسى إن فيه فلتر شغّال وهو مخفي. */
  activeCount?: number;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <>
      <div
        style={{ gridColumn: "1 / -1", display: "flex", gap: "0.5rem", flexWrap: "wrap", alignItems: "center" }}
      >
        {action}
        <Button
          variant="outline-secondary"
          size="sm"
          type="button"
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen((value) => !value)}
        >
          {open ? `إخفاء ${label}` : label}
          {activeCount > 0 ? ` — ${activeCount} مفعّلة` : ""}
        </Button>
      </div>
      {open && (
        <div id={id} className={["form-grid", className].filter(Boolean).join(" ")} style={{ gridColumn: "1 / -1" }}>
          {children}
        </div>
      )}
    </>
  );
}
