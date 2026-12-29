// شاشة «بوليصة من شحنة»: تختار شحنة بلا بوليصة، وصاحب عربية وعربية، وتحدد
// سعر صاحب العربية. الشركة المشحون لها ومن/إلى والسعر تُقرأ من الشحنة
// (قراءة فقط) — الخادم ينسخها ويرفض أي قيمة مخالفة، وشحنة واحدة لها بوليصة
// واحدة (unique على الخادم).
import { useState } from "react";
import { Link } from "react-router-dom";
import { apiGet, apiPost, companyIdOf, fmtMoney, type Branch, type Partner } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { Button } from "../../components/Button";
import { useBusyGuard } from "../../hooks/useBusyGuard";
import { TableEmpty } from "../../components/TableEmpty";
import { resolveDefaultBranch } from "../../hooks/useDefaultBranch";
import { SearchSelect } from "../../components/SearchSelect";

type Row = Record<string, any>;

export function WaybillFromShipmentPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<Row | null>(null);
  const [form, setForm] = useState({ shipment: "", owner: "", vehicle: "", owner_price: "", branch: resolveDefaultBranch(), notes: "" });

  const shipments = useLoad<Row[]>(() => apiGet("/logistics/waybills/available-shipments/"), []);
  const suppliers = useLoad<Partner[]>(() => apiGet(`/partners/suppliers/?company=${companyId ?? 0}`), [companyId]);
  const branches = useLoad<Branch[]>(() => apiGet(`/core/branches/?company=${companyId ?? 0}`), [companyId]);
  const vehicles = useLoad<Row[]>(() => apiGet(`/logistics/vehicles/?company=${companyId ?? 0}`), [companyId]);

  const shipment = (shipments.data ?? []).find((s) => String(s.id) === form.shipment) ?? null;
  const ownerVehicles = (vehicles.data ?? []).filter(
    (v) => !form.owner || String(v.owner) === form.owner,
  );

  // بند ٧/٥: الضغط المزدوج كان ينشئ بوالص مكررة لنفس الشحنة.
  const { busy, guard } = useBusyGuard();

  const submit = () =>
    guard(async () => {
    setError(null);
    setCreated(null);
    try {
      const waybill = await apiPost<Row>("/logistics/waybills/", {
        shipment: Number(form.shipment),
        owner: Number(form.owner),
        vehicle: form.vehicle ? Number(form.vehicle) : null,
        owner_price: form.owner_price,
        branch: form.branch ? Number(form.branch) : null,
        notes: form.notes,
      });
      setCreated(waybill);
      setForm({ shipment: "", owner: "", vehicle: "", owner_price: "", branch: form.branch, notes: "" });
      shipments.setData(await apiGet<Row[]>("/logistics/waybills/available-shipments/"));
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر إنشاء البوليصة");
    }
    });

  if (shipments.loading && !shipments.data) return <Loading />;

  return (
    <div>
      <PageHeader
        title="بوليصة من شحنة"
        subtitle="الشحنة مصدر بياناتها: الشركة المشحون لها ومن/إلى والسعر تُقرأ منها، وسعر صاحب العربية وحده يُدخَل هنا."
      />
      <ErrorBox message={error ?? shipments.error ?? null} />
      {created && (
        <div className="success-box">
          تم إنشاء البوليصة {created.number || "كمسودة"} — <Link to="/logistics/waybills">عرض البوالص</Link>
        </div>
      )}

      <Card title="الشحنات التي بلا بوليصة">
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th></th>
                <th>الشركة المشحون لها</th>
                <th>من</th>
                <th>إلى</th>
                <th>السعر</th>
                <th>الوزن (كجم)</th>
              </tr>
            </thead>
            <tbody>
              {(shipments.data ?? []).length === 0 && (
                <TableEmpty colSpan={6} text="لا توجد شحنات بلا بوليصة — كل الشحنات لها بوالص." />
              )}
              {(shipments.data ?? []).map((s) => (
                <tr key={s.id} className={form.shipment === String(s.id) ? "table-active" : undefined}>
                  <td>
                    <input
                      type="radio"
                      name="shipment"
                      checked={form.shipment === String(s.id)}
                      onChange={() => setForm({ ...form, shipment: String(s.id) })}
                      aria-label={`شحنة ${s.origin} إلى ${s.destination}`}
                    />
                  </td>
                  <td>{s.customer_name || "—"}</td>
                  <td>{s.origin}</td>
                  <td>{s.destination}</td>
                  <td>{fmtMoney(s.price)}</td>
                  <td>{fmtMoney(s.weight)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      <Card title="بيانات البوليصة">
        <form
          className="form-grid"
          onSubmit={(e) => {
            e.preventDefault();
            void submit();
          }}
        >
          <label>
            الشركة المشحون لها
            <input readOnly value={shipment?.customer_name ?? ""} placeholder="تُقرأ من الشحنة" />
          </label>
          <label>
            من
            <input readOnly value={shipment?.origin ?? ""} placeholder="تُقرأ من الشحنة" />
          </label>
          <label>
            إلى
            <input readOnly value={shipment?.destination ?? ""} placeholder="تُقرأ من الشحنة" />
          </label>
          <label>
            سعر الشركة
            <input readOnly value={shipment ? fmtMoney(shipment.price) : ""} placeholder="يُقرأ من الشحنة" />
          </label>
          <label>
            صاحب العربية
            <SearchSelect
              bare
              required
              ariaLabel="صاحب العربية"
              value={form.owner}
              onChange={(v) => setForm({ ...form, owner: v, vehicle: "" })}
              emptyLabel="اختر…"
              placeholder="اكتب الاسم أو الموبايل"
              options={(suppliers.data ?? []).map((s) => ({
                value: String(s.id),
                label: s.name,
                extra: [s.phone, s.tax_number].filter(Boolean).join(" "),
              }))}
            />
          </label>
          <label>
            العربية
            <select value={form.vehicle} onChange={(e) => setForm({ ...form, vehicle: e.target.value })}>
              <option value="">اختر…</option>
              {ownerVehicles.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.plate_number} {v.vehicle_type ? `— ${v.vehicle_type}` : ""}
                </option>
              ))}
            </select>
          </label>
          <label>
            سعر صاحب العربية
            <input
              required
              type="number"
              step="0.01"
              min="0"
              value={form.owner_price}
              onChange={(e) => setForm({ ...form, owner_price: e.target.value })}
            />
          </label>
          <label>
            الفرع
            <select value={form.branch} onChange={(e) => setForm({ ...form, branch: e.target.value })}>
              <option value="">فرع المستخدم</option>
              {(branches.data ?? []).map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            ملاحظات
            <input value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} />
          </label>
          <Button plain
            type="submit"
            className="btn btn-primary"
            disabled={!form.shipment || !form.owner || !form.owner_price || busy}
          >
            {busy ? "جارٍ الإنشاء…" : "إنشاء البوليصة"}
          </Button>
        </form>
        {form.owner && ownerVehicles.length === 0 && (
          <p className="muted small">لا توجد عربيات مسجَّلة لهذا الصاحب — سجّلها من شاشة «العربيات والسائقون».</p>
        )}
      </Card>
    </div>
  );
}
