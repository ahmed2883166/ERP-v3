// بحث محلي داخل الجدول: يفلتر الصفوف المحمّلة في الصفحة نفسها.
//
// البحث في شريط الفلاتر يذهب للخادم (ويحتاج ضغطة/انتظار)، أما هنا فالسؤال
// «فين الفاتورة اللي شفتها دلوقتي؟» — الصفوف محمّلة أصلًا، فالفلترة فورية
// بلا رحلة شبكة مع كل حرف. المقارنة عربية متسامحة: التشكيل والهمزات
// والتاء المربوطة لا تفرق، والرقم يطابق داخل النص (1234 = 1,234.00 =
// INV-1234)، لأن أرقام المستندات تُكتب في البرنامج بفواصل وأحيانًا بلاحقة.
import type { ReactNode } from "react";

const TASHKEEL = /[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]/g;
const ARABIC_DIGITS = /[\u0660-\u0669]/g;

/** تطبيع نص عربي للمقارنة: بلا تشكيل ولا تطويل، همزات وألف مقصورة موحّدة. */
export function normalizeArabic(value: string): string {
  return (value ?? "")
    .replace(TASHKEEL, "")
    .replace(/\u0640/g, "")
    .replace(/[\u0623\u0625\u0622\u0671]/g, "\u0627")
    .replace(/\u0649/g, "\u064A")
    .replace(/\u0629/g, "\u0647")
    .replace(/\u0624/g, "\u0648")
    .replace(/\u0626/g, "\u064A")
    .replace(/\s+/g, " ")
    .trim()
    .toLowerCase();
}

/** الأرقام العربية الهندية (٠١٢…) إلى لاتينية، فيطابق ما يكتبه المستخدم. */
export function normalizeDigits(value: string): string {
  return (value ?? "").replace(ARABIC_DIGITS, (digit) =>
    String(digit.charCodeAt(0) - 0x0660),
  );
}

const hasDigit = (value: string) => /[0-9]/.test(value);

/**
 * هل يطابق النصُّ كلمةَ البحث؟
 * نص فارغ = يطابق كل شيء (البحث الممسوح يرجع كل الصفوف).
 */
export function textMatches(haystack: string, query: string): boolean {
  const needle = normalizeArabic(normalizeDigits(query));
  if (!needle) return true;
  const text = normalizeArabic(normalizeDigits(haystack));
  if (text.includes(needle)) return true;
  if (!hasDigit(needle)) return false;
  // رقم: نقارن الأرقام وحدها بعد حذف الفواصل والرموز، فـ«1234» يجد
  // «1,234.00» و«INV-1234» و«١٢٣٤».
  const digits = needle.replace(/[^0-9]/g, "");
  if (!digits) return false;
  return text.replace(/[^0-9]/g, "").includes(digits);
}

/** نص خلية React (نص/رقم/عنصر/قائمة) — أساس البحث في الجداول الموحّدة. */
export function nodeText(node: ReactNode): string {
  if (node === null || node === undefined || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(nodeText).join(" ");
  if (typeof node === "object" && "props" in (node as { props?: { children?: ReactNode } })) {
    return nodeText((node as { props?: { children?: ReactNode } }).props?.children);
  }
  return "";
}

/** فلترة الصفوف بنص الصف المستخرج — بلا تغيير في ترتيب الصفوف الباقية. */
export function filterRows<T>(
  rows: T[],
  query: string,
  textOf: (row: T) => string,
): T[] {
  if (!query.trim()) return rows;
  return rows.filter((row) => textMatches(textOf(row), query));
}

/** خانة بحث صغيرة فوق الجدول، بعدّاد «المعروض من الإجمالي» وزر مسح. */
export function TableSearch({
  value,
  onChange,
  placeholder = "ابحث في الجدول…",
  shown,
  total,
  label,
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  /** عدد الصفوف المعروضة بعد الفلترة. */
  shown: number;
  /** إجمالي الصفوف المحمّلة. */
  total: number;
  /** اسم الجدول لقارئ الشاشة، مثال «قيود اليومية». */
  label?: string;
}) {
  const active = value.trim() !== "";
  return (
    <div
      className="table-search"
      style={{
        display: "flex",
        gap: "0.5rem",
        alignItems: "center",
        flexWrap: "wrap",
        marginBottom: "0.5rem",
      }}
    >
      <span aria-hidden="true" style={{ opacity: 0.65 }}>
        🔍
      </span>
      <input
        type="search"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
        aria-label={label ? `بحث في ${label}` : "بحث في الجدول"}
        style={{ flex: "0 1 20rem", minWidth: "12rem" }}
      />
      {active && (
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          onClick={() => onChange("")}
        >
          مسح البحث
        </button>
      )}
      <span className="muted small">
        {active ? `${shown} من ${total}` : `${total} صف`}
      </span>
    </div>
  );
}
