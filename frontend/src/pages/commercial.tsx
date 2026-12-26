// Shared helpers for the commercial (Phase 2) pages: lookups, priced/Qty
// line editors, and a row-action helper. Pages stay thin on top of these.
import { useEffect, useRef, useState } from "react";
import {
  apiGet,
  apiPostNoBody,
  fmtMoney,
  resolvePrice,
  type Branch,
  type Partner,
  type PriceList,
  type Product,
  type ProductUnit,
  type TreasuryAccount,
} from "../api";
import { useLoad } from "../components/ui";
import { monthEndISO, monthStartISO, todayISO } from "../dates";
import { DateInput } from "../components/DateInput";
import { Button, IconButton } from "../components/Button";
import { DocumentTable } from "../components/DocumentTable";
import { BarcodeLineInput } from "../components/BarcodeLineInput";

export function today(): string {
  return todayISO();
}

export function monthStart(): string {
  return monthStartISO();
}

/** آخر يوم في الشهر الحالي — فترة الإقرار الافتراضية شهر كامل. */
export function monthEnd(): string {
  return monthEndISO();
}

export type LoadResult<T> = ReturnType<typeof useLoad<T>>;

export interface Lookups {
  products: LoadResult<Product[]>;
  branches: LoadResult<Branch[]>;
  customers: LoadResult<Partner[]>;
  suppliers: LoadResult<Partner[]>;
  treasury: LoadResult<TreasuryAccount[]>;
}

export interface LookupOptions {
  /** طلب أصناف التجزئة: يُطفأ لنشاط لا يملك وحدة التجزئة (بند ٢٧) —
   *  الطلب كان يرد 403 «الوحدة غير مفعّلة» فيظهر شريط خطأ أحمر في كل
   *  شاشات النشاط الطبي الخالص. */
  products?: boolean;
  /** الشاشة لها اختيار خزينة خاص بفرع المستند بدل الفرع النشط. */
  treasury?: boolean;
}

