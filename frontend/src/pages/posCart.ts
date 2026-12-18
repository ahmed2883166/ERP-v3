/**
 * حمولة سلة نقطة البيع — بلا أسعار ولا ضريبة.
 *
 * السعر والنسبة يحسبهما السيرفر من كتالوج الأصناف (IS-01)، فلا تُرسل
 * unit_price ولا tax_rate في بنود السلة. تعديل السعر مسار صريح منفصل
 * (price_overrides) لحامل retail:approve فقط.
 */

export interface PosCartLine {
  product: {
    id: number;
    name: string;
    sale_price: string | number;
    tax_rate?: string | number | null;
    tracking_mode?: string;
  };
  quantity: number;
  /** السعر المعتمد يدويًا (فقط عند حامل retail:approve)، وإلا undefined. */
  override_price?: number;
  /** نسبة ضريبة معتمدة يدويًا مع السعر، وإلا undefined. */
  override_tax_rate?: number;
  discount_amount: number;
  /** تشغيلة مختارة لصنف متتبع بالتشغيلة (Batch). */
  batch?: number;
  /** رقم التشغيلة كما يظهر في السلة. */
  batch_label?: string;
  /** اختيار التوزيع حسب أقرب صلاحية من المخزن وقت البيع. */
  auto_batch?: boolean;
  /** سيريالات مختارة لصنف متتبع بالسيريال — عددها = الكمية. */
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

/** بنود السلة كما يرسلها السيرفر: صنف وكمية وخصم بند، مع تتبع التشغيلة/السيريال. */
export function buildPosItems(cart: PosCartLine[]): PosSaleItem[] {
  return cart.map((line) => {
    const item: PosSaleItem = {
      product: line.product.id,
      quantity: line.quantity,
      discount_amount: line.discount_amount || 0,
    };
    if (line.batch) item.batch = line.batch;
    if (line.serial_numbers && line.serial_numbers.length > 0) {
      item.serial_numbers = [...line.serial_numbers];
    }
    return item;
  });
}

/** بنود المعاينة: بلا تشغيلة، ومع السيريالات.

 *  معاينة الإجماليات لا تعرف فرع الجلسة، وبند بتشغيلة بلا فرع ترفضه
 *  خدمة الخادم — فتُحذف التشغيلة من المعاينة. السيريالات تبقى لأن
 *  الخادم يتحقق من عددها مقابل الكمية حتى في المعاينة.
 */
export function buildPosPreviewItems(cart: PosCartLine[]): PosSaleItem[] {
  return cart.map((line) => {
    const item: PosSaleItem = {
      product: line.product.id,
      quantity: line.quantity,
      discount_amount: line.discount_amount || 0,
    };
    if (line.serial_numbers && line.serial_numbers.length > 0) {
      item.serial_numbers = [...line.serial_numbers];
    }
    return item;
  });
}

/** بنود متتبعة بلا اختيار تشغيلة/سيريالات — تمنع البيع قبل الإرسال. */
export function linesMissingTracking(cart: PosCartLine[]): PosCartLine[] {
  return cart.filter((line) => {
    const mode = line.product.tracking_mode;
    if (mode === "BATCH") return !line.batch && !line.auto_batch;
    if (mode === "SERIAL") return (line.serial_numbers ?? []).length !== line.quantity;
    return false;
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

/**
 * كمية أكبر من صفر بثلاث خانات عشرية — نفس دقة الخادم (Decimal 3 منازل).
 * كان الاقتطاع لعدد صحيح يمنع بيع 0.5 كجم من الشاشة رغم قبول الخادم لها.
 */
export function normalizeQuantity(value: number): number {
  if (!Number.isFinite(value)) return 1;
  const rounded = Math.round(value * 1000) / 1000;
  return rounded < 0.001 ? 0.001 : rounded;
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
