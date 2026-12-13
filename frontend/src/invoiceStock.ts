/** أرصدة الفرع لكل صنف + نص تحذير المخزون في سطر الفاتورة.
 *
 *  التحذير إعلامي فقط: يظهر وقت كتابة السطر ولا يمنع الحفظ — المنع
 *  يبقى عند الترحيل حيث تُخصم الكميات فعليًا.
 */

export interface StockRow {
  product: number;
  quantity: string | number;
}

export function availableByProduct(rows: StockRow[]): Map<number, number> {
  const map = new Map<number, number>();
  for (const row of rows) {
    const key = Number(row.product);
    if (!Number.isFinite(key)) continue;
    map.set(key, (map.get(key) ?? 0) + Number(row.quantity ?? 0));
  }
  return map;
}

export function stockWarning(available: number, quantity: number): string | null {
  if (!Number.isFinite(quantity) || quantity <= 0) return null;
  if (available >= quantity) return null;
  return `المتاح ${available} فقط — الكمية أكبر من المخزون`;
}
