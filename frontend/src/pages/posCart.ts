/**
 * حمولة سلة نقطة البيع — بلا أسعار ولا ضريبة.
 *
 * السعر والنسبة يحسبهما السيرفر من كتالوج الأصناف (IS-01)، فلا تُرسل
 * unit_price ولا tax_rate في بنود السلة. تعديل السعر مسار صريح منفصل
 * (price_overrides) لحامل retail:approve فقط.
 */

export interface PosCartLine {
  product: { id: number; name: string; sale_price: string | number; tax_rate?: string | number | null };
  quantity: number;
  /** السعر المعتمد يدويًا (فقط عند حامل retail:approve)، وإلا undefined. */
  override_price?: number;
  /** نسبة ضريبة معتمدة يدويًا مع السعر، وإلا undefined. */
  override_tax_rate?: number;
  discount_amount: number;
  /** التشغيلة المختارة للصنف المتتبع بالتشغيلة. */
  batch?: number | null;
  /** أرقام السيريالات المختارة للصنف المتتبع بالسيريال (بعدد الكمية). */
  serial_numbers?: string[];
}

export interface PosSaleItem {
  product: number;
  quantity: number;
  discount_amount: number;
  batch?: number;
  serial_numbers?: string[];
}

export interface PosPriceOverride {
  product: number;
  unit_price: number;
  tax_rate?: number;
}

/** بنود السلة كما يرسلها السيرفر: صنف وكمية وخصم بند فقط. */
export function buildPosItems(cart: PosCartLine[]): PosSaleItem[] {
  return cart.map((line) => {
    const row: PosSaleItem = {
      product: line.product.id,
      quantity: line.quantity,
      discount_amount: line.discount_amount || 0,
    };
    // الأصناف المتتبعة فقط تحمل تشغيلة/سيريالات؛ غير المتتبع يبقى كما كان.
    if (line.batch !== undefined && line.batch !== null) row.batch = line.batch;
    if (line.serial_numbers && line.serial_numbers.length > 0) row.serial_numbers = line.serial_numbers;
    return row;
  });
}

/** تعديلات السعر المعتمدة فقط — سلة بلا تعديل تعطي قائمة فارغة. */
export function buildPriceOverrides(cart: PosCartLine[]): PosPriceOverride[] {
  return cart
    .filter((line) => line.override_price !== undefined && line.override_price !== null)
    .map((line) => {
      const row: PosPriceOverride = {
        product: line.product.id,
        unit_price: line.override_price as number,
      };
      if (line.override_tax_rate !== undefined && line.override_tax_rate !== null) {
        row.tax_rate = line.override_tax_rate;
      }
      return row;
    });
}

/** كمية صحيحة أكبر من صفر — الإدخال الغلط لا يصل للسلة أصلًا (FE-07). */
export function normalizeQuantity(value: number): number {
  if (!Number.isFinite(value)) return 1;
  const whole = Math.trunc(value);
  return whole < 1 ? 1 : whole;
}

/** خصم بند غير سالب ولا يتجاوز قيمة البند. */
export function normalizeLineDiscount(value: number, lineGross: number): number {
  if (!Number.isFinite(value) || value < 0) return 0;
  return value > lineGross ? lineGross : value;
}

/** خصم فاتورة غير سالب ولا يتجاوز صافي البنود. */
export function normalizeInvoiceDiscount(value: number, netSubtotal: number): number {
  if (!Number.isFinite(value) || value < 0) return 0;
  return value > netSubtotal ? netSubtotal : value;
}

/** هل البند مخالف للكتالوج؟ أي فرق في السعر أو النسبة يحتاج مسار التعديل. */
export function lineDiffersFromCatalog(line: PosCartLine): boolean {
  if (line.override_price !== undefined && line.override_price !== null) return true;
  return line.override_tax_rate !== undefined && line.override_tax_rate !== null;
}
