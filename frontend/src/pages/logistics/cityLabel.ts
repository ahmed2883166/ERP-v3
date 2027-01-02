// عنوان البلد في كل قائمة اختيار: «بلد — مركز — محافظة».
//
// اسم البلد صار مسموحًا يتكرر في مراكز مختلفة (قرار أحمد ٢ يناير)، فالقائمة
// لازم تعرض مستواه الأعلى عشان المستخدم يفرّق بين «كفر» في طنطا و«كفر» في
// المحلة. البلدان القديمة بلا مركز تظهر باسمها وحدها.
export function cityLabel(row: { name?: string; center_name?: string | null; governorate_name?: string | null }): string {
  return [row.name, row.center_name, row.governorate_name].filter(Boolean).join(" — ");
}
