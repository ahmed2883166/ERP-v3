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
  return (
    <tr>
      <td colSpan={colSpan} className="muted table-empty-row">
        {text}
      </td>
    </tr>
  );
}
