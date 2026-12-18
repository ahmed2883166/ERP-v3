// التشغيلات والسيريالات (الحزمة ب): أرصدة التشغيلات حسب الفرع مع
// تواريخ الصلاحية + سيريالات الوحدات وحالاتها.
import { useState } from "react";
import {
  apiGet,
  companyIdOf,
  type ProductBatch,
  type ProductSerial,
} from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { useLookups } from "./commercial";
import { fmtDateDMY } from "../dates";
import { EmptyState } from "../components/EmptyState";

const KIND_LABEL: Record<string, string> = {
  AVAILABLE: "متاح",
  SOLD: "مباع",
  RETURNED: "مرتجع للمورّد",
};

export default function BatchesPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const lookups = useLookups(companyId);

  const [product, setProduct] = useState("");
  const [branch, setBranch] = useState("");
  const [expiring, setExpiring] = useState(false);
  const [serialSearch, setSerialSearch] = useState("");
  const debouncedSerial = useDebouncedValue(serialSearch);
  const [serialStatus, setSerialStatus] = useState("");

  const batchesUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (product) q.set("product", product);
    if (branch) q.set("branch", branch);
    if (expiring) q.set("expiring", "1");
    return `/retail/batches/?${q.toString()}`;
  };
  const batches = useLoad<ProductBatch[]>(() => apiGet<ProductBatch[]>(batchesUrl()), [
    companyId,
    product,
    branch,
    expiring,
  ], batchesUrl());

  const serialsUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (product) q.set("product", product);
    if (branch) q.set("branch", branch);
    if (serialStatus) q.set("status", serialStatus);
    if (debouncedSerial) q.set("search", debouncedSerial);
    return `/retail/serials/?${q.toString()}`;
  };
  const serials = useLoad<ProductSerial[]>(() => apiGet<ProductSerial[]>(serialsUrl()), [
    companyId,
    product,
    branch,
    serialStatus,
    debouncedSerial,
  ], serialsUrl());

  return (
    <div>
      <PageHeader
        title="التشغيلات والسيريالات"
        subtitle="أرصدة التشغيلات (بأقدم صلاحية أولًا عند الصرف) وسيريالات الوحدات — تنبيه قُرب الانتهاء يظهر في مركز التنبيهات"
      />
      <Card title="تصفية">
        <div className="form-grid">
          <label className="field">
            <span>المنتج</span>
            <select value={product} onChange={(e) => setProduct(e.target.value)}>
              <option value="">— كل المنتجات —</option>
              {(lookups.products.data ?? []).map((p) => (
                <option key={p.id} value={String(p.id)}>
                  {p.name} {p.tracking_mode ? `(${p.tracking_mode === "BATCH" ? "تشغيلة" : p.tracking_mode === "SERIAL" ? "سيريال" : "بدون تتبع"})` : ""}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>الفرع</span>
            <select value={branch} onChange={(e) => setBranch(e.target.value)}>
              <option value="">— كل الفروع —</option>
              {(lookups.branches.data ?? []).map((b) => (
                <option key={b.id} value={String(b.id)}>
                  {b.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>تشغيلات قريبة الانتهاء (30 يومًا)</span>
            <select value={expiring ? "1" : ""} onChange={(e) => setExpiring(e.target.value === "1")}>
              <option value="">الكل</option>
              <option value="1">قريبة الانتهاء فقط</option>
            </select>
          </label>
        </div>
      </Card>

      <Card title="التشغيلات">
        {batches.loading ? (
          <Loading />
        ) : batches.error ? (
          <ErrorBox message={batches.error} />
        ) : (batches.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد تشغيلات مطابقة." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>المنتج</th>
                  <th>التشغيلة</th>
                  <th>الفرع</th>
                  <th>الكمية</th>
                  <th>تاريخ الصلاحية</th>
                  <th>الحالة</th>
                </tr>
              </thead>
              <tbody>
                {(batches.data ?? []).map((b) => (
                  <tr key={b.id}>
                    <td>{b.product_name ?? b.product}</td>
                    <td>{b.batch_number}</td>
                    <td>{b.branch_name ?? "—"}</td>
                    <td className="num">{b.quantity}</td>
                    <td className="nowrap">{fmtDateDMY(b.expiry_date)}</td>
                    <td>
                      <StatusBadge tone={b.is_expired ? "red" : "green"}>
                        {b.is_expired ? "منتهية" : "صالحة"}
                      </StatusBadge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="السيريالات">
        <ListFilters
          search={serialSearch}
          onSearchChange={setSerialSearch}
          searchPlaceholder="ابحث برقم السيريال…"
          statusOptions={[
            { value: "AVAILABLE", label: "متاح" },
            { value: "SOLD", label: "مباع" },
            { value: "RETURNED", label: "مرتجع للمورّد" },
          ]}
          status={serialStatus}
          onStatusChange={setSerialStatus}
          count={(serials.data ?? []).length}
          onClear={() => {
            setSerialSearch("");
            setSerialStatus("");
          }}
        />
        {serials.loading ? (
          <Loading />
        ) : serials.error ? (
          <ErrorBox message={serials.error} />
        ) : (serials.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد سيريالات مطابقة." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>السيريال</th>
                  <th>المنتج</th>
                  <th>الفرع</th>
                  <th>الحالة</th>
                </tr>
              </thead>
              <tbody>
                {(serials.data ?? []).map((s) => (
                  <tr key={s.id}>
                    <td>{s.serial_number}</td>
                    <td>{s.product_name ?? s.product}</td>
                    <td>{s.branch_name ?? "—"}</td>
                    <td>
                      <StatusBadge tone={s.status === "AVAILABLE" ? "green" : s.status === "SOLD" ? "blue" : "grey"}>
                        {KIND_LABEL[s.status] ?? s.status}
                      </StatusBadge>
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
