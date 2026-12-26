export interface PreviewProduct {
  id: number;
  tax_rate?: number | string | null;
}

export interface PreviewLine {
  product: string;
  quantity: number;
  price: number;
  /** خصم البند (بما فيه خصم قائمة الأسعار وشريحة الكمية) — يقلّل الإيراد وأساس الضريبة. */
  discount_amount?: number;
}

export interface PreviewCustomer {
  discount_percent?: number | string | null;
  discount_fixed?: number | string | null;
}

export interface PreviewAdjustment {
  id: number;
  name: string;
  kind: string;
  calc_type: string;
  value: number | string;
  tax_rate: number | string;
}

export interface PreviewTaxRow {
  rate: number;
  amount: number;
}

export interface SalesInvoiceTotalsPreview {
  subtotal: number;
  discount: number;
  /** صافي البنود بعد الخصم والإضافات/الخصومات وقبل الضريبة (= الإجمالي − الضريبة). */
  beforeTax: number;
  additions: number;
  deductions: number;
  taxTotal: number;
  taxes: PreviewTaxRow[];
  total: number | null;
  exchangeRateMissing: boolean;
}

const cents = (value: number): number => Math.floor(value + 0.500000001);
const finite = (value: number | string | null | undefined): number => {
  const parsed = Number(value ?? 0);
  return Number.isFinite(parsed) ? parsed : 0;
};

function allocateDiscount(subtotals: number[], discount: number): number[] {
  const total = subtotals.reduce((sum, value) => sum + value, 0);
  if (total <= 0 || subtotals.length === 0) return subtotals.map(() => 0);
  const shares = subtotals.map((value) => cents((discount * value) / total));
  let difference = discount - shares.reduce((sum, value) => sum + value, 0);
  if (difference !== 0) {
    const order = subtotals
      .map((value, index) => ({ value, index }))
      .sort((a, b) => b.value - a.value)
      .map(({ index }) => index);
    const step = difference > 0 ? 1 : -1;
    let cursor = 0;
    while (difference !== 0 && cursor < order.length * 1000) {
      const index = order[cursor % order.length];
      if (shares[index] + step >= 0) {
        shares[index] += step;
        difference -= step;
      }
      cursor += 1;
    }
  }
  return shares;
}

/** Preview mirrors backend/retail/services.py compute_doc_totals and
 * compute_invoice_totals, in the invoice currency. It is display-only. */
export function previewSalesInvoiceTotals(args: {
  lines: PreviewLine[];
  products: PreviewProduct[];
  customer?: PreviewCustomer;
  adjustments: PreviewAdjustment[];
  selectedAdjustments: Record<number, string>;
  exchangeRate: number | null;
}): SalesInvoiceTotalsPreview {
  const productById = new Map(args.products.map((product) => [String(product.id), product]));
  const lines = args.lines
    .filter((line) => line.product && Number.isFinite(line.quantity) && line.quantity > 0 && Number.isFinite(line.price) && line.price >= 0)
    .map((line) => ({
      // نفس حساب الخادم: line_total = الكمية × السعر − خصم البند.
      subtotal: Math.max(0, cents(line.quantity * line.price * 100) - cents(finite(line.discount_amount) * 100)),
      rate: Math.max(0, finite(productById.get(line.product)?.tax_rate)),
    }));
  const lineSubtotals = lines.map((line) => line.subtotal);
  const subtotalCents = lineSubtotals.reduce((sum, value) => sum + value, 0);
  const discountPercent = Math.max(0, finite(args.customer?.discount_percent));
  const fixedDiscount = Math.max(0, finite(args.customer?.discount_fixed));
  const discountCents = subtotalCents <= 0
    ? 0
    : discountPercent > 0
      ? Math.min(subtotalCents, cents((subtotalCents * discountPercent) / 100))
      : Math.min(subtotalCents, cents(fixedDiscount * 100));
  const shares = allocateDiscount(lineSubtotals, discountCents);
  const taxByRate = new Map<string, { rate: number; cents: number }>();
  const addTax = (rate: number, amountCents: number) => {
    const key = rate.toFixed(4);
    const existing = taxByRate.get(key);
    taxByRate.set(key, { rate, cents: (existing?.cents ?? 0) + amountCents });
  };
  lines.forEach((line, index) => {
    const taxBase = line.subtotal - (shares[index] ?? 0);
    addTax(line.rate, cents((taxBase * line.rate) / 100));
  });

  const netBeforeAdjustments = subtotalCents - discountCents;
  let additionsCents = 0;
  let deductionsCents = 0;
  let exchangeRateMissing = false;
  for (const item of args.adjustments) {
    if (!(item.id in args.selectedAdjustments)) continue;
    const override = args.selectedAdjustments[item.id];
    let amountCents: number;
    if (override !== "") {
      const parsed = Number(override);
      if (!Number.isFinite(parsed) || parsed < 0) continue;
      amountCents = cents(parsed * 100);
    } else if (item.calc_type === "PERCENT") {
      amountCents = cents((netBeforeAdjustments * Math.max(0, finite(item.value))) / 100);
    } else if (args.exchangeRate != null && args.exchangeRate > 0) {
      amountCents = cents((Math.max(0, finite(item.value)) / args.exchangeRate) * 100);
    } else {
      exchangeRateMissing = true;
      continue;
    }
    const taxRate = Math.max(0, finite(item.tax_rate));
    const taxCents = cents((amountCents * taxRate) / 100);
    addTax(taxRate, item.kind === "DEDUCTION" ? -taxCents : taxCents);
    if (item.kind === "DEDUCTION") deductionsCents += amountCents;
    else additionsCents += amountCents;
  }

  const taxTotalCents = Array.from(taxByRate.values()).reduce((sum, row) => sum + row.cents, 0);
  const totalCents = exchangeRateMissing
    ? null
    : subtotalCents - discountCents + additionsCents - deductionsCents + taxTotalCents;
  return {
    subtotal: subtotalCents / 100,
    discount: discountCents / 100,
    beforeTax: (subtotalCents - discountCents + additionsCents - deductionsCents) / 100,
    additions: additionsCents / 100,
    deductions: deductionsCents / 100,
    taxTotal: taxTotalCents / 100,
    taxes: Array.from(taxByRate.values())
      .map((row) => ({ rate: row.rate, amount: row.cents / 100 }))
      .sort((a, b) => a.rate - b.rate),
    total: totalCents == null ? null : totalCents / 100,
    exchangeRateMissing,
  };
}
