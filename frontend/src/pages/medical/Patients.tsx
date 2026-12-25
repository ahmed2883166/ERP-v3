import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  fmtMoney,
  medicalApi,
  type MedicalPatient,
} from "../../api";
import { usePermissions } from "../../permissions";
import { Card, CreatePermissionNotice, ErrorBox, Loading, PageHeader, useLoad, CreateLink,
  DataTable,
} from "../../components/ui";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import { BLOOD_TYPES, useMedicalLookups } from "./shared";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";

interface PatientForm {
  name: string;
  phone: string;
  age: string;
  gender: string;
  address: string;
  date_of_birth: string;
  national_id: string;
  blood_type: string;
  chronic_conditions: string;
  allergies: string;
  insurance_company: string;
  insurance_policy_number: string;
  insurance_coverage_pct: string;
  emergency_contact_name: string;
  emergency_contact_phone: string;
}

const EMPTY_FORM: PatientForm = {
  name: "",
  phone: "",
  age: "",
  gender: "MALE",
  address: "",
  date_of_birth: "",
  national_id: "",
  blood_type: "",
  chronic_conditions: "",
  allergies: "",
  insurance_company: "",
  insurance_policy_number: "",
  insurance_coverage_pct: "0",
  emergency_contact_name: "",
  emergency_contact_phone: "",
};

