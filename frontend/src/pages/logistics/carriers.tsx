// شاشة «الناقلين»: الناقل بحقوله الستة فقط — الاسم · نوع العضوية · المركز أو
// البلد · تاريخ العضوية · تاريخ التجميد · جدول أرقام عربياته.
//
// الناقل في هذا النظام هو صاحب العربية (مورّد بالبوالص والتسويات)، والاسم
// يُكتب هنا مرة واحدة فيُنشأ الطرف أو يُطابق الموجود. العربيات تُقرأ من
// المركبات المسجَّلة باسمه (/logistics/vehicles/) لا من قائمة مخزَّنة،
// والحذف محمي في الخادم: عربية عليها حركة تُعلَّم «غير مفعّلة» بدل الحذف.
import { Fragment, useState } from "react";
import { apiDelete, apiGet, apiPatch, apiPost, companyIdOf } from "../../api";
import { useAuth } from "../../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, StatusBadge, useLoad } from "../../components/ui";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { usePermissions } from "../../permissions";

type VehicleRow = {
  id: number;
  plate_number: string;
  status: string;
  status_display: string;
  has_movements: boolean;
};

type Carrier = {
  id: number;
  owner: number;
  owner_name: string;
  membership_type: string;
  membership_type_display: string;
  center: number | null;
  city: number | null;
  location_label: string;
  membership_date: string | null;
  freeze_date: string | null;
  vehicles: VehicleRow[];
  vehicles_count: number;
};

type Node = { id: number; name: string };
type CenterNode = Node & { cities: Node[] };
type GovNode = Node & { centers: CenterNode[] };
type Tree = { governorates: GovNode[]; unassigned_cities: Node[] };

const MEMBERSHIPS: { value: string; label: string }[] = [
  { value: "MEMBER", label: "عضو" },
  { value: "NON_MEMBER", label: "غير عضو" },
  { value: "CONTRACTOR", label: "مقاول" },
  { value: "ASSOCIATION", label: "جمعية" },
];

const EMPTY_FORM = {
  name: "",
  membership_type: "NON_MEMBER",
  location: "",
  membership_date: "",
  freeze_date: "",
};

const dmy = (iso: string | null | undefined) => (iso ? iso.split("-").reverse().join("/") : "");

