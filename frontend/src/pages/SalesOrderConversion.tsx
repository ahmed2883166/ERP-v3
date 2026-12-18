import { useRef, useState, type FormEvent } from "react";
import type { SalesOrder } from "../api";
import { Button } from "../components/Button";
import { Card, ErrorBox } from "../components/ui";
import { formatQty } from "./commercial";

export type ConversionLine = { line: number; quantity: string };

function milli(value: number | string | null | undefined): number | null {
  const match = String(value ?? "").trim().match(/^(\d{1,11})(?:\.(\d{1,3}))?$/);
  if (!match) return null;
  return Number(match[1]) * 1000 + Number((match[2] ?? "").padEnd(3, "0"));
}

export function SalesOrderConversion({ order, onClose, onConvert, onReload }: {
  order: SalesOrder;
  onClose: () => void;
  onReload: () => Promise<void>;
  onConvert: (lines: ConversionLine[]) => Promise<void>;
}) {
  const [quantities, setQuantities] = useState<Record<number, string>>({});
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [refreshFailed, setRefreshFailed] = useState(false);
  const [originalLines] = useState(order.lines ?? []);
  const busy = useRef(false);
  const current = order.lines ?? [];
  const removed = originalLines.filter((line) => line.id != null && quantities[line.id]?.trim() && !current.some((item) => item.id === line.id));
  const rows = [...current, ...removed].flatMap((line) => {
    if (line.id == null) return [];
    const total = milli(line.quantity);
    const invoiced = milli(line.invoiced_quantity);
    const remaining = total == null || invoiced == null || removed.includes(line) ? 0 : Math.max(0, total - invoiced);
    if (!remaining && !quantities[line.id]?.trim()) return [];
    return [{ id: line.id, name: line.product_name ?? `#${line.product}`, remaining }];
  });

  const refresh = async () => {
    try {
      await onReload();
      setRefreshFailed(false);
    } catch {
      setRefreshFailed(true);
    }
  };

  const retryRefresh = async () => {
    if (busy.current) return;
    busy.current = true;
    setPending(true);
    try {
      await refresh();
    } finally {
      busy.current = false;
      setPending(false);
    }
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (busy.current || refreshFailed) return;
    const selected: ConversionLine[] = [];
    for (const row of rows) {
      const value = (quantities[row.id] ?? "").trim();
      if (!value) continue;
      const quantity = milli(value);
      if (quantity === null || quantity <= 0 || quantity > row.remaining) {
        setError(`أدخل كمية موجبة لا تتجاوز ${formatQty(row.remaining / 1000)} من ${row.name}، بثلاث منازل عشرية كحد أقصى.`);
        return;
      }
      selected.push({ line: row.id, quantity: (quantity / 1000).toFixed(3) });
    }
    if (!selected.length) {
      setError("أدخل كمية لبند واحد على الأقل. البنود الفارغة لن تُفوتر.");
      return;
    }
    setError(null);
    busy.current = true;
    setPending(true);
    try {
      await onConvert(selected);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تحويل أمر البيع.");
      await refresh();
    } finally {
      busy.current = false;
      setPending(false);
    }
  };

  return (
    <Card title={`تحويل أمر البيع ${order.number ?? order.id} إلى فاتورة مسودة`}>
      <div aria-live="polite">
        <ErrorBox message={error} />
        {refreshFailed && <ErrorBox message="تعذّر تحديث المتبقي. أعد تحميل الكميات قبل محاولة التحويل مرة أخرى." />}
      </div>
      {refreshFailed && (
        <Button variant="secondary" type="button" disabled={pending} onClick={() => void retryRefresh()}>
          إعادة تحميل الكميات
        </Button>
      )}
      {rows.length ? (
        <form onSubmit={(event) => void submit(event)} noValidate>
          <p className="muted">أدخل الكميات المطلوبة واترك باقي البنود فارغة. الخادم يحسب الخصم والإجمالي ويتحقق من الكميات عند إنشاء المسودة.</p>
          <div className="form-grid">
            {rows.map((row, index) => (
              <label className="field" key={row.id}>
                <span>{row.name} (المتبقي: {formatQty(row.remaining / 1000)})</span>
                <input
                  type="number" inputMode="decimal" autoFocus={index === 0} min="0.001" max={row.remaining / 1000} step="0.001"
                  value={quantities[row.id] ?? ""} disabled={pending}
                  onChange={(event) => {
                    setQuantities({ ...quantities, [row.id]: event.target.value });
                    setError(null);
                  }}
                />
              </label>
            ))}
          </div>
          <p className="muted small mt-3 mb-0">بعد الإنشاء، تعديل الكمية أو الخصم في المسودة يخضع للمتبقي في الأمر. لا يمكن تغيير الأمر أو العميل أو الفرع أو العملة أو سعر الصرف.</p>
          <div className="form-actions mt-3">
            <Button variant="secondary" type="button" disabled={pending || refreshFailed || !rows.some((row) => row.remaining > 0)} onClick={() => {
              setQuantities(Object.fromEntries(rows.filter((row) => row.remaining > 0).map((row) => [row.id, (row.remaining / 1000).toFixed(3)])));
              setError(null);
            }}>اختيار كل الكميات المتبقية</Button>
            <Button variant="primary" type="submit" disabled={pending || refreshFailed}>{pending ? "جاري التحويل…" : "إنشاء مسودة الفاتورة"}</Button>
            <Button variant="secondary" type="button" onClick={onClose} disabled={pending}>إلغاء</Button>
          </div>
        </form>
      ) : (
        <p>لا توجد كميات متبقية مؤكدة في هذا الأمر. <Button variant="secondary" type="button" onClick={onClose}>إغلاق</Button></p>
      )}
    </Card>
  );
}
