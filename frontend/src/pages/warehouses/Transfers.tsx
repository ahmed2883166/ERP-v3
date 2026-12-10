// تحويلات المخازن: نقل كمية + تكلفة بين مخزنين (داخل الفرع أو بين فرعين).
import { useState, type FormEvent } from "react";
import { apiGet, companyIdOf, type Branch } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import {
  draftLineError,
  inputValue,
  readInput,
  statusAr,
  today,
  useLookups,
  type QtyLineDraft,
} from "../commercial";
import {
  warehousesApi,
  type Warehouse,
  type WarehouseAvailabilityRow,
  type WarehouseLookupRow,
  type WarehouseTransfer,
} from "./api";

export default function WarehouseTransfersPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("warehouses:create");
  const canEdit = hasPerm("warehouses:edit");
  const companyId = companyIdOf(user);
  const lookups = useLookups(companyId);

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [branch, setBranch] = useState("");
  const [fromWarehouse, setFromWarehouse] = useState("");
  const [toWarehouse, setToWarehouse] = useState("");
  const [transferDate, setTransferDate] = useState(today());
  const [lines, setLines] = useState<QtyLineDraft[]>([{ product: "", quantity: 1 }]);

  const warehouses = useLoad<Warehouse[]>(
    () => warehousesApi.list(companyId),
    [companyId],
  );
  // وجهات التحويل: قراءة خفيفة لكل مخازن الشركة (كود + اسم + فرع) —
  // فيمكن اختيار وجهة في فرع آخر دون كشف أرصدة مخازن ذلك الفرع.
  const destinationWarehouses = useLoad<WarehouseLookupRow[]>(
    () => warehousesApi.lookup(companyId),
    [companyId],
  );
  const transfers = useLoad<WarehouseTransfer[]>(
    () => apiGet<WarehouseTransfer[]>(`/warehouses/transfers/?company=${companyId}`),
    [companyId],
  );
  const reload = async () => {
    transfers.setData(
      await apiGet<WarehouseTransfer[]>(`/warehouses/transfers/?company=${companyId}`),
    );
  };

  const products = lookups.products.data ?? [];
  const branches = (lookups.branches.data ?? []) as Branch[];
  const allWarehouses = warehouses.data ?? [];
  // مخزن المصدر من فرع المصدر المختار؛ مخزن الوجهة من أي فرع (تحويل بين فرعين).
  const warehouseList = branch
    ? allWarehouses.filter((w) => String(w.branch) === branch)
    : allWarehouses;
  // فروع المصدر: التي يرى المستخدم مخزنًا فيها فقط (مستخدم الفرع يرى فرعه).
  const sourceBranches = branches.filter((b) =>
    allWarehouses.some((w) => w.branch === b.id),
  );
  const destinationList = destinationWarehouses.data ?? [];
  const fromWh = warehouseList.find((w) => String(w.id) === fromWarehouse);
  const toWh = destinationList.find((w) => String(w.id) === toWarehouse);
  // الكميات المعروضة في قائمة الوجهة لصنف واحد فقط (صنف البند الوحيد):
  // بند بأكثر من صنف لا تُعرض له كمية مخزن واحدة تلبسًا. كمية فقط —
  // لا تكلفة ولا قيمة لأي مخزن في فرع آخر.
  const lineProducts = [...new Set(lines.map((l) => l.product).filter(Boolean))];
  const availabilityProduct = lineProducts.length === 1 ? Number(lineProducts[0]) : 0;
  const availability = useLoad<WarehouseAvailabilityRow[]>(
    () =>
      availabilityProduct
        ? warehousesApi.availability(companyId, availabilityProduct)
        : Promise.resolve([]),
    [companyId, availabilityProduct],
  );
  const availableByWarehouse = new Map(
    (availability.data ?? []).map((row) => [row.warehouse_id, row.quantity]),
  );
  const availableQty = (warehouseId: number): string | null => {
    const qty = availableByWarehouse.get(warehouseId);
    if (qty === undefined || !availabilityProduct) return null;
    return Number(qty).toLocaleString("en-US", { maximumFractionDigits: 3 });
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    const lineError = draftLineError(lines, {  });
    if (lineError) return setFormError(lineError);
    const valid = lines.filter((l) => l.product);
    if (!fromWarehouse || !toWarehouse) {
      return setFormError("اختر مخزن المصدر ومخزن الوجهة.");
    }
    if (fromWarehouse === toWarehouse) {
      return setFormError("مخزن المصدر والوجهة هما نفس المخزن.");
    }
    if (valid.length === 0) {
      return setFormError("أضف سطرًا واحدًا على الأقل بمنتج وكمية صحيحة.");
    }
    setFormError(null);
    setSaving(true);
    try {
      const created = await warehousesApi.createTransfer({
        company: companyId,
        branch: fromWh ? fromWh.branch : Number(branch),
        from_warehouse: Number(fromWarehouse),
        to_warehouse: Number(toWarehouse),
        transfer_date: transferDate,
        lines: valid.map((l) => ({ product: Number(l.product), quantity: l.quantity })),
      });
      await warehousesApi.postTransfer(created.id);
      setLines([{ product: "", quantity: 1 }]);
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر إنشاء التحويل.");
    } finally {
      setSaving(false);
    }
  };

  const setLine = (idx: number, patch: Partial<QtyLineDraft>) => {
    setLines((prev) => prev.map((l, i) => (i === idx ? { ...l, ...patch } : l)));
  };

  return (
    <div>
      <PageHeader
        title="تحويلات المخازن"
        subtitle="نقل كمية وتكلفة بين مخزنين — داخل الفرع نفسه أو بين فرعين"
      />
      {canCreate && (
        <Card title="تحويل جديد (يُرحَّل فور إنشائه)">
          <form onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>فرع المصدر</span>
                <select
                  value={branch}
                  onChange={(e) => {
                    setBranch(e.target.value);
                    setFromWarehouse("");
                    setToWarehouse("");
                  }}
                >
                  <option value="">— اختر الفرع —</option>
                  {sourceBranches.map((b) => (
                    <option key={b.id} value={String(b.id)}>
                      {b.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>من مخزن</span>
                <select value={fromWarehouse} onChange={(e) => setFromWarehouse(e.target.value)}>
                  <option value="">— اختر المخزن —</option>
                  {warehouseList.map((w) => (
                    <option key={w.id} value={String(w.id)}>
                      {w.code} — {w.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>إلى مخزن</span>
                <select value={toWarehouse} onChange={(e) => setToWarehouse(e.target.value)}>
                  <option value="">— اختر المخزن —</option>
                  {destinationList.map((w) => {
                    const qty = availableQty(w.id);
                    return (
                      <option key={w.id} value={String(w.id)}>
                        {w.code}
                        {qty !== null ? ` — متاح: ${qty}` : ""} — {w.name}
                        {w.branch !== fromWh?.branch ? ` (${w.branch_name ?? ""})` : ""}
                      </option>
                    );
                  })}
                </select>
              </label>
              <label className="field">
                <span>التاريخ</span>
                <input
                  type="date"
                  value={transferDate}
                  onChange={(e) => setTransferDate(e.target.value)}
                />
              </label>
            </div>
            {toWh && availableQty(toWh.id) !== null && (
              <p className="muted">
                المتاح في {toWh.code} — {toWh.name}
                {toWh.branch !== fromWh?.branch ? ` (${toWh.branch_name ?? ""})` : ""}:{" "}
                {availableQty(toWh.id)} وحدة
              </p>
            )}
            {fromWh && toWh && fromWh.branch !== toWh.branch && (
              <p className="muted">
                تحويل بين فرعين: تُنقل الكمية والتكلفة والتشغيلات/السيريالات إلى فرع الوجهة.
              </p>
            )}
            <h4>البنود</h4>
            {lines.map((line, idx) => (
              <div className="form-grid" key={idx}>
                <label className="field">
                  <span>المنتج</span>
                  <select
                    value={line.product}
                    onChange={(e) => setLine(idx, { product: e.target.value })}
                  >
                    <option value="">— اختر المنتج —</option>
                    {products.map((p) => (
                      <option key={p.id} value={String(p.id)}>
                        {p.name} ({p.sku})
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span>الكمية</span>
                  <input
                    type="number"
                    min="0"
                    step="0.001"
                    value={inputValue(line.quantity)}
                    onChange={(e) => setLine(idx, { quantity: readInput(e.target.value) })}
                  />
                </label>
                <button
                  className="btn btn-sm btn-danger"
                  type="button"
                  onClick={() => setLines((prev) => prev.filter((_, i) => i !== idx))}
                  disabled={lines.length === 1}
                >
                  حذف السطر
                </button>
              </div>
            ))}
            <button
              className="btn"
              type="button"
              onClick={() => setLines((prev) => [...prev, { product: "", quantity: 1 }])}
            >
              + إضافة سطر
            </button>
            {formError && <ErrorBox message={formError} />}
            <div>
              <button className="btn btn-primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الترحيل…" : "إنشاء وترحيل التحويل"}
              </button>
            </div>
          </form>
        </Card>
      )}
      <Card title="التحويلات">
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم التحويل…"
          count={(transfers.data ?? []).length}
          onClear={() => setSearch("")}
        />
        {transfers.loading ? (
          <Loading />
        ) : transfers.error ? (
          <ErrorBox message={transfers.error} />
        ) : (transfers.data ?? []).length === 0 ? (
          <p className="muted">لا توجد تحويلات مخازن بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th>
                  <th>التاريخ</th>
                  <th>من مخزن</th>
                  <th>إلى مخزن</th>
                  <th>البنود</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(transfers.data ?? [])
                  .filter(
                    (t) =>
                      !debouncedSearch ||
                      t.number.toLowerCase().includes(debouncedSearch.toLowerCase()),
                  )
                  .map((t) => (
                    <tr key={t.id}>
                      <td>{t.number}</td>
                      <td>{t.transfer_date}</td>
                      <td>{t.from_warehouse_name ?? t.from_warehouse}</td>
                      <td>{t.to_warehouse_name ?? t.to_warehouse}</td>
                      <td>
                        {t.lines
                          .map((l) => `${l.product_name ?? l.product} × ${l.quantity}`)
                          .join("، ")}
                      </td>
                      <td>{statusAr(t.status)}</td>
                      <td>
                        {canEdit && t.status === "DRAFT" && (
                          <>
                            <button
                              className="btn btn-sm btn-primary"
                              type="button"
                              onClick={async () => {
                                await warehousesApi.postTransfer(t.id);
                                await reload();
                              }}
                            >
                              ترحيل
                            </button>{" "}
                            <button
                              className="btn btn-sm btn-danger"
                              type="button"
                              onClick={async () => {
                                await warehousesApi.cancelTransfer(t.id);
                                await reload();
                              }}
                            >
                              إلغاء
                            </button>
                          </>
                        )}
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