export function useLookups(companyId: number | null, options: LookupOptions = {}): Lookups {
  const wantProducts = options.products ?? true;
  const wantTreasury = options.treasury ?? true;
  const products = useLoad<Product[]>(
    () => (wantProducts ? apiGet<Product[]>(`/retail/products/?company=${companyId}`) : Promise.resolve([])),
    [companyId, wantProducts],
  );
  const branches = useLoad<Branch[]>(
    () => apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  const customers = useLoad<Partner[]>(
    () => apiGet<Partner[]>(`/partners/customers/?company=${companyId}`),
    [companyId],
  );
  const suppliers = useLoad<Partner[]>(
    () => apiGet<Partner[]>(`/partners/suppliers/?company=${companyId}`),
    [companyId],
  );
  const treasury = useLoad<TreasuryAccount[]>(
    () => (wantTreasury ? apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`) : Promise.resolve([])),
    [companyId, wantTreasury],
  );
  return { products, branches, customers, suppliers, treasury };
}

/** One editable document line: price = sale price or unit cost. */
export interface PricedLineDraft {
  product: string;
  /** الوحدة التي أُدخل بها السطر (id) — تُملأ أوتوماتيك من الصنف. */
  unit?: string;
  quantity: number;
  unit_price: number;
  tax_rate: number;
  discount_amount: number;
  /** Linked source line id (purchase_order_line / invoice_line). */
  link?: number | null;
  linkLabel?: string;
  /** السعر كتبه المستخدم بيده — لا يُعاد حلّه من قائمة الأسعار. */
  price_manual?: boolean;
  /** تتبع الاستلام (الحزمة ب): رقم التشغيلة + صلاحيتها، أو أرقام السيريال. */
  batch_number?: string;
  expiry_date?: string;
  serial_numbers?: string;
}

export function emptyPricedLine(): PricedLineDraft {
  return {
    product: "",
    quantity: 1,
    unit_price: 0,
    tax_rate: 0,
    discount_amount: 0,
  };
}

/** قيمة رقمية آمنة للعرض: الحقل الفارغ (NaN) يظهر فراغًا لا صفرًا. */
export function inputValue(value: number | undefined | null): number | "" {
  return typeof value === "number" && Number.isFinite(value) ? value : "";
}

/** قراءة حقل رقمي نصي: الفراغ أو غير الرقم يعطي NaN (لا صفر). */
export function readInput(raw: string): number {
  const text = raw.trim();
  return text === "" ? NaN : Number(text);
}

export function pricedLineTotal(l: PricedLineDraft): number {
  const qty = Number.isFinite(l.quantity) ? l.quantity : 0;
  const price = Number.isFinite(l.unit_price) ? l.unit_price : 0;
  const discount = Number.isFinite(l.discount_amount) ? l.discount_amount : 0;
  const tax = Number.isFinite(l.tax_rate) ? l.tax_rate : 0;
  const net = qty * price - discount;
  return net + (net * tax) / 100;
}

/**
 * رسالة خطأ لبند ناقص: سطر بمنتج بلا كمية أو سعر صحيح لا يُسقَط صامتًا.
 * الحقل الفارغ يصل هنا NaN فتُسمّى المشكلة بدل أن يصبح صفرًا.
 */
export function draftLineError(
  lines: {
    product: string;
    quantity: number;
    unit_price?: number;
    tax_rate?: number;
    discount_amount?: number;
  }[],
  opts: { price?: boolean; tax?: boolean } = {},
): string | null {
  for (let i = 0; i < lines.length; i += 1) {
    const l = lines[i];
    if (!l.product) continue;
    if (!Number.isFinite(l.quantity) || l.quantity <= 0) {
      return `السطر ${i + 1}: أدخل كمية أكبر من صفر.`;
    }
    if (
      opts.price &&
      (!Number.isFinite(l.unit_price as number) || (l.unit_price as number) < 0)
    ) {
      return `السطر ${i + 1}: أدخل سعرًا صحيحًا.`;
    }
    if (
      opts.tax &&
      (!Number.isFinite(l.tax_rate as number) ||
        (l.tax_rate as number) < 0 ||
        (l.tax_rate as number) > 100)
    ) {
      return `السطر ${i + 1}: نسبة الضريبة بين 0 و100.`;
    }
    // خصم أكبر من قيمة السطر ينتج إجماليًا سالبًا؛ يُرفض قبل الحفظ بدل أن
    // يُكتشف من رد الخادم أو يمرّ بصمت.
    const lineValue =
      (Number.isFinite(l.quantity) ? l.quantity : 0) *
      (Number.isFinite(l.unit_price as number) ? (l.unit_price as number) : 0);
    const discount = Number.isFinite(l.discount_amount as number)
      ? (l.discount_amount as number)
      : 0;
    if (discount > lineValue) {
      return `السطر ${i + 1}: الخصم ${discount} أكبر من قيمة السطر ${lineValue}.`;
    }
  }
  return null;
}

export function pricedLinesTotal(lines: PricedLineDraft[]): number {
  return lines.reduce((s, l) => s + pricedLineTotal(l), 0);
}

export function PricedLinesEditor({
  lines,
  onChange,
  products,
  priceLabel,
  saleMode,
  showDiscount,
  tracking,
  priceList,
  partner,
  onDate,
  tableLayout = false,
  showTotal = true,
  units,
  barcodeEntry,
}: {
  lines: PricedLineDraft[];
  onChange: (lines: PricedLineDraft[]) => void;
  products: Product[];
  priceLabel: string;
  /** Sale mode defaults the price to sale_price; otherwise purchase_price. */
  saleMode: boolean;
  showDiscount?: boolean;
  /** إظهار حقول التتبع عند الاستلام (تشغيلة/سيريال) — لفواتير الشراء فقط. */
  tracking?: boolean;
  /** قائمة الأسعار المختارة: سعر البند يُحلّ منها لا من سعر المنتج. */
  priceList?: string;
  /** الشريك (عميل/مورّد): يحلّ الخادم سعره الخاص وقائمته الافتراضية. */
  partner?: { id: string; kind: "customer" | "supplier" };
  /** تاريخ المستند: شريحة السعر وقائمته تُحلّ بتاريخه لا بتاريخ اليوم. */
  onDate?: string;
  /** Render compact form lines as a shared table, for invoice screens. */
  tableLayout?: boolean;
  /** Hide the line editor's rollup when a detailed document summary follows. */
  showTotal?: boolean;
  /** وحدات الأصناف: عند تمريرها يظهر عمود «الوحدة» (فاتورة الشراء).
   *  الشاشات التي لا تمررها (أوامر/عروض) تبقى بلا عمود ولا تُرسل وحدة. */
  units?: ProductUnit[];
  /** إدخال بالباركود/الكود + حقول مُعلَّمة لاختصارات الكيبورد (فاتورة الشراء).
   *  لا يُمرَّر في أوامر/عروض/مرتجعات، فتبقى شاشاتها كما هي. */
  barcodeEntry?: { companyId: number | null; onError: (message: string) => void };
}) {
  // آخر نسخة من البنود: حلّ السعر غير متزامن، وكتابة سطر من نسخة قديمة
  // كانت تمحو سطرًا أُضيف في الأثناء (ضغطة «إضافة سطر» أثناء انتظار الخادم).
  const linesRef = useRef(lines);
  linesRef.current = lines;

  const setLine = (i: number, patch: Partial<PricedLineDraft>) =>
    onChange(linesRef.current.map((l, idx) => (idx === i ? { ...l, ...patch } : l)));

  const catalogPrice = (productId: string): number => {
    const p = products.find((x) => String(x.id) === productId);
    if (!p) return 0;
    return Number(
      saleMode ? p.sale_price : (p.purchase_price ?? p.cost_price ?? 0),
    );
  };

  // سعر البند من الخادم بنفس قاعدة الترحيل (قائمة صريحة ← قائمة الشريك ←
  // الافتراضية ← سعر المنتج). اختيار قائمة أسعار في الشاشة كان زينة: المحرر
  // يعبّي سعر الكتالوج دائمًا ويُرسل سعرًا صريحًا، فلا يستخدم الخادم القائمة.
  const resolveLinePrice = async (
    productId: string,
    quantity: number,
  ): Promise<number | null> => {
    if (!productId) return null;
    try {
      return await resolvePrice(
        saleMode ? "SALE" : "PURCHASE",
        productId,
        priceList,
        partner,
        quantity,
        onDate,
      );
    } catch {
      return null;
    }
  };

  // وحدات الصنف: الأساسية أولًا ثم البديلة (كرتونة بمعاملها).
  const unitOptionsFor = (productId: string) => {
    const product = products.find((x) => String(x.id) === productId);
    if (!product) return [] as { id: number; name: string; factor: number }[];
    const options: { id: number; name: string; factor: number }[] = [];
    if (product.base_unit) {
      options.push({ id: product.base_unit, name: product.base_unit_name ?? product.unit ?? "", factor: 1 });
    }
    for (const row of (units ?? []).filter((r) => r.product === product.id && r.is_active !== false)) {
      options.push({ id: row.unit, name: row.unit_name ?? String(row.unit), factor: Number(row.factor) });
    }
    return options;
  };

  // سعر الوحدة: سعرها الخاص إن حُدِّد، وإلا سعر الأساس × المعامل.
  const priceForUnit = (productId: string, unitId: string): number | null => {
    const product = products.find((x) => String(x.id) === productId);
    if (!product || !unitId) return null;
    const row = (units ?? []).find((r) => r.product === product.id && r.unit === Number(unitId));
    if (!row) return saleMode ? Number(product.sale_price ?? 0) : Number(product.purchase_price ?? 0);
    const own = saleMode ? row.sale_price : row.purchase_price;
    if (own != null && own !== "") return Number(own);
    const base = saleMode ? Number(product.sale_price ?? 0) : Number(product.purchase_price ?? 0);
    return Number((base * Number(row.factor)).toFixed(2));
  };

  const pickProduct = (i: number, productId: string) => {
    const p = products.find((x) => String(x.id) === productId);
    // سعر الكتالوج يُكتب فورًا (استجابة الشاشة)، ثم يُستبدل بسعر القائمة أو
    // الشريك حين يصل من الخادم — بلا انتظار يعطّل الكتابة في السطر.
    setLine(i, {
      product: productId,
      unit: p?.base_unit ? String(p.base_unit) : "",
      unit_price: catalogPrice(productId),
      tax_rate: p ? Number(p.tax_rate ?? 0) : 0,
      price_manual: false,
      // تغيير المنتج يقطع الربط بمستند المصدر: بند مرتبط بأمر شراء لا يجوز
      // أن يُرسل بمنتج آخر مع نفس purchase_order_line/invoice_line.
      link: null,
      linkLabel: undefined,
      batch_number: "",
      expiry_date: "",
      serial_numbers: "",
    });
    if (!productId || (!priceList && !partner)) return;
    void resolveLinePrice(productId, linesRef.current[i]?.quantity ?? 1).then(
      (price) => {
        // لا نطمس سعرًا كتبه المستخدم في الأثناء.
        if (price != null && !linesRef.current[i]?.price_manual) {
          setLine(i, { unit_price: price });
        }
      },
    );
  };

  // تغيير قائمة الأسعار أو العميل/المورّد أو تاريخ المستند يغيّر السعر
  // المحلول: تُحلّ البنود غير المعدّلة يدويًا من جديد، وكل سطر بكميته.
  useEffect(() => {
    const targets = linesRef.current
      .map((l, i) => ({ l, i }))
      .filter(({ l }) => l.product && !l.price_manual);
    if (targets.length === 0) return;
    let cancelled = false;
    void (async () => {
      const prices = await Promise.all(
        targets.map(async ({ l, i }) => ({
          i,
          price: await resolveLinePrice(l.product, l.quantity),
        })),
      );
      if (cancelled) return;
      const byIndex = new Map(prices.map((x) => [x.i, x.price]));
      onChange(
        linesRef.current.map((l, idx) => {
          const price = byIndex.get(idx);
          return price != null ? { ...l, unit_price: price } : l;
        }),
      );
    })();
    return () => {
      cancelled = true;
    };
    // يُعاد الحلّ عند تغيير القائمة/الشريك/التاريخ فقط — لا عند كل تعديل سطر.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [priceList, partner?.id, partner?.kind, onDate]);

  if (tableLayout) {
    const columns = [
      { key: "product", label: "المنتج" },
      ...(units ? [{ key: "unit", label: "الوحدة" }] : []),
      { key: "quantity", label: "الكمية" },
      { key: "price", label: priceLabel },
      { key: "tax", label: "ضريبة %" },
      ...(showDiscount ? [{ key: "discount", label: "خصم" }] : []),
      { key: "total", label: "الإجمالي" },
      { key: "action", label: "حذف" },
    ];
    return (
      <div>
        <DocumentTable
          columns={columns}
          className="purchase-invoice-lines-table"
          label="بنود فاتورة الشراء"
        >
          {lines.map((l, i) => {
            const product = products.find((p) => String(p.id) === l.product);
            return (
              <tr key={i} className="invoice-line-row">
                <td className="erp-table-product-cell">
                  {barcodeEntry && (
                    <BarcodeLineInput
                      companyId={barcodeEntry.companyId}
                      lineIndex={i}
                      onPick={(picked) => pickProduct(i, String(picked.id))}
                      onError={barcodeEntry.onError}
                    />
                  )}
                  <select
                    className="erp-table-product-name"
                    data-kbd="product"
                    data-line={i}
                    aria-label="المنتج"
                    title={l.linkLabel}
                    value={l.product}
                    onChange={(e) => pickProduct(i, e.target.value)}
                  >
                    <option value="">— اختر المنتج —</option>
                    {products.map((p) => (
                      <option key={p.id} value={String(p.id)}>
                        {p.name} — {fmtMoney(saleMode ? p.sale_price : (p.purchase_price ?? p.cost_price ?? 0))}
                      </option>
                    ))}
                  </select>
                  {tracking && product?.tracking_mode === "BATCH" && (
                    <details className="erp-table-tracking-details">
                      <summary>التشغيلة والصلاحية</summary>
                      <label>
                        <span>رقم التشغيلة *</span>
                        <input
                          value={l.batch_number ?? ""}
                          onChange={(e) => setLine(i, { batch_number: e.target.value })}
                        />
                      </label>
                      <label>
                        <span>تاريخ الصلاحية</span>
                        <DateInput
                          value={l.expiry_date ?? ""}
                          onChange={(v) => setLine(i, { expiry_date: v })}
                        />
                      </label>
                    </details>
                  )}
                  {tracking && product?.tracking_mode === "SERIAL" && (
                    <details className="erp-table-tracking-details">
                      <summary>أرقام السيريال</summary>
                      <label>
                        <span>أرقام السيريال (مفصولة بفاصلة) *</span>
                        <input
                          value={l.serial_numbers ?? ""}
                          onChange={(e) => setLine(i, { serial_numbers: e.target.value })}
                        />
                      </label>
                    </details>
                  )}
                </td>
                {units && (
                  <td className="erp-table-unit-cell">
                    <select
                      className="erp-table-unit"
                      data-kbd="unit"
                      data-line={i}
                      aria-label="الوحدة"
                      value={l.unit ?? ""}
                      disabled={!l.product || unitOptionsFor(l.product).length <= 1}
                      title="الوحدة تُملأ أوتوماتيك من الصنف؛ تغييرها يغيّر السعر ويحوّل الكمية للمخزون."
                      onChange={(e) => {
                        const nextUnit = e.target.value;
                        const unitPrice = priceForUnit(l.product, nextUnit);
                        setLine(i, {
                          unit: nextUnit,
                          unit_price: unitPrice != null ? unitPrice : l.unit_price,
                          price_manual: false,
                        });
                      }}
                    >
                      {l.product && unitOptionsFor(l.product).length === 0 && <option value="">—</option>}
                      {unitOptionsFor(l.product).map((u) => (
                        <option key={u.id} value={String(u.id)}>
                          {u.name}
                        </option>
                      ))}
                    </select>
                  </td>
                )}
                <td className="erp-table-number-cell">
                  <input
                    className="erp-table-numeric"
                    data-kbd="qty"
                    data-line={i}
                    type="number"
                    min="0"
                    step="0.001"
                    aria-label="الكمية"
                    value={inputValue(l.quantity)}
                    onChange={(e) => {
                      const quantity = readInput(e.target.value);
                      setLine(i, { quantity });
                      if (!l.price_manual && Number.isFinite(quantity)) {
                        void resolveLinePrice(l.product, quantity).then((price) => {
                          if (price != null) setLine(i, { unit_price: price });
                        });
                      }
                    }}
                  />
                </td>
                <td className="erp-table-number-cell">
                  <input
                    className="erp-table-numeric"
                    data-kbd="price"
                    data-line={i}
                    type="number"
                    min="0"
                    step="0.01"
                    aria-label={priceLabel}
                    value={inputValue(l.unit_price)}
                    onChange={(e) =>
                      setLine(i, {
                        unit_price: readInput(e.target.value),
                        price_manual: true,
                      })
                    }
                  />
                </td>
                <td className="erp-table-number-cell">
                  <input
                    className="erp-table-numeric"
                    type="number"
                    min="0"
                    step="0.01"
                    aria-label="نسبة الضريبة"
                    value={inputValue(l.tax_rate)}
                    onChange={(e) => setLine(i, { tax_rate: readInput(e.target.value) })}
                  />
                </td>
                {showDiscount && (
                  <td className="erp-table-number-cell">
                    <input
                      className="erp-table-numeric"
                      type="number"
                      min="0"
                      step="0.01"
                      aria-label="خصم البند"
                      value={inputValue(l.discount_amount)}
                      onChange={(e) => setLine(i, { discount_amount: readInput(e.target.value) })}
                    />
                  </td>
                )}
                <td className="erp-table-total-value erp-table-numeric">
                  {fmtMoney(pricedLineTotal(l))}
                </td>
                <td className="erp-table-action-cell">
                  <IconButton
                    label="حذف السطر"
                    size="sm"
                    className="erp-table-delete"
                    type="button"
                    onClick={() => onChange(lines.filter((_, idx) => idx !== i))}
                    disabled={lines.length === 1}
                  >
                    <svg viewBox="0 0 16 16" aria-hidden="true">
                      <path
                        d="M5.5 2.5h5m-7 2h9m-8 0 .55 8h4.9l.55-8M6.5 6.5v4m3-4v4"
                        fill="none"
                        stroke="currentColor"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth="1.3"
                      />
                    </svg>
                  </IconButton>
                </td>
              </tr>
            );
          })}
        </DocumentTable>
        <Button
          variant="outline-secondary"
          type="button"
          onClick={() => onChange([...lines, emptyPricedLine()])}
        >
          + إضافة سطر
        </Button>
        {showTotal && (
          <div className="total-bar">
            الإجمالي: <strong>{fmtMoney(pricedLinesTotal(lines))}</strong>
          </div>
        )}
      </div>
    );
  }

  return (
    <div>
      {lines.map((l, i) => (
        <div key={i} className="line-row">
          <label className="line-field line-field--product">
            <span>المنتج</span>
            <select
              value={l.product}
              onChange={(e) => pickProduct(i, e.target.value)}
            >
              <option value="">— اختر المنتج —</option>
              {products.map((p) => (
                <option key={p.id} value={String(p.id)}>
                  {p.name} —{" "}
                  {fmtMoney(
                    saleMode
                      ? p.sale_price
                      : (p.purchase_price ?? p.cost_price ?? 0),
                  )}
                </option>
              ))}
            </select>
          </label>
          <label className="line-field">
            <span>الكمية</span>
            <input
              type="number"
              min="0"
              step="0.001"
              value={inputValue(l.quantity)}
              onChange={(e) => {
                const quantity = readInput(e.target.value);
                setLine(i, { quantity });
                // الشريحة تخص (منتج، كمية): تغيير الكمية يعيد حلّ سعر السطر.
                if (!l.price_manual && Number.isFinite(quantity)) {
                  void resolveLinePrice(l.product, quantity).then((price) => {
                    if (price != null) setLine(i, { unit_price: price });
                  });
                }
              }}
            />
          </label>
          <label className="line-field">
            <span>{priceLabel}</span>
            <input
              type="number"
              min="0"
              step="0.01"
              value={inputValue(l.unit_price)}
              onChange={(e) =>
                setLine(i, {
                  unit_price: readInput(e.target.value),
                  price_manual: true,
                })
              }
            />
          </label>
          <label className="line-field">
            <span>ضريبة %</span>
            <input
              type="number"
              min="0"
              step="0.01"
              value={inputValue(l.tax_rate)}
              onChange={(e) =>
                setLine(i, { tax_rate: readInput(e.target.value) })
              }
            />
          </label>
          {showDiscount && (
            <label className="line-field">
              <span>خصم</span>
              <input
                type="number"
                min="0"
                step="0.01"
                value={inputValue(l.discount_amount)}
                onChange={(e) =>
                  setLine(i, { discount_amount: readInput(e.target.value) })
                }
              />
            </label>
          )}
          {tracking &&
            (() => {
              const product = products.find((p) => String(p.id) === l.product);
              if (product?.tracking_mode === "BATCH") {
                return (
                  <>
                    <label className="line-field">
                      <span>رقم التشغيلة *</span>
                      <input
                        value={l.batch_number ?? ""}
                        onChange={(e) =>
                          setLine(i, { batch_number: e.target.value })
                        }
                      />
                    </label>
                    <label className="line-field">
                      <span>تاريخ الصلاحية</span>
                      <DateInput value={l.expiry_date ?? ""} onChange={(v) => setLine(i, { expiry_date: v })} />
                    </label>
                  </>
                );
              }
              if (product?.tracking_mode === "SERIAL") {
                return (
                  <label className="line-field line-field--wide">
                    <span>أرقام السيريال (مفصولة بفاصلة) *</span>
                    <input
                      value={l.serial_numbers ?? ""}
                      onChange={(e) =>
                        setLine(i, { serial_numbers: e.target.value })
                      }
                    />
                  </label>
                );
              }
              return null;
            })()}
          <div className="line-field line-field--total">
            <span>الإجمالي</span>
            <strong className="line-total">
              {fmtMoney(pricedLineTotal(l))}
            </strong>
          </div>
          <Button variant="outline-secondary" size="sm" className="line-field--action" type="button" onClick={() => onChange(lines.filter((_, idx) => idx !== i))}
            disabled={lines.length === 1}
          >
            حذف
          </Button>
          {l.linkLabel && (
            <span className="muted small line-link">{l.linkLabel}</span>
          )}
        </div>
      ))}
      <Button variant="outline-secondary" type="button" onClick={() => onChange([...lines, emptyPricedLine()])}
      >
        + إضافة سطر
      </Button>
      {showTotal && (
        <div className="total-bar">
          الإجمالي: <strong>{fmtMoney(pricedLinesTotal(lines))}</strong>
        </div>
      )}
    </div>
  );
}

export interface QtyLineDraft {
  product: string;
  quantity: number;
}

export function QtyLinesEditor({
  lines,
  onChange,
  products,
}: {
  lines: QtyLineDraft[];
  onChange: (lines: QtyLineDraft[]) => void;
  products: Product[];
}) {
  const setLine = (i: number, patch: Partial<QtyLineDraft>) =>
    onChange(lines.map((l, idx) => (idx === i ? { ...l, ...patch } : l)));
  return (
    <div>
      {lines.map((l, i) => (
        <div key={i} className="line-row">
          <select
            value={l.product}
            onChange={(e) => setLine(i, { product: e.target.value })}
          >
            <option value="">— اختر المنتج —</option>
            {products.map((p) => (
              <option key={p.id} value={String(p.id)}>
                {p.name}
              </option>
            ))}
          </select>
          <input
            type="number"
            min="0"
            step="0.001"
            placeholder="الكمية"
            value={inputValue(l.quantity)}
            onChange={(e) =>
              setLine(i, { quantity: readInput(e.target.value) })
            }
          />
          <Button variant="outline-secondary" size="sm" type="button" onClick={() => onChange(lines.filter((_, idx) => idx !== i))}
            disabled={lines.length === 1}
          >
            حذف
          </Button>
        </div>
      ))}
      <Button variant="outline-secondary" type="button" onClick={() => onChange([...lines, { product: "", quantity: 1 }])}
      >
        + إضافة سطر
      </Button>
    </div>
  );
}

/** Row action bound to a base path, e.g. "/purchasing/orders". */
// الإجراءات التي ترحّل قيودًا أو تعكسها أو تعتمد مستندًا: تأكيد مركزي واحد
// هنا يغطي كل الشاشات التي تستخدم الخطاف، بلا تأكيدات مكرّرة في كل صفحة.
const DOC_ACTION_QUESTIONS: Record<string, string> = {
  post: "ترحيل المستند يرحّل قيوده وحركاته المخزنية/الخزينة نهائيًا",
  reverse: "عكس المستند يرحّل قيدًا عكسيًا ويعيد الآثار كما كانت",
  approve: "اعتماد المستند يجعله نافذًا للمراحل التالية",
  // إجراءات تنفد بضغطة سهو بلا رجعة: كانت تمر فورًا لأن الخريطة تغطي
  // الترحيل والعكس والاعتماد فقط (تقرير 16 ديسمبر، البند ٥/٥).
  cancel: "إلغاء المستند ينهي دورة حياته ولا يُعاد فتحه بعده",
  send: "الإرسال يخرج المستند من مسودتك إلى المورد أو الجهة الأخرى",
  reject: "الرفض قرار نهائي على المستند ولا يُلغى بضغطة أخرى",
  decline: "الرفض قرار نهائي على المستند ولا يُلغى بضغطة أخرى",
  confirm: "التأكيد يثبّت المستند ويمنع الرجوع عنه",
  accept: "الاستلام يثبت استلام الخدمة ويرحّل أثره",
};

export function useDocAction(basePath: string, reload: () => Promise<void>) {
  const [busyId, setBusyId] = useState<number | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const act = async <T = unknown,>(
    id: number,
    action: string,
    label?: string,
  ): Promise<T | null> => {
    const question = DOC_ACTION_QUESTIONS[action];
    if (
      question &&
      !window.confirm(`${question} — ${label ?? `#${id}`}. متابعة؟`)
    )
      return null;
    setBusyId(id);
    setBusyAction(action);
    setError(null);
    try {
      const res = await apiPostNoBody<T>(`${basePath}/${id}/${action}/`);
      await reload();
      return res;
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
      return null;
    } finally {
      setBusyId(null);
      setBusyAction(null);
    }
  };

  const busy = (id: number, action?: string) =>
    busyId === id && (action === undefined || busyAction === action);

  return { busyId, busy, error, act, setError };
}

/** كمية مقروءة: 2.000 ← «2»، و1.250 تبقى «1.25». */
export function formatQty(value: number | string | null | undefined): string {
  const quantity = Number(value ?? 0);
  if (!Number.isFinite(quantity)) return "0";
  return Number.isInteger(quantity)
    ? String(quantity)
    : String(Number(quantity.toFixed(3)));
}

/** One-line summary of document lines, e.g. "صنف أ × 2، صنف ب × 1". */
export function linesSummary(
  lines: { product_name?: string; quantity: number; unit_name?: string }[],
): string {
  if (!lines || lines.length === 0) return "—";
  // الكمية بلا أصفار زائدة: «2» لا «2.000» (والنقطة في سياق عربي تُقرأ فاصل آلاف).
  // ووحدة البند تظهر بجانب الكمية إن وُجدت: «١٠ كرتونة» لا «١٠» فقط.
  return lines
    .map(
      (l) =>
        `${l.product_name ?? "?"} × ${formatQty(l.quantity)}${l.unit_name ? ` ${l.unit_name}` : ""}`,
    )
    .join("، ");
}

export const STATUS_AR: Record<string, string> = {
  DRAFT: "مسودة",
  POSTED: "مرحّلة",
  REVERSED: "معكوسة",
  APPROVED: "معتمدة",
  PARTIAL: "مستلمة جزئيًا",
  RECEIVED: "مستلمة",
  CANCELLED: "ملغاة",
  SENT: "مرسلة",
  ACCEPTED: "مقبولة",
  REJECTED: "مرفوضة",
  EXPIRED: "منتهية",
  CONVERTED: "محوّلة",
  CONFIRMED: "مؤكدة",
  INVOICED: "مفوترة",
  OPEN: "مفتوحة",
  CLOSED: "مغلقة",
  COUNTING: "جارٍ العدّ",
  REVIEW: "بانتظار المراجعة",
  SUBMITTED: "مقدَّمة",
  QUOTED: "وصلت عروض",
  AWARDED: "مُرسّى",
  DECLINED: "مرفوض",
};

export function statusAr(s?: string | null): string {
  if (!s) return "—";
  // الخادم يرسل الحالة بحروف صغيرة (approved) والمفاتيح هنا كبيرة
  // (APPROVED)، فالمطابقة الحرفية كانت تُسقط الترجمة ويظهر النص الإنجليزي
  // في عمود الحالة. التوحيد هنا يغطي كل الشاشات التي تستخدم statusAr.
  return STATUS_AR[String(s).toUpperCase()] ?? s;
}

/** قائمة منسدلة لقوائم الأسعار (بيع/شراء) — تُستخدم في نماذج الفواتير والأوامر. */
export function PriceListSelect({
  companyId,
  kind,
  value,
  onChange,
}: {
  companyId: number | null;
  kind: "SALE" | "PURCHASE";
  value: string;
  onChange: (value: string) => void;
}) {
  const lists = useLoad<PriceList[]>(
    () =>
      apiGet<PriceList[]>(
        `/price_lists/price-lists/?company=${companyId}&kind=${kind}`,
      ),
    [companyId, kind],
  );
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">— سعر المنتج الافتراضي —</option>
      {(lists.data ?? []).map((pl) => (
        <option key={pl.id} value={String(pl.id)}>
          {pl.name}
          {pl.is_default ? " (افتراضية)" : ""}
          {pl.target_display ? ` — ${pl.target_display}` : ""}
        </option>
      ))}
    </select>
  );
}
