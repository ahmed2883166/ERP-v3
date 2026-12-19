// ملخص طرف القيد لخانة «البنود» في جدول القيود.
//
// الشاشة كانت تقرأ أول سطر وحده وتكتب «مدين» إن كان له مدين، فتظهر
// «مدين 0.00» في قيود طرفها الأول دائن (أو بلا مبلغ) — رقم يقرأه
// المحاسب كقيد صفري وهو ليس كذلك. القاعدة هنا: نجمع مدين ودائن
// السطور، ونعرض الطرف الذي له قيمة فعلية، وإن كان الاثنان صفرًا نعرض
// «—» بدل صفر مضلّل.
import { fmtMoney } from "./api";

export interface JournalAmountLine {
  debit?: number | string | null;
  credit?: number | string | null;
}

/** «مدين ٥٩٢٥٫٠٠» أو «دائن ٣٠٠٫٠٠» أو «—» لقيد بلا مبالغ. */
export function journalSideLabel(lines: JournalAmountLine[] | undefined | null): string {
  let debit = 0;
  let credit = 0;
  for (const line of lines ?? []) {
    debit += Number(line.debit ?? 0) || 0;
    credit += Number(line.credit ?? 0) || 0;
  }
  if (debit <= 0 && credit <= 0) return "—";
  return debit > 0 ? `مدين ${fmtMoney(debit)}` : `دائن ${fmtMoney(credit)}`;
}
