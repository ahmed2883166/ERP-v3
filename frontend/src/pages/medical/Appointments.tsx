import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  medicalApi,
  type MedicalAppointment,
} from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import { fmtDateTimeDMY } from "../../dates";
import {
  APPOINTMENT_STATUS_AR,
  StatusPill,
  todayTime,
  useMedicalLookups,
} from "./shared";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

interface AppointmentForm {
  patient: string;
  doctor: string;
  department: string;
  appointment_date: string;
  duration_minutes: string;
  notes: string;
}

const EMPTY_FORM: AppointmentForm = {
  patient: "",
  doctor: "",
  department: "",
  appointment_date: todayTime(),
  duration_minutes: "30",
  notes: "",
};

export default function AppointmentsPage() {
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("medical:create");
  const canEdit = hasPerm("medical:edit");
  const canDelete = hasPerm("medical:delete");
  const { companyId, patients, doctors, departments } = useMedicalLookups();

  const [formError, setFormError] = useState<string | null>(null);
  // شاشتان: القائمة ومسار الإضافة (التعديل يفضل في القائمة من صف الجدول).
  const isNew = Boolean(useMatch("/medical/appointments/new"));
  const navigate = useNavigate();
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState<MedicalAppointment | null>(null);
  const [form, setForm] = useState<AppointmentForm>(EMPTY_FORM);
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [filterStatus, setFilterStatus] = useState("");

  const appointmentsQuery = () => {
    const q = new URLSearchParams();
    q.set("company", String(companyId ?? 0));
    if (filterStatus) q.set("status", filterStatus);
    if (debouncedSearch) q.set("search", debouncedSearch);
    return `/medical/appointments/?${q.toString()}`;
  };

  const appointments = useLoad<MedicalAppointment[]>(
    () => apiGet<MedicalAppointment[]>(appointmentsQuery()),
    [companyId, filterStatus, debouncedSearch],
  );

  const refresh = async () => {
    appointments.setData(await apiGet<MedicalAppointment[]>(appointmentsQuery()));
  };

  const setF = <K extends keyof AppointmentForm>(key: K, value: AppointmentForm[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const startCreate = () => {
    setEditing(null);
    setForm({ ...EMPTY_FORM, appointment_date: todayTime() });
    setFormError(null);
  };

  const startEdit = (a: MedicalAppointment) => {
    setEditing(a);
    setForm({
      patient: String(a.patient),
      doctor: String(a.doctor),
      department: a.department ? String(a.department) : "",
      appointment_date: a.appointment_date.slice(0, 16),
      duration_minutes: String(a.duration_minutes ?? 30),
      notes: "",
    });
    setFormError(null);
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (editing ? !canEdit : !canCreate) return;
    if (!companyId) return;
    setFormError(null);
    setSaving(true);
    try {
      const body = {
        patient: Number(form.patient),
        doctor: Number(form.doctor),
        department: form.department ? Number(form.department) : null,
        appointment_date: new Date(form.appointment_date).toISOString(),
        duration_minutes: Number(form.duration_minutes || 30),
        notes: form.notes || "",
      };
      if (editing) await medicalApi.appointments.update(editing.id, body);
      else await medicalApi.appointments.create(body);
      setForm({ ...EMPTY_FORM, appointment_date: todayTime() });
      setEditing(null);
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/medical/appointments");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الموعد");
    } finally {
      setSaving(false);
    }
  };

  const doAction = async (
    a: MedicalAppointment,
    fn: (id: number) => Promise<MedicalAppointment>,
  ) => {
    setFormError(null);
    try {
      await fn(a.id);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    }
  };

  const remove = async (a: MedicalAppointment) => {
    if (!window.confirm("حذف هذا الموعد؟")) return;
    try {
      await medicalApi.appointments.remove(a.id);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف الموعد");
    }
  };

  const fmtDateTime = (iso: string) => fmtDateTimeDMY(iso);

  return (
    <div>
      <PageHeader
        title={isNew ? "حجز موعد" : "المواعيد"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "حجز المواعيد مع الأطباء — الازدواج لنفس الطبيب في نفس الفترة مرفوض"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/medical/appointments">← رجوع للقائمة</Link>
        </div>
      )}

      {(isNew || editing) && (editing ? canEdit : canCreate) && (
        <Card title={editing ? "تعديل الموعد" : "حجز موعد"}>
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>المريض *</span>
              <select value={form.patient} onChange={(e) => setF("patient", e.target.value)} required>
                <option value="">— اختر المريض —</option>
                {(patients.data ?? []).map((p) => (
                  <option key={p.id} value={String(p.id)}>{p.name}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>الطبيب *</span>
              <select value={form.doctor} onChange={(e) => setF("doctor", e.target.value)} required>
                <option value="">— اختر الطبيب —</option>
                {(doctors.data ?? []).map((d) => (
                  <option key={d.id} value={String(d.id)}>{d.full_name_ar}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>العيادة / القسم</span>
              <select value={form.department} onChange={(e) => setF("department", e.target.value)}>
                <option value="">— بدون قسم —</option>
                {(departments.data ?? []).map((d) => (
                  <option key={d.id} value={String(d.id)}>{d.name_ar}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>تاريخ ووقت الموعد *</span>
              <input type="datetime-local" value={form.appointment_date} onChange={(e) => setF("appointment_date", e.target.value)} required />
            </label>
            <label className="field">
              <span>المدة (دقيقة)</span>
              <input type="number" min="5" step="5" value={form.duration_minutes} onChange={(e) => setF("duration_minutes", e.target.value)} />
            </label>
            <label className="field">
              <span>ملاحظات</span>
              <input value={form.notes} onChange={(e) => setF("notes", e.target.value)} />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "حجز الموعد"}
              </Button>
          <Link className="btn btn-outline-secondary" to="/medical/appointments">رجوع للقائمة</Link>
              {editing && (
                <Button variant="outline-secondary" type="button" onClick={startCreate}>
                  إلغاء التعديل
                </Button>
              )}
            </div>
          </form>
          <ErrorBox message={formError} />
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="قائمة المواعيد">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/medical/appointments/new">+ جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث باسم المريض…"
          statusOptions={Object.entries(APPOINTMENT_STATUS_AR).map(([value, label]) => ({ value, label }))}
          status={filterStatus}
          onStatusChange={setFilterStatus}
          count={(appointments.data ?? []).length}
          onClear={() => {
            setSearch("");
            setFilterStatus("");
          }}
        />
        {appointments.loading ? (
          <Loading />
        ) : appointments.error ? (
          <ErrorBox message={appointments.error} />
        ) : (appointments.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد مواعيد بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>المريض</th>
                  <th>الطبيب</th>
                  <th>الموعد</th>
                  <th>المدة</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(appointments.data ?? []).map((a) => (
                  <tr key={a.id}>
                    <td>{a.patient_name ?? `#${a.patient}`}</td>
                    <td>{a.doctor_name ?? `#${a.doctor}`}</td>
                    <td>{fmtDateTime(a.appointment_date)}</td>
                    <td>{a.duration_minutes} دقيقة</td>
                    <td><StatusPill status={a.status} labels={APPOINTMENT_STATUS_AR} /></td>
                    <td>
                      {(a.status === "BOOKED" || a.status === "CONFIRMED") && (
                        <Link className="btn btn-sm btn-outline-primary" to={`/medical/visits?appointment=${a.id}`}>
                          إنشاء زيارة
                        </Link>
                      )}{" "}
                      {canEdit && a.status === "BOOKED" && (
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => void doAction(a, medicalApi.appointments.confirm)}>
                          تأكيد
                        </Button>
                      )}{" "}
                      {canEdit && (a.status === "BOOKED" || a.status === "CONFIRMED") && (
                        <>
                          <Button variant="primary" size="sm" className="btn-outline-warning" type="button" onClick={() => void doAction(a, medicalApi.appointments.noShow)}>
                            لم يحضر
                          </Button>{" "}
                          <Button variant="outline-danger" size="sm" type="button" onClick={() => void doAction(a, medicalApi.appointments.cancel)}>
                            إلغاء
                          </Button>
                        </>
                      )}{" "}
                      {canEdit && a.status !== "COMPLETED" && (
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => startEdit(a)}>
                          تعديل
                        </Button>
                      )}{" "}
                      {canDelete && a.status === "BOOKED" && (
                        <Button variant="outline-danger" size="sm" type="button" onClick={() => void remove(a)}>
                          حذف
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
        </>
      )}
    </div>
  );
}
