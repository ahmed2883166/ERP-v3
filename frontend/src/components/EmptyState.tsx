// حالة فراغ موحّدة لكل الشاشات: عنوان + وصف + زرار مقترح اختياري.
// القاعدة: مفيش شاشة تكتب رسالة فراغ بإيدها — كلها من هنا، عشان النص
// والشكل ما يختلفوش من شاشة لشاشة، وأي تحسين يظهر في كل مكان مرة واحدة.
import type { ReactNode } from "react";

export function EmptyState({
  title,
  description,
  action,
}: {
  /** السطر الأول: ماذا ينقص («لا توجد أصول بعد»). */
  title: string;
  /** سطر توضيحي: الخطوة اللي تفتح الشاشة («اضغط + أصل جديد…»). */
  description?: ReactNode;
  /** زرار مقترح (Link أو button) — اختياري. */
  action?: ReactNode;
}) {
  return (
    <div className="empty-state">
      <p className="empty-state-title">{title}</p>
      {description && <p className="muted">{description}</p>}
      {action}
    </div>
  );
}
