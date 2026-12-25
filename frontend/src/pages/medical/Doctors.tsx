// ب39 (بند ٦٥): شاشة أطباء مستقلة.
// الطبيب موظف HR بعلامة is_doctor — لا جدول أطباء منفصل ولا موديل جديد.
// الشاشة تعرض الأطباء (تخصص · عيادة · فرع · عدد زيارات) وتعدّل الحقول
// الطبية وحدها. الإنشاء في شاشة الموظفين: طبيب بلا عقد ولا مرتب سجل ناقص.
import { useState } from "react";
import { Link } from "react-router-dom";
import { apiGet, apiPatch, fmtMoney } from "../../api";
import { usePermissions } from "../../permissions";
import { Button } from "../../components/Button";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { EmptyState } from "../../components/EmptyState";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import { useMedicalLookups } from "./shared";

interface Doctor {
  id: number;
  code: string;
  full_name_ar: string;
  full_name_en: string;
  is_doctor: boolean;
  medical_specialty: string;
  consultation_fee: string;
  branch: number | null;
  branch_name: string;
  department: number | null;
  department_name: string;
  phone: string;
  email: string;
  status: string;
  visits_count: number;
}

interface DoctorForm {
  medical_specialty: string;
  department: string;
  consultation_fee: string;
  phone: string;
  email: string;
}

export default function DoctorsPage() {
  const { hasPerm } = usePermissions();
  const canEdit = hasPerm("medical:edit");
  const { companyId, departments } = useMedicalLookups();
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [editing, setEditing] = useState<Doctor | null>(null);
  const [form, setForm] = useState<DoctorForm>({
    medical_specialty: "",
    department: "",
    consultation_fee: "",
    phone: "",
    email: "",
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const query = () => {
    const q = new URLSearchParams({ company: String(companyId ?? 0) });
    if (debouncedSearch) q.set("search", debouncedSearch);
    return `/medical/doctors/?${q.toString()}`;
  };

  const doctors = useLoad<Doctor[]>(() => apiGet<Doctor[]>(query()), [companyId, debouncedSearch]);

  const startEdit = (doctor: Doctor) => {
    setError(null);
    setEditing(doctor);
    setForm({
      medical_specialty: doctor.medical_specialty ?? "",
      department: doctor.department != null ? String(doctor.department) : "",
      consultation_fee: doctor.consultation_fee ?? "",
      phone: doctor.phone ?? "",
      email: doctor.email ?? "",
    });
  };

  const save = async () => {
    if (!editing) return;
    setSaving(true);
    setError(null);
    try {
      await apiPatch(`/medical/doctors/${editing.id}/`, {
        medical_specialty: form.medical_specialty,
        department: form.department ? Number(form.department) : null,
        consultation_fee: form.consultation_fee || "0",
        phone: form.phone,
        email: form.email,
      });
      setEditing(null);
      doctors.retry();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حفظ بيانات الطبيب.");
    } finally {
      setSaving(false);
    }
  };

  const rows = doctors.data ?? [];

  return (
    <div>
      <PageHeader
        title="الأطباء"
        subtitle="أطباء العيادة من سجل الموظفين — التخصص والعيادة ورسوم الكشف"
      />
      <ErrorBox message={error} />

      {editing && (
        <Card title={`تعديل بيانات ${editing.full_name_ar}`}>
          <p className="muted small">
            الاسم والكود والعقد والمرتب تُعدَّل من شاشة الموظفين — هنا الحقول الطبية وحدها.
          </p>
          <form
            className="form-grid"
            onSubmit={(event) => {
              event.preventDefault();
              void save();
            }}
          >
            <label className="field">
              <span>التخصص الطبي</span>
              <input
                value={form.medical_specialty}
                onChange={(e) => setForm({ ...form, medical_specialty: e.target.value })}
              />
            </label>
            <label className="field">
              <span>العيادة / القسم</span>
              <select
                value={form.department}
                onChange={(e) => setForm({ ...form, department: e.target.value })}
              >
                <option value="">— بلا قسم —</option>
                {(departments.data ?? []).map((department) => (
                  <option key={department.id} value={String(department.id)}>
                    {department.name_ar}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>رسوم الكشف</span>
              <input
                value={form.consultation_fee}
                onChange={(e) => setForm({ ...form, consultation_fee: e.target.value })}
                inputMode="decimal"
              />
            </label>
            <label className="field">
              <span>الهاتف</span>
              <input value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} />
            </label>
            <label className="field">
              <span>البريد</span>
              <input value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
            </label>
            <div className="form-actions">
              <Button type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ"}
              </Button>
              <Button type="button" variant="outline-secondary" onClick={() => setEditing(null)}>
                إلغاء
              </Button>
            </div>
          </form>
        </Card>
      )}

      <Card title="قائمة الأطباء">
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث بالاسم أو الكود أو التخصص…"
          count={rows.length}
          onClear={() => setSearch("")}
        />
        {doctors.loading ? (
          <Loading />
        ) : doctors.error ? (
          <ErrorBox message={doctors.error} />
        ) : rows.length === 0 ? (
          <EmptyState
            title="مفيش أطباء مسجلين."
            description="سجّل الطبيب من شاشة الموظفين وفعّل عليه علامة «طبيب» — بعدها يظهر هنا وتقدر تعدّل تخصصه وعيادته ورسومه."
            action={
              <Link className="btn btn-primary" to="/hr/employees">
                فتح شاشة الموظفين
              </Link>
            }
          />
        ) : (
          <DataTable
            tableClassName="table--mobile-cards"
            rowKey={(row) => row.id}
            rows={rows}
            columns={[
              {
                key: "name",
                header: "الطبيب",
                text: true,
                render: (row) => (
                  <div>
                    <strong>{row.full_name_ar}</strong>
                    <div className="muted small">{row.code}</div>
                  </div>
                ),
              },
              { key: "specialty", header: "التخصص", render: (row) => row.medical_specialty || "—" },
              { key: "department", header: "العيادة", render: (row) => row.department_name || "—" },
              { key: "branch", header: "الفرع", render: (row) => row.branch_name || "—" },
              {
                key: "fee",
                header: "رسوم الكشف",
                numeric: true,
                render: (row) => fmtMoney(row.consultation_fee),
              },
              {
                key: "visits",
                header: "الزيارات",
                numeric: true,
                render: (row) => String(row.visits_count ?? 0),
              },
              {
                key: "actions",
                header: "إجراءات",
                render: (row) =>
                  canEdit ? (
                    <Button size="sm" variant="outline-primary" onClick={() => startEdit(row)}>
                      تعديل
                    </Button>
                  ) : (
                    "—"
                  ),
              },
            ]}
          />
        )}
      </Card>
    </div>
  );
}