export function CarriersPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("logistics:create");
  const canEdit = hasPerm("logistics:edit");

  const carriers = useLoad<Carrier[]>(() => apiGet(`/logistics/owner-profiles/?company=${companyId ?? 0}`), [companyId]);
  const tree = useLoad<Tree>(() => apiGet<Tree>(`/logistics/locations/tree/?company=${companyId ?? 0}`), [companyId]);

  const [form, setForm] = useState(EMPTY_FORM);
  const [editId, setEditId] = useState<number | null>(null);
  const [newPlates, setNewPlates] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const reload = async () => carriers.setData(await apiGet<Carrier[]>(`/logistics/owner-profiles/?company=${companyId ?? 0}`));

  const editing = (carriers.data ?? []).find((row) => row.id === editId) ?? null;

  const locations = (() => {
    const options: { value: string; label: string; group: string }[] = [];
    for (const gov of tree.data?.governorates ?? []) {
      for (const center of gov.centers) {
        options.push({ value: `c:${center.id}`, label: `${center.name} — ${gov.name}`, group: gov.name });
        for (const city of center.cities) {
          options.push({ value: `y:${city.id}`, label: `${city.name} — ${center.name} — ${gov.name}`, group: gov.name });
        }
      }
    }
    return options;
  })();

  const startEdit = (row: Carrier) => {
    setEditId(row.id);
    setForm({
      name: row.owner_name ?? "",
      membership_type: row.membership_type ?? "NON_MEMBER",
      location: row.city ? `y:${row.city}` : row.center ? `c:${row.center}` : "",
      membership_date: row.membership_date ?? "",
      freeze_date: row.freeze_date ?? "",
    });
    setNewPlates([]);
    setError(null);
    setNotice(null);
  };

  const reset = () => {
    setEditId(null);
    setForm(EMPTY_FORM);
    setNewPlates([]);
  };

  const payload = () => {
    const [kind, id] = form.location ? form.location.split(":") : ["", ""];
    return {
      carrier_name: form.name.trim(),
      membership_type: form.membership_type,
      center: kind === "c" ? Number(id) : null,
      city: kind === "y" ? Number(id) : null,
      membership_date: form.membership_date || null,
      freeze_date: form.freeze_date || null,
    };
  };

  const save = async () => {
    if (busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const body = payload();
      const saved = editId
        ? await apiPatch<Carrier>(`/logistics/owner-profiles/${editId}/`, body)
        : await apiPost<Carrier>("/logistics/owner-profiles/", body);
      const plates = newPlates.map((plate) => plate.trim()).filter(Boolean);
      for (const plate of plates) {
        await apiPost("/logistics/vehicles/", { owner: saved.owner, plate_number: plate });
      }
      await reload();
      setNotice(
        `${editId ? "تم حفظ بيانات الناقل" : "تمت إضافة الناقل"}${plates.length ? ` مع ${plates.length} عربية` : ""}`,
      );
      reset();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر الحفظ");
    } finally {
      setBusy(false);
    }
  };

  const removeVehicle = async (vehicle: VehicleRow) => {
    if (!window.confirm(`حذف العربية «${vehicle.plate_number}»؟`)) return;
    setBusy(true);
    setError(null);
    try {
      await apiDelete(`/logistics/vehicles/${vehicle.id}/`);
      await reload();
      setNotice(`تم حذف العربية «${vehicle.plate_number}»`);
    } catch (e) {
      // رسالة الخادم تقول إن عليها حركات وإنها تُعلَّم «غير مفعّلة» بدل الحذف.
      setError(e instanceof Error ? e.message : "تعذّر الحذف");
    } finally {
      setBusy(false);
    }
  };

  const deactivateVehicle = async (vehicle: VehicleRow) => {
    setBusy(true);
    setError(null);
    try {
      await apiPatch(`/logistics/vehicles/${vehicle.id}/`, { status: "INACTIVE" });
      await reload();
      setNotice(`تم تعليم العربية «${vehicle.plate_number}» غير مفعّلة`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر التعديل");
    } finally {
      setBusy(false);
    }
  };

  // مسلسل ثابت على الصف نفسه: عمود الجدول يستقبل الصف لا رقمه.
  const rows = (carriers.data ?? []).map((row, index) => ({ ...row, serial: index + 1 }));

  if (carriers.loading && !carriers.data) return <Loading />;

  return (
    <div>
      <PageHeader
        title="الناقلين"
        subtitle="الناقل وبياناته وعربياته. العربية اللي عليها شغل (بوالص/رحلات) ما تتشالش — تتعلّم «غير مفعّلة» بدل الحذف."
      />
      <ErrorBox message={error ?? carriers.error ?? null} />
      {notice && <div className="success-box">{notice}</div>}

      {(canCreate || canEdit) && (
        <Card title={editId ? `تعديل الناقل: ${editing?.owner_name ?? ""}` : "ناقل جديد"}>
          <form
            className="form-grid"
            onSubmit={(e) => {
              e.preventDefault();
              void save();
            }}
          >
            <label>
              الاسم
              <input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </label>
            <label>
              نوع العضوية
              <select
                value={form.membership_type}
                onChange={(e) => setForm({ ...form, membership_type: e.target.value })}
              >
                {MEMBERSHIPS.map((m) => (
                  <option key={m.value} value={m.value}>
                    {m.label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              المركز أو البلد
              <select value={form.location} onChange={(e) => setForm({ ...form, location: e.target.value })}>
                <option value="">—</option>
                {locations.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              تاريخ العضوية
              <DateInput value={form.membership_date} onChange={(iso) => setForm({ ...form, membership_date: iso })} />
            </label>
            <label>
              تاريخ التجميد
              <DateInput value={form.freeze_date} onChange={(iso) => setForm({ ...form, freeze_date: iso })} />
            </label>
          </form>

          <div className="carrier-vehicles">
            <div className="carrier-vehicles-head">
              <span className="muted small">أرقام عربيات الناقل</span>
              <Button size="sm" variant="secondary" onClick={() => setNewPlates([...newPlates, ""])}>
                + إضافة عربية
              </Button>
            </div>
            <table className="table table--dense carrier-vehicles-table">
              <thead>
                <tr>
                  <th className="col-serial">م</th>
                  <th>رقم العربية</th>
                  <th className="col-status">الحالة</th>
                  <th className="col-actions">إجراء</th>
                </tr>
              </thead>
              <tbody>
                {editing?.vehicles.map((vehicle, index) => (
                  <Fragment key={vehicle.id}>
                    <tr>
                      <td className="col-serial">{index + 1}</td>
                      <td>{vehicle.plate_number}</td>
                      <td className="col-status">
                        <StatusBadge tone={vehicle.status === "ACTIVE" ? "green" : "grey"}>
                          {vehicle.status_display}
                        </StatusBadge>
                      </td>
                      <td className="col-actions">
                        {vehicle.has_movements ? (
                          vehicle.status === "INACTIVE" ? (
                            <span className="muted small">عليها حركات — محفوظة في السجل</span>
                          ) : (
                            <Button size="sm" variant="secondary" onClick={() => void deactivateVehicle(vehicle)} disabled={busy}>
                              غير مفعّلة
                            </Button>
                          )
                        ) : (
                          <Button size="sm" variant="outline-danger" onClick={() => void removeVehicle(vehicle)} disabled={busy}>
                            ✕
                          </Button>
                        )}
                      </td>
                    </tr>
                  </Fragment>
                ))}
                {newPlates.map((plate, index) => (
                  <tr key={`new-${index}`} className="carrier-vehicles-new">
                    <td className="col-serial">{(editing?.vehicles.length ?? 0) + index + 1}</td>
                    <td>
                      <input
                        autoFocus={index === newPlates.length - 1}
                        value={plate}
                        placeholder="مثال: أ ب ج 123"
                        onChange={(e) => setNewPlates(newPlates.map((p, i) => (i === index ? e.target.value : p)))}
                      />
                    </td>
                    <td className="col-status muted small">جديدة</td>
                    <td className="col-actions">
                      <Button
                        size="sm"
                        variant="outline-danger"
                        onClick={() => setNewPlates(newPlates.filter((_p, i) => i !== index))}
                      >
                        ✕
                      </Button>
                    </td>
                  </tr>
                ))}
                {!editing && newPlates.length === 0 && (
                  <tr>
                    <td colSpan={4} className="muted small">
                      لا عربيات بعد — «+ إضافة عربية» يضيف صف لكل رقم.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>

          <div className="form-actions">
            <Button type="submit" variant="primary" onClick={() => void save()} disabled={busy || !form.name.trim()}>
              {editId ? "حفظ التعديل" : "حفظ الناقل"}
            </Button>
            {editId && (
              <Button variant="secondary" onClick={reset} disabled={busy}>
                إلغاء
              </Button>
            )}
          </div>
        </Card>
      )}

      <Card title="الناقلون">
        {canCreate && (
          <div className="row-actions" style={{ marginBottom: "0.6rem" }}>
            <Button
              variant="primary"
              onClick={() => {
                reset();
                window.scrollTo({ top: 0, behavior: "smooth" });
              }}
            >
              + إضافة ناقل
            </Button>
          </div>
        )}
        <DataTable
          rows={rows}
          rowKey={(row) => row.id}
          searchable
          searchPlaceholder="ابحث بالاسم أو الموقع أو رقم العربية"
          searchText={(row) => [row.owner_name, row.membership_type_display, row.location_label, ...row.vehicles.map((v) => v.plate_number)].join(" ")}
          emptyMessage="لا ناقلين بعد — أضف أول ناقل من الأعلى."
          columns={[
            { key: "serial", header: "م", width: "3rem", align: "center", render: (row) => row.serial },
            { key: "name", header: "الاسم", emphasis: "name", render: (row) => row.owner_name },
            { key: "membership", header: "نوع العضوية", render: (row) => row.membership_type_display },
            { key: "location", header: "المركز أو البلد", text: true, render: (row) => row.location_label || "—" },
            { key: "membership_date", header: "تاريخ العضوية", date: true, render: (row) => dmy(row.membership_date) },
            { key: "freeze_date", header: "تاريخ التجميد", date: true, render: (row) => dmy(row.freeze_date) },
            { key: "vehicles", header: "العربيات", numeric: true, render: (row) => row.vehicles_count },
            {
              key: "actions",
              header: "",
              render: (row) => (
                <Button size="sm" variant="secondary" onClick={() => startEdit(row)}>
                  تعديل
                </Button>
              ),
            },
          ]}
        />
      </Card>
    </div>
  );
}
