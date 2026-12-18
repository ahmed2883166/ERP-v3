// شاشة «أصحاب العربيات»: صاحب العربية وبلده، وعربياته تحته.
//
// البلد يُقرأ من مصدر البلاد في الخادم (/logistics/owner-profiles/countries/)
// لا من قائمة مكرّرة في الواجهة؛ والعربيات تُقرأ من المركبات المسجَّلة بمالكها
// (/logistics/vehicles/?owner=) فلا قائمة ثانية تُخزَّن أو تتعارض.
import { useState } from "react";
import { apiGet, apiPatch, apiPost, companyIdOf, fmtMoney, type Partner } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { Button } from "../../components/Button";
import { TableEmpty } from "../../components/TableEmpty";
import { useBusyGuard } from "../../hooks/useBusyGuard";

type Row = Record<string, any>;

const VEHICLE_STATUS_LABELS: Record<string, string> = {
  ACTIVE: "نشطة",
  MAINTENANCE: "في الصيانة",
  INACTIVE: "متوقفة",
};

type CountryOption = { value: string; label: string };

function Field({
  label,
  value,
  onChange,
  required,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  required?: boolean;
}) {
  return (
    <label>
      {label}
      <input required={required} value={value} onChange={(e) => onChange(e.target.value)} />
    </label>
  );
}