export default function PatientsPage() {
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("medical:create");
  const canEdit = hasPerm("medical:edit");
  const canDelete = hasPerm("medical:delete");
  const { companyId } = useMedicalLookups();

  const [formError, setFormError] = useState<string | null>(null);
  // شاشتان: القائمة ومسار الإضافة (التعديل يفضل في القائمة من صف الجدول).
  const isNew = Boolean(useMatch("/medical/patients/new"));
  const navigate = useNavigate();
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState<MedicalPatient | null>(null);
  const [form, setForm] = useState<PatientForm>(EMPTY_FORM);
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);

  const patientsQuery = () => {
    const q = new URLSearchParams();
    q.set("company", String(companyId ?? 0));
    if (debouncedSearch) q.set("search", debouncedSearch);
    return `/medical/patients/?${q.toString()}`;
  };

  const patients = useLoad<MedicalPatient[]>(
    () => apiGet<MedicalPatient[]>(patientsQuery()),
    [companyId, debouncedSearch],
  );

  const refresh = async () => {
    patients.setData(await apiGet<MedicalPatient[]>(patientsQuery()));
  };

  const setF = <K extends keyof PatientForm>(key: K, value: PatientForm[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const startCreate = () => {
    setEditing(null);
    setForm(EMPTY_FORM);
    setFormError(null);
  };

  const startEdit = (p: MedicalPatient) => {
    setEditing(p);
    setForm({
      name: p.name,
      phone: p.phone ?? "",
      age: p.age != null ? String(p.age) : "",
      gender: p.gender ?? "MALE",
      address: p.address ?? "",
      date_of_birth: p.date_of_birth ?? "",
      national_id: p.national_id ?? "",
      blood_type: p.blood_type ?? "",
      chronic_conditions: p.chronic_conditions ?? "",
      allergies: p.allergies ?? "",
      insurance_company: p.insurance_company ?? "",
      insurance_policy_number: p.insurance_policy_number ?? "",
      insurance_coverage_pct: String(p.insurance_coverage_pct ?? 0),
      emergency_contact_name: p.emergency_contact_name ?? "",
      emergency_contact_phone: p.emergency_contact_phone ?? "",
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
        name: form.name,
        phone: form.phone || "",
        age: form.age ? Number(form.age) : null,
        gender: form.gender,
        address: form.address || "",
        date_of_birth: form.date_of_birth || null,
        national_id: form.national_id || "",
        blood_type: form.blood_type || "",
        chronic_conditions: form.chronic_conditions || "",
        allergies: form.allergies || "",
        insurance_company: form.insurance_company || "",
        insurance_policy_number: form.insurance_policy_number || "",
        insurance_coverage_pct: Number(form.insurance_coverage_pct || 0),
        emergency_contact_name: form.emergency_contact_name || "",
        emergency_contact_phone: form.emergency_contact_phone || "",
      };
      if (editing) await medicalApi.patients.update(editing.id, body);
      else await medicalApi.patients.create(body);
      setForm(EMPTY_FORM);
      setEditing(null);
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/medical/patients");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ المريض");
    } finally {
      setSaving(false);
    }
  };

  const remove = async (p: MedicalPatient) => {
    if (!window.confirm(`حذف المريض ${p.name}؟`)) return;
    try {
      await medicalApi.patients.remove(p.id);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف المريض");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "إضافة مريض" : "المرضى"}
        subtitle={
          isNew
            ? canCreate
              ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
              : undefined
            : "ملفات المرضى — البيانات والتأمين ونسبة التغطية وجهة اتصال الطوارئ"
        }
      />
      {isNew && canCreate && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/medical/patients">← رجوع للقائمة</Link>
        </div>
      )}

      {isNew && !canCreate && (
        <CreatePermissionNotice
          subject="مريض"
          permission="medical:create"
          returnTo="/medical/patients"
        />
      )}
      {(isNew || editing) && (editing ? canEdit : canCreate) && (
        <Card title={editing ? `تعديل المريض ${editing.name}` : "إضافة مريض"}>
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>الاسم *</span>
              <input value={form.name} onChange={(e) => setF("name", e.target.value)} required />
            </label>
            <label className="field">
              <span>الهاتف</span>
              <input value={form.phone} onChange={(e) => setF("phone", e.target.value)} />
            </label>
            <label className="field">
              <span>تاريخ الميلاد</span>
              <DateInput value={form.date_of_birth} onChange={(v) => setF("date_of_birth", v)} />
            </label>
            <label className="field">
              <span>العمر</span>
              <input type="number" min="0" value={form.age} onChange={(e) => setF("age", e.target.value)} />
            </label>
            <label className="field">
              <span>النوع</span>
              <select value={form.gender} onChange={(e) => setF("gender", e.target.value)}>
                <option value="MALE">ذكر</option>
                <option value="FEMALE">أنثى</option>
              </select>
            </label>
            <label className="field">
              <span>فصيلة الدم</span>
              <select value={form.blood_type} onChange={(e) => setF("blood_type", e.target.value)}>
                <option value="">— غير معروفة —</option>
                {BLOOD_TYPES.map((b) => (
                  <option key={b} value={b}>{b}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>الرقم القومي</span>
              <input value={form.national_id} onChange={(e) => setF("national_id", e.target.value)} />
            </label>
            <label className="field">
              <span>العنوان</span>
              <input value={form.address} onChange={(e) => setF("address", e.target.value)} />
            </label>
            <label className="field">
              <span>أمراض مزمنة</span>
              <input value={form.chronic_conditions} onChange={(e) => setF("chronic_conditions", e.target.value)} />
            </label>
            <label className="field">
              <span>حساسية</span>
              <input value={form.allergies} onChange={(e) => setF("allergies", e.target.value)} />
            </label>
            <label className="field">
              <span>شركة التأمين</span>
              <input value={form.insurance_company} onChange={(e) => setF("insurance_company", e.target.value)} />
            </label>
            <label className="field">
              <span>رقم وثيقة التأمين</span>
              <input value={form.insurance_policy_number} onChange={(e) => setF("insurance_policy_number", e.target.value)} />
            </label>
            <label className="field">
              <span>نسبة تغطية التأمين %</span>
              <input type="number" step="0.01" min="0" max="100" value={form.insurance_coverage_pct} onChange={(e) => setF("insurance_coverage_pct", e.target.value)} />
            </label>
            <label className="field">
              <span>اسم جهة الاتصال للطوارئ</span>
              <input value={form.emergency_contact_name} onChange={(e) => setF("emergency_contact_name", e.target.value)} />
            </label>
            <label className="field">
              <span>هاتف الطوارئ</span>
              <input value={form.emergency_contact_phone} onChange={(e) => setF("emergency_contact_phone", e.target.value)} />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "حفظ المريض"}
              </Button>
          <Link className="btn btn-outline-secondary" to="/medical/patients">رجوع للقائمة</Link>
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
      <Card title="قائمة المرضى">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/medical/patients/new">+ جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث باسم المريض أو رقم الهاتف…"
          count={(patients.data ?? []).length}
          onClear={() => setSearch("")}
        />
        {patients.loading ? (
          <Loading />
        ) : patients.error ? (
          <ErrorBox message={patients.error} />
        ) : (patients.data ?? []).length === 0 ? (
          <p className="muted">لا يوجد مرضى بعد.</p>
        ) : (
          <div className="table-wrap">
            {/* بند ٤٥: سبعة أعمدة — تحت 700px تتحول بطاقات موسومة
                (`.table--mobile-cards`) بدل جدول مضغوط غير مقروء. */}
            <DataTable
              columns={[
                {
                  // «الهاتف» و«فصيلة الدم» نزلوا سطرًا ثانويًا تحت الاسم:
                  // عمودان كانا يخرجان الجدول عن الحاوية عند 1024.
                  key: "c1",
                  header: "المريض",
                  emphasis: "name",
                  render: (p) => p.name,
                  secondary: (p) =>
                    [p.phone || "—", p.blood_type ? `فصيلة ${p.blood_type}` : null,
                     p.emergency_contact_phone ? `طوارئ ${p.emergency_contact_phone}` : null]
                      .filter(Boolean)
                      .join(" · "),
                },
                { key: "c4", header: "شركة التأمين", render: (p) => p.insurance_company || "—" },
                {
                  key: "c5",
                  header: "التغطية",
                  numeric: true,
                  render: (p) => p.insurance_coverage_pct != null ? `${fmtMoney(p.insurance_coverage_pct)}%` : "—",
                },

                {
                  key: "actions",
                  header: "إجراءات",
                  render: (p) => (
                    <>{canEdit && (
                      <Button variant="outline-secondary" size="sm" type="button" onClick={() => startEdit(p)}>
                        تعديل
                      </Button>
                    )}{" "}{canDelete && (
                      <Button variant="outline-danger" size="sm" type="button" onClick={() => void remove(p)}>
                        حذف
                      </Button>
                    )}</>
                  ),
                },
              ]}
              rows={patients.data ?? []}
              rowKey={(p) => p.id}
              tableClassName="table--mobile-cards"
            />
          </div>
        )}
      </Card>
        </>
      )}
    </div>
  );
}
