import { useLayoutEffect, useState, type RefObject } from "react";
import { fmtMoney } from "./api";

/**
 * أعمدة الأرقام في التقارير المالية.
 *
 * القاعدة (من صاحب البرنامج): الرقم المالي لا يُقصّ ولا يلتصق بجاره.
 * - عرض العمود بيتقاس من أطول رقم موجود فعلاً في الصفحة، مش رقم ثابت.
 * - الرقم الكامل هو المعروض دائمًا: لا اختصار إلى «1.00 مليون». لو ما دخلش
 *   الشاشة، الجدول بيتحرك أفقيًا (‏.table-wrap) بدل ما الرقم يتقص.
 *   (بند ورقة القرار ٦ — الاختصار كان يخفي الرقم الحقيقي عن القارئ.)
 * - على الموبايل (تحت ٧٠٠px) الجدول بيتحول كروت، فالمساحة متاحة للرقم كامل.
 */

/** رقم مختصر للشاشات الضيقة: «1.23 مليار» / «1.23 مليون» / «1.2 ألف». */
export function shortMoney(value: number): string {
  const abs = Math.abs(value);
  if (abs >= 1e9) return `${(value / 1e9).toFixed(2)} مليار`;
  if (abs >= 1e6) return `${(value / 1e6).toFixed(2)} مليون`;
  if (abs >= 1e3) return `${(value / 1e3).toFixed(1)} ألف`;
  return fmtMoney(value);
}

/** عرض نص فعلي بخط الخلية نفسه. */
function textWidthPx(cell: HTMLElement | null, sample: string): number {
  if (!cell) return sample.length * 8;
  const style = window.getComputedStyle(cell);
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d");
  if (!ctx) return sample.length * 8;
  ctx.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
  return ctx.measureText(sample).width;
}

const PADDING = 18; // حشو الخلية الأفقي

export interface NumericColumnsOptions {
  /** حاوية الجدول (.table-wrap) */
  wrapRef: RefObject<HTMLDivElement | null>;
  /** أول خلية رقمية — بيتقاس عليها الخط */
  cellRef: RefObject<HTMLTableCellElement | null>;
  /** كل الأرقام المعروضة (صفوف + إجمالي) */
  values: number[];
  /** عرض الأعمدة غير الرقمية بالبكسل (الكود، النوع…) */
  fixedWidths: number[];
  /** أقل عرض لعمود الاسم */
  minName?: number;
}

export interface NumericColumnsResult {
  /** عرض عمود الاسم (الباقي) */
  nameWidth: string;
  /** عرض العمود الرقمي */
  numWidth: string;
  /** الأرقام معروضة مختصرة */
  compact: boolean;
  /** القيمة كما تُعرض: كاملة أو مختصرة حسب المساحة */
  money: (value: number) => string;
}

export function useNumericColumns({
  wrapRef,
  cellRef,
  values,
  fixedWidths,
  minName = 110,
}: NumericColumnsOptions): NumericColumnsResult {
  const [layout, setLayout] = useState({
    nameWidth: "auto",
    numWidth: "7.25rem",
    compact: false,
  });

  useLayoutEffect(() => {
    // ٢٤px احتياطي: حدود الخلية + شريط التمرير الرأسي. بلاها كان الجدول
    // يطلع ٢٠px بره الحاوية على 1024 (تريلانس).
    const available = Math.max(0, (wrapRef.current?.clientWidth ?? 0) - 24);
    if (!available || values.length === 0) return;
    const cell = cellRef.current;
    const fixed = fixedWidths.reduce((total, width) => total + width, 0);
    const widest = (format: (value: number) => string) =>
      Math.max(0, ...values.map((value) => textWidthPx(cell, format(value))));

    // الأرقام كاملة دائمًا: العمود بيتوسّع على أطول رقم، والجدول بيتحرك
    // أفقيًا لو ما دخلش الشاشة — بدل ما الرقم يتقص إلى «1.00 مليون».
    const compact = false;
    const numWidth = Math.ceil(widest(fmtMoney) + PADDING);
    const name = Math.max(minName, available - fixed - numWidth * values.length - 4);
    const next = {
      nameWidth: `${Math.round(name)}px`,
      numWidth: `${numWidth}px`,
      compact,
    };
    setLayout((prev) =>
      prev.nameWidth === next.nameWidth &&
      prev.numWidth === next.numWidth &&
      prev.compact === next.compact
        ? prev
        : next,
    );
  });

  return {
    ...layout,
    money: (value: number) => (layout.compact ? shortMoney(value) : fmtMoney(value)),
  };
}
