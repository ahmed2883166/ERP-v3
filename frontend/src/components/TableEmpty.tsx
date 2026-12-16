// صف «مفيش بيانات» داخل جدول: سطر واحد بنفس ستايل الصف الحالي (مش EmptyState كامل —
// الكامل جوّه خلية بيبقى تقيل بصريًا). النص واحد من مكان واحد.
export function TableEmpty({
  colSpan,
  text = "لا توجد بيانات بعد.",
}: {
  colSpan: number;
  /** نص خاص بالشاشة لما «لا توجد بيانات بعد» مش دقيق (مثلاً «لا يوجد مرضى بعد.»). */
  text?: string;
}) {
  // الصف كامل (<tr><td>) — ويُستدعى مباشرة داخل <tbody> بلا <tr> حوله.
  // كان يُستدعى داخل <tr> في 17 موضعًا فيخرج <tr> جوّه <tr>: HTML غير صالح
  // وتحذير React على كل جدول فارغ.
  return (
    <tr>
      <td colSpan={colSpan} className="muted table-empty-row">
        {text}
      </td>
    </tr>
  );
}
