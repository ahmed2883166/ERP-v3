import { useMemo, useState } from "react";

import type { ProductBatch, ProductSerial } from "../api";
import { fmtDateDMY } from "../dates";
import { ErrorBox, Loading } from "./ui";

/** اختيار التتبع في نقطة البيع: تشغيلة (بالأقدم صلاحية) أو سيريالات بعدد الكمية.

 *  النافذة لا تحسب شيئًا ولا ترسل شيئًا: تعيد الاختيار للسلة، والسلة
 *  ترسله مع بند البيع. الأصناف غير المتتبعة لا تفتح هذه النافذة أصلًا.
 */
export interface TrackingChoice {
  batch?: number;
  autoBatch?: boolean;
  serialNumbers?: string[];
  quantity: number;
}

export interface PosTrackingPickerProps {
  productName: string;
  mode: "BATCH" | "SERIAL";
  batches: ProductBatch[];
  serials: ProductSerial[];
  loading?: boolean;
  error?: string | null;
  initialBatch?: number;
  initialAutoBatch?: boolean;
  initialSerials?: string[];
  initialQuantity?: number;
  onConfirm: (choice: TrackingChoice) => void;
  onCancel: () => void;
}

export function PosTrackingPicker({
  productName,
  mode,
  batches,
  serials,
  loading = false,
  error = null,
  initialBatch,
  initialAutoBatch = false,
  initialSerials,
  initialQuantity = 1,
  onConfirm,
  onCancel,
}: PosTrackingPickerProps) {
  // التشغيلات المتاحة فقط: كمية موجبة وغير منتهية — المنتهية تُعرض
  // معطلة بسببها، فلا تُختار بالخطأ ثم يرفضها الخادم عند البيع.
  const availableBatches = useMemo(
    () => batches.filter((b) => Number(b.quantity) > 0 && !b.is_expired),
    [batches],
  );
  const [autoBatch, setAutoBatch] = useState(initialAutoBatch);
  const [batchId, setBatchId] = useState<number | undefined>(initialBatch);
  const [selectedSerials, setSelectedSerials] = useState<string[]>(initialSerials ?? []);
  const [quantity, setQuantity] = useState(Math.max(1, Math.trunc(initialQuantity) || 1));

  const selectedBatch = availableBatches.find((b) => b.id === batchId);
  const maxQuantity = autoBatch
    ? Math.trunc(availableBatches.reduce((sum, row) => sum + Number(row.quantity), 0))
    : selectedBatch ? Math.trunc(Number(selectedBatch.quantity)) : 0;

  const toggleSerial = (serial: string) => {
    setSelectedSerials((prev) =>
      prev.includes(serial) ? prev.filter((s) => s !== serial) : [...prev, serial],
    );
  };

  const canConfirm =
    mode === "BATCH"
      ? (autoBatch || Boolean(selectedBatch)) && quantity >= 1 && quantity <= maxQuantity
      : selectedSerials.length > 0;

  const confirm = () => {
    if (!canConfirm) return;
    if (mode === "BATCH") {
      onConfirm(autoBatch ? { autoBatch: true, quantity } : { batch: selectedBatch?.id, quantity });
      return;
    }
    onConfirm({ serialNumbers: [...selectedSerials], quantity: selectedSerials.length });
  };

  return (
    <div className="erp-modal-backdrop" onClick={() => onCancel()}>
      <div
        className="erp-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="pos-tracking-title"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="erp-modal-head">
          <div>
            <h2 id="pos-tracking-title">
              {mode === "BATCH" ? "اختيار التشغيلة" : "اختيار السيريالات"} — {productName}
            </h2>
            <p className="muted small">
              {mode === "BATCH"
                ? "التشغيلات معروضة بالأقدم صلاحية أولًا، والكمية المتاحة بجانب كل تشغيلة."
                : "اختر سيريالًا لكل وحدة — عدد المحدد هو كمية البند."}
            </p>
          </div>
        </div>

        {loading ? (
          <Loading />
        ) : error ? (
          <ErrorBox message={error} />
        ) : mode === "BATCH" ? (
          batches.length === 0 ? (
            <p className="muted">لا توجد تشغيلات متاحة لهذا الصنف في هذا الفرع.</p>
          ) : (
            <>
              <label className="field">
                <span>
                  <input
                    type="radio"
                    name="pos-batch"
                    checked={autoBatch}
                    disabled={availableBatches.length === 0}
                    onChange={() => {
                      setAutoBatch(true);
                      setBatchId(undefined);
                      setQuantity(1);
                    }}
                  />{" "}
                  توزيع تلقائي حسب أقرب صلاحية
                </span>
                <small className="muted">يتأكد النظام من الكمية في مخزن البيع عند الترحيل.</small>
              </label>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>اختيار</th>
                      <th>التشغيلة</th>
                      <th>الصلاحية</th>
                      <th>المتاح</th>
                    </tr>
                  </thead>
                  <tbody>
                    {batches.map((b) => {
                      const usable = Number(b.quantity) > 0 && !b.is_expired;
                      return (
                        <tr key={b.id}>
                          <td>
                            <input
                              type="radio"
                              name="pos-batch"
                              aria-label={`تشغيلة ${b.batch_number}`}
                              checked={batchId === b.id}
                              disabled={!usable}
                              onChange={() => {
                                setAutoBatch(false);
                                setBatchId(b.id);
                                setQuantity(1);
                              }}
                            />
                          </td>
                          <td>{b.batch_number}</td>
                          <td className="nowrap">{b.expiry_date ? fmtDateDMY(b.expiry_date) : "—"}</td>
                          <td className="nowrap">
                            {Number(b.quantity)} {b.is_expired ? "(منتهية)" : ""}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <label className="field" style={{ marginTop: "0.75rem", maxWidth: "12rem" }}>
                <span>الكمية</span>
                <input
                  className="qty-input"
                  type="number"
                  min="1"
                  max={maxQuantity || undefined}
                  step="1"
                  value={quantity}
                  disabled={!autoBatch && !selectedBatch}
                  onChange={(e) => {
                    const next = Math.trunc(Number(e.target.value));
                    if (!Number.isFinite(next)) return setQuantity(1);
                    setQuantity(Math.min(Math.max(next, 1), Math.max(maxQuantity, 1)));
                  }}
                />
              </label>
              {availableBatches.length === 0 && (
                <p className="muted">لا توجد تشغيلات متاحة لهذا الصنف في هذا الفرع.</p>
              )}
            </>
          )
        ) : serials.length === 0 ? (
          <p className="muted">لا توجد سيريالات متاحة لهذا الصنف في هذا الفرع.</p>
        ) : (
          <>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>اختيار</th>
                    <th>السيريال</th>
                  </tr>
                </thead>
                <tbody>
                  {serials.map((s) => (
                    <tr key={s.id}>
                      <td>
                        <input
                          type="checkbox"
                          aria-label={`سيريال ${s.serial_number}`}
                          checked={selectedSerials.includes(s.serial_number)}
                          onChange={() => toggleSerial(s.serial_number)}
                        />
                      </td>
                      <td>{s.serial_number}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="muted small">المحدد: {selectedSerials.length}</p>
          </>
        )}

        <div className="erp-modal-actions">
          <button className="btn btn-primary" type="button" onClick={confirm} disabled={!canConfirm || loading}>
            {mode === "BATCH" ? "إضافة بالتشغيلة" : "إضافة بالسيريالات"}
          </button>
          <button className="btn btn-outline-secondary" type="button" onClick={onCancel}>
            إلغاء
          </button>
        </div>
      </div>
    </div>
  );
}
