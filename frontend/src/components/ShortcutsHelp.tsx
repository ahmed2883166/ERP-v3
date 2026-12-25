/** قائمة اختصارات شاشة الفاتورة — F1 أو زر «الاختصارات». */
import { useEffect } from "react";

export const INVOICE_SHORTCUTS: { keys: string; label: string }[] = [
  { keys: "F2", label: "خانة الصنف/الباركود — ومسح الباركود في أي مكان يضيف السطر فورًا" },
  { keys: "F3", label: "قائمة العملاء (المورّد في فاتورة الشراء)" },
  { keys: "F4", label: "قائمة الأصناف" },
  { keys: "Enter", label: "الحقل التالي — وفي آخر خانة يضيف سطرًا جديدًا" },
  { keys: "Tab / Shift+Tab", label: "تنقّل بالترتيب المنطقي للحقول" },
  { keys: "+ / −", label: "زيادة/تقليل الكمية" },
  { keys: "Delete", label: "حذف السطر الحالي (وأنت على قائمة الصنف/الوحدة)" },
  { keys: "Esc", label: "إلغاء السطر الحالي (تفريغه)" },
  { keys: "F9", label: "حفظ الفاتورة وترحيلها" },
  { keys: "F1", label: "هذه القائمة" },
  { keys: "Ctrl+K", label: "البحث العام من أي شاشة (أو / حين لا تكتب في خانة)" },
];

export function ShortcutsHelp({ open, onClose }: { open: boolean; onClose: () => void }) {
  // Esc يقفل النافذة مثل أي نافذة فوق الشاشة — خطّاف الشاشة موقوف وهي مفتوحة.
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="kbd-help-backdrop" role="presentation" onClick={onClose}>
      <div
        className="kbd-help"
        role="dialog"
        aria-modal="true"
        aria-label="اختصارات لوحة المفاتيح"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="kbd-help-head">
          <h3>اختصارات لوحة المفاتيح</h3>
          <button type="button" className="kbd-help-close" onClick={onClose} aria-label="إغلاق">
            ×
          </button>
        </div>
        <table className="kbd-help-table">
          <tbody>
            {INVOICE_SHORTCUTS.map((row) => (
              <tr key={row.keys}>
                <th>
                  <kbd>{row.keys}</kbd>
                </th>
                <td>{row.label}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="muted small">
          كل الاختصارات تعمل في الواجهة العربية (RTL) بنفس الترتيب الظاهر على الشاشة.
        </p>
      </div>
    </div>
  );
}