export function OwnerProfilesPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [form, setForm] = useState({ owner: "", country: "", notes: "" });
  const [edit, setEdit] = useState<Row | null>(null);

  const suppliers = useLoad<Partner[]>(() => apiGet(`/partners/suppliers/?company=${companyId ?? 0}`), [companyId]);
  const countries = useLoad<CountryOption[]>(() => apiGet("/logistics/owner-profiles/countries/"), []);
  const profiles = useLoad<Row[]>(() => apiGet(`/logistics/owner-profiles/?company=${companyId ?? 0}`), [companyId]);

  const rows = profiles.data ?? [];
  const current = rows.find((r) => r.id === selected) ?? rows[0] ?? null;
  // الموردون الذين ليس لهم ملف بعد: صاحب العربية يُختار من الموردين الموجودين
  // ولا يُنشأ مورد جديد من هذه الشاشة.
  const ownersWithoutProfile = (suppliers.data ?? []).filter(
    (s) => !rows.some((r) => Number(r.owner) === s.id),
  );

  const reload = async () => {
    profiles.setData(await apiGet<Row[]>(`/logistics/owner-profiles/?company=${companyId ?? 0}`));
  };

  // بند ٧/٥: ضغطتان متتاليتان كانتا تنشئان ملف صاحب عربية مرتين.
  const { busy, guard } = useBusyGuard();

  const run = (fn: () => Promise<unknown>, message: string) =>
    guard(async () => {
      setError(null);
      setNotice(null);
      try {
        await fn();
        await reload();
        setNotice(message);
      } catch (e) {
        setError(e instanceof Error ? e.message : "تعذّر الحفظ");
      }
    });

  const save = () =>
    run(async () => {
      const created = await apiPost<Row>("/logistics/owner-profiles/", {
        owner: Number(form.owner),
        country: form.country,
        notes: form.notes,
      });
      setSelected(created.id);
      setForm({ owner: "", country: "", notes: "" });
    }, "تم حفظ صاحب العربية");

  const saveEdit = () =>
    run(
      () =>
        apiPatch(`/logistics/owner-profiles/${edit?.id}/`, {
          country: edit?.country ?? "",
          notes: edit?.notes ?? "",
        }),
      "تم تعديل بيانات صاحب العربية",
    );

  if (profiles.loading && !profiles.data) return <Loading />;

  return (
    <div>
      <PageHeader
        title="أصحاب العربيات"
        subtitle="صاحب العربية وبلده في مكان واحد، وعربياته تُقرأ من المركبات المسجَّلة باسمه."
      />
      <ErrorBox message={error ?? profiles.error ?? null} />
      {notice && <div className="success-box">{notice}</div>}

      <Card title="صاحب عربية جديد">
        {ownersWithoutProfile.length === 0 && rows.length > 0 ? (
          <p className="muted small">كل الموردين المسجَّلين لهم ملف صاحب عربية بالفعل.</p>
        ) : (
          <form
            className="form-grid"
            onSubmit={(e) => {
              e.preventDefault();
              void save();
            }}
          >
            <label>
              صاحب العربية
              <select required value={form.owner} onChange={(e) => setForm({ ...form, owner: e.target.value })}>
                <option value="">اختر…</option>
                {ownersWithoutProfile.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              البلد
              <select value={form.country} onChange={(e) => setForm({ ...form, country: e.target.value })}>
                <option value="">—</option>
                {(countries.data ?? []).map((c) => (
                  <option key={c.value} value={c.value}>
                    {c.label}
                  </option>
                ))}
              </select>
            </label>
            <Field label="ملاحظات" value={form.notes} onChange={(v) => setForm({ ...form, notes: v })} />
            <Button plain type="submit" className="btn btn-primary" disabled={!form.owner || busy}>
              {busy ? "جارٍ الحفظ…" : "حفظ صاحب العربية"}
            </Button>
          </form>
        )}
      </Card>

      <Card title="أصحاب العربيات المسجَّلون">
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>صاحب العربية</th>
                <th>الهاتف</th>
                <th>البلد</th>
                <th>عدد العربيات</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 && <TableEmpty colSpan={5} text="لا يوجد أصحاب عربيات مسجَّلون بعد." />}
              {rows.map((r) => (
                <tr key={r.id} className={current?.id === r.id ? "table-active" : undefined}>
                  <td>{r.owner_name}</td>
                  <td>{r.owner_phone || "—"}</td>
                  <td>{r.country_display || "—"}</td>
                  <td>{r.vehicles_count ?? 0}</td>
                  <td className="nowrap">
                    <Button plain type="button" className="btn btn-sm btn-outline-primary" onClick={() => setSelected(r.id)}>
                      عربياته
                    </Button>{" "}
                    <Button plain
                      type="button"
                      className="btn btn-sm btn-outline-secondary"
                      onClick={() => setEdit({ ...r })}
                    >
                      تعديل
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      {edit && (
        <Card title={`تعديل بيانات ${edit.owner_name}`}>
          <form
            className="form-grid"
            onSubmit={(e) => {
              e.preventDefault();
              void saveEdit().then(() => setEdit(null));
            }}
          >
            <label>
              البلد
              <select value={edit.country ?? ""} onChange={(e) => setEdit({ ...edit, country: e.target.value })}>
                <option value="">—</option>
                {(countries.data ?? []).map((c) => (
                  <option key={c.value} value={c.value}>
                    {c.label}
                  </option>
                ))}
              </select>
            </label>
            <Field label="ملاحظات" value={edit.notes ?? ""} onChange={(v) => setEdit({ ...edit, notes: v })} />
            <Button plain type="submit" className="btn btn-primary" disabled={busy}>
              {busy ? "جارٍ الحفظ…" : "حفظ التعديل"}
            </Button>
            <Button plain type="button" className="btn btn-outline-secondary" onClick={() => setEdit(null)}>
              إلغاء
            </Button>
          </form>
        </Card>
      )}

      {current && (
        <Card title={`عربيات ${current.owner_name}`}>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>اللوحة</th>
                  <th>النوع</th>
                  <th>الحمولة (كجم)</th>
                  <th>الحالة</th>
                </tr>
              </thead>
              <tbody>
                {(current.vehicles ?? []).length === 0 && (
                  <TableEmpty colSpan={4} text="لا توجد عربيات مسجَّلة لهذا الصاحب بعد." />
                )}
                {(current.vehicles ?? []).map((v: Row) => (
                  <tr key={v.id}>
                    <td className="nowrap">{v.plate_number}</td>
                    <td>{v.vehicle_type || "—"}</td>
                    <td className="num">{Number(v.capacity_kg ?? 0) > 0 ? fmtMoney(v.capacity_kg) : "—"}</td>
                    <td>{v.status_display || VEHICLE_STATUS_LABELS[String(v.status)] || v.status}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="muted small">
            إضافة عربية أو تعديل بياناتها من شاشة «العربيات والسائقون» — نفس السجل، بلا نسخة ثانية هنا.
          </p>
        </Card>
      )}
    </div>
  );
}
