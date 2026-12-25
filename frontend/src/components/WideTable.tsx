import { useState } from "react";
import { Button } from "./Button";

/**
 * وضع «عرض كل الأعمدة» للتقارير الكثيفة.
 *
 * التقارير المالية فيها أعمدة وسيطة كثيرة (محتجز/عهد/مطالبات/محجوز…).
 * القاعدة: اللي يفضل على الشاشة هو «مين / كام / إمتى» (الاسم والتاريخ
 * والمبلغ الأساسي والصافي)، والوسطاء ينزلوا سطر تفاصيل تحت السجل. ومين
 * عايز يشوف كل حاجة يفتح الوضع العريض: تمرير أفقي مقصود ومعلَّم، مش
 * عمود بيطلع بره الشاشة من غير ما حد يعرف.
 */
export function useWideTable() {
  const [wide, setWide] = useState(false);
  return { wide, toggle: () => setWide((value) => !value) };
}

export function WideTableToggle({
  wide,
  onToggle,
}: {
  wide: boolean;
  onToggle: () => void;
}) {
  return (
    <div className="table-wide-toggle">
      <Button variant="outline-secondary" size="sm" type="button" onClick={onToggle}>
        {wide ? "عرض مختصر" : "عرض كل الأعمدة"}
      </Button>
      {wide ? (
        <span className="muted small">اسحب الجدول أفقيًا لعرض باقي الأعمدة</span>
      ) : null}
    </div>
  );
}

/** سطر التفاصيل: الأعمدة الوسيطة تحت السجل، بنفس ترتيبها. */
export function DetailLine({ items }: { items: Array<[string, string]> }) {
  return (
    <div className="report-detail-row">
      {items.map(([label, value]) => (
        <span key={label}>
          <span className="muted">{label}: </span>
          {value}
        </span>
      ))}
    </div>
  );
}
