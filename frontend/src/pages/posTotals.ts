export interface PosCartTotalsLine {
  quantity: number;
  unit_price: number;
  tax_rate: number;
  discount_amount: number;
}

const round2 = (value: number) =>
  Math.round((value + Number.EPSILON) * 100) / 100;

/**
 * Same equation as backend compute_doc_totals: line discounts first,
 * invoice discount distributed proportionally over line nets, then tax
 * per line on its net after its invoice-discount share (cent rounding).
 */
export function computePosTotals(
  cart: PosCartTotalsLine[],
  invoiceDiscount: number,
) {
  const lineNets = cart.map((line) =>
    round2(line.quantity * line.unit_price - (line.discount_amount || 0)),
  );
  const subtotal = round2(
    cart.reduce((sum, line) => sum + line.quantity * line.unit_price, 0),
  );
  const lineDiscounts = round2(
    cart.reduce((sum, line) => sum + (line.discount_amount || 0), 0),
  );
  const netSubtotal = round2(lineNets.reduce((sum, net) => sum + net, 0));
  const discount = round2(invoiceDiscount || 0);
  const lineTotals = cart.map((line, index) => {
    const share =
      netSubtotal > 0 ? round2((lineNets[index] / netSubtotal) * discount) : 0;
    const base = round2(lineNets[index] - share);
    const tax = round2((base * (line.tax_rate || 0)) / 100);
    return round2(base + tax);
  });
  const taxTotal = round2(
    cart.reduce((sum, line, index) => {
      const share =
        netSubtotal > 0
          ? round2((lineNets[index] / netSubtotal) * discount)
          : 0;
      const base = round2(lineNets[index] - share);
      return sum + round2((base * (line.tax_rate || 0)) / 100);
    }, 0),
  );
  const total = round2(netSubtotal - discount + taxTotal);
  return { subtotal, lineDiscounts, taxTotal, total, lineTotals };
}
