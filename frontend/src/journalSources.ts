// شاشة قيود اليومية: المصدر، رابط المستند الأصلي، وملخص الصف.
//
// الأجزاء هنا خارج الصفحة نفسها لأن مكوّن تفاصيل القيد يستخدمها أيضًا،
// ولا يصح أن يستورد المكوّن الصفحة التي تستورده.
import { fmtMoney } from "./api";

// القيد اليدوي يُخزَّن في الخادم بلا مصدر (`""`)، والفلتر يمرّره باسم
// manual حتى لا تختلط قيمة فارغة في العنوان بغياب الفلتر أصلًا.
export const sourceFilterValue = (value: string) => (value === "" ? "manual" : value);

/** رابط المستند الأصلي لصف قيد — أو null إن لم يكن لنوع مصدره مستند يُفتح. */
export function sourceDocumentUrl(row: {
  source_document_type?: string;
  source_id?: string;
}): string | null {
  if (!row.source_document_type || !row.source_id) return null;
  return `/documents/${row.source_document_type}/${row.source_id}`;
}

export interface JournalTotals {
  debit: number;
  credit: number;
  /** الفرق المطلق بين الطرفين — صفر يعني متوازن. */
  difference: number;
  balanced: boolean;
}

/** إجمالي مدين/دائن القيد من سطوره — حسابًا واحدًا للعرض والفحص. */
export function journalTotals(
  lines: { debit?: number | string | null; credit?: number | string | null }[] | undefined | null,
): JournalTotals {
  let debit = 0;
  let credit = 0;
  for (const line of lines ?? []) {
    debit += Number(line.debit ?? 0) || 0;
    credit += Number(line.credit ?? 0) || 0;
  }
  const difference = Math.abs(debit - credit);
  // نصف قرش: فرق التقريب لا يجعل القيد غير متوازن في الشاشة.
  return { debit, credit, difference, balanced: difference < 0.005 };
}

/** عنوان القيد: رقمه بعد الترحيل، ورقمه المؤقت قبل ذلك. */
export function journalTitle(row: { id: number; number?: string | null; status?: string }): string {
  if (row.number) return `القيد رقم ${row.number}`;
  return row.status === "DRAFT" ? `مسودة قيد #${row.id}` : `قيد #${row.id}`;
}

/** اسم المصدر كما يُعرض: تسميته العربية، ورقم المستند إن وُجد. */
export function journalSourceText(row: {
  source_label?: string;
  source_number?: string;
  source_type?: string;
}): string {
  const label = row.source_label || (row.source_type ? row.source_type : "قيد يدوي");
  return row.source_number ? `${label} — ${row.source_number}` : label;
}

/**
 * نص صف القيد للبحث المحلي في الجدول: الرقم والبيان والمصدر ورقمه وأسماء
 * الحسابات في سطوره — فيجد المستخدم القيد باسم الحساب كما يجده برقمه.
 */
export function journalRowText(row: {
  id: number;
  number?: string | null;
  description?: string;
  source_label?: string;
  source_number?: string;
  source_type?: string;
  lines?: {
    account?: number;
    account_code?: string;
    account_name?: string;
    debit?: number | string;
    credit?: number | string;
  }[];
}): string {
  const parts: string[] = [
    String(row.id),
    row.number ?? "",
    row.description ?? "",
    journalSourceText(row),
    row.source_type ?? "",
  ];
  for (const line of row.lines ?? []) {
    parts.push(line.account_code ?? "", line.account_name ?? "");
    if (Number(line.debit ?? 0) > 0) parts.push(fmtMoney(line.debit));
    if (Number(line.credit ?? 0) > 0) parts.push(fmtMoney(line.credit));
  }
  return parts.filter(Boolean).join(" ");
}
