/**
 * خانة الباركود/الكود داخل سطر الفاتورة.
 *
 * Enter يبحث بالباركود أولًا (مطابقة تامة)، ثم بكود الصنف/اسمه. النتيجة
 * تُسلَّم للشاشة الأم لتضع الصنف والوحدة والسعر الافتراضي في السطر.
 * الشاشة هي التي تعرف كيف تكتب في بنودها، فلا نسخة ثانية من الحالة هنا.
 */
import { useState } from "react";
import { apiGet, type Product } from "../api";

export function BarcodeLineInput({
  companyId,
  lineIndex,
  disabled,
  onPick,
  onError,
}: {
  companyId: number | null;
  lineIndex: number;
  disabled?: boolean;
  onPick: (product: Product) => void;
  onError: (message: string) => void;
}) {
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);

  const resolve = async () => {
    const code = value.trim();
    if (!code || !companyId) return;
    setBusy(true);
    try {
      const byBarcode = await apiGet<Product[]>(
        `/retail/products/?company=${companyId}&barcode=${encodeURIComponent(code)}`,
      );
      let product = (byBarcode ?? [])[0];
      if (!product) {
        const bySearch = await apiGet<Product[]>(
          `/retail/products/?company=${companyId}&search=${encodeURIComponent(code)}`,
        );
        product = (bySearch ?? [])[0];
      }
      if (!product) {
        onError(`لا يوجد صنف بالباركود أو الكود «${code}».`);
        return;
      }
      onPick(product);
      setValue("");
    } catch (err) {
      onError(err instanceof Error ? err.message : "تعذّر البحث عن الصنف");
    } finally {
      setBusy(false);
    }
  };

  return (
    <input
      className="invoice-barcode-input"
      data-kbd="barcode"
      data-line={lineIndex}
      type="text"
      inputMode="text"
      autoComplete="off"
      dir="ltr"
      aria-label="باركود أو كود الصنف"
      placeholder={busy ? "…" : "باركود / كود"}
      value={value}
      disabled={disabled}
      onChange={(event) => setValue(event.target.value)}
      onKeyDown={(event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          event.stopPropagation();
          void resolve();
        }
        if (event.key === "Escape") {
          event.preventDefault();
          event.stopPropagation();
          setValue("");
        }
      }}
    />
  );
}
