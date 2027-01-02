import { useEffect, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate, useSearchParams } from "react-router-dom";
import {
  apiGet,
  fmtMoney,
  medicalApi,
  type LabOrder,
  type MedicalVisit,
  type Prescription,
  type Product,
} from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink,
  DataTable,
  type DataTableColumn,
} from "../../components/ui";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import { AdjustmentSelection, useAdjustmentSelection } from "../../components/InvoiceAdjustments";
import { fmtDateDMY, fmtDateTimeDMY } from "../../dates";
import { docNumber } from "../../labels";
import {
  LAB_KIND_AR,
  LAB_STATUS_AR,
  RX_STATUS_AR,
  StatusPill,
  today,
  useMedicalLookups,
  VISIT_STATUS_AR,
} from "./shared";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { EmptyState } from "../../components/EmptyState";
import { resolveDefaultBranch } from "../../hooks/useDefaultBranch";
import { ExtraOptions } from "../../components/ExtraOptions";

interface VisitForm {
  branch: string;
  patient: string;
  appointment: string;
  doctor: string;
  visit_date: string;
  diagnosis_code: string;
  diagnosis: string;
  temperature: string;
  pulse: string;
  blood_pressure: string;
  weight_kg: string;
  notes: string;
}

const EMPTY_FORM: Omit<VisitForm, "branch"> = {
  patient: "",
  appointment: "",
  doctor: "",
  visit_date: today(),
  diagnosis_code: "",
  diagnosis: "",
  temperature: "",
  pulse: "",
  blood_pressure: "",
  weight_kg: "",
  notes: "",
};

export default function VisitsPage() {

  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("medical:create");
  const canPost = hasPerm("medical:post");
  const canEdit = hasPerm("medical:edit");
  const [searchParams] = useSearchParams();
  const preselectAppointment = searchParams.get("appointment") ?? "";
  const { companyId, patients, appointments, doctors, branches, products } =
    useMedicalLookups();

  const [formError, setFormError] = useState<string | null>(null);
  // شاشتان: قائمة الزيارات ومسار إنشاء زيارة.
  const isNew = Boolean(useMatch("/medical/visits/new"));
  const navigate = useNavigate();
  const [detailError, setDetailError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // شاشة إنشاء: تبدأ بفرع الترويسة بدل حقل فارغ (بند ٩٩).
  const defaultBranch = resolveDefaultBranch();
  const [form, setForm] = useState<VisitForm>(() => ({ ...EMPTY_FORM, branch: defaultBranch }));
  const [selected, setSelected] = useState<MedicalVisit | null>(null);
  const [examFee, setExamFee] = useState("200");
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);

  const visitsQuery = () => {
    const q = new URLSearchParams();
    q.set("company", String(companyId ?? 0));
    if (debouncedSearch) q.set("search", debouncedSearch);
    return `/medical/visits/?${q.toString()}`;
  };

  const visits = useLoad<MedicalVisit[]>(
    () => apiGet<MedicalVisit[]>(visitsQuery()),
    [companyId, debouncedSearch],
  );

  const prescriptions = useLoad<Prescription[]>(
    () => medicalApi.prescriptions.list(companyId ?? 0),
    [companyId, selected?.id],
  );
  const labOrders = useLoad<LabOrder[]>(
    () => medicalApi.labOrders.list(companyId ?? 0),
    [companyId, selected?.id],
  );

  useEffect(() => {
    if (preselectAppointment && appointments.data) {
      const appt = appointments.data.find(
        (a) => String(a.id) === preselectAppointment,
      );
      if (appt) {
        setForm((prev) => ({
          ...prev,
          appointment: String(appt.id),
          patient: String(appt.patient),
          doctor: String(appt.doctor),
        }));
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [preselectAppointment, appointments.data]);

  useEffect(() => {
    if ((branches.data ?? []).length > 0 && !form.branch) {
      const main = branches.data!.find((b) => b.is_main) ?? branches.data![0];
      setForm((prev) => ({ ...prev, branch: String(main.id) }));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [branches.data]);

  const refreshVisits = async () => {
    visits.setData(await apiGet<MedicalVisit[]>(visitsQuery()));
  };

  const refreshDetail = async () => {
    prescriptions.setData(await medicalApi.prescriptions.list(companyId ?? 0));
    labOrders.setData(await medicalApi.labOrders.list(companyId ?? 0));
  };

  const setF = <K extends keyof VisitForm>(key: K, value: VisitForm[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    setFormError(null);
    setSaving(true);
    try {
      const body = {
        branch: Number(form.branch),
        patient: Number(form.patient),
        appointment: form.appointment ? Number(form.appointment) : null,
        doctor: Number(form.doctor),
        visit_date: form.visit_date,
        diagnosis_code: form.diagnosis_code || "",
        diagnosis: form.diagnosis || "",
        temperature: form.temperature ? Number(form.temperature) : null,
        pulse: form.pulse ? Number(form.pulse) : null,
        blood_pressure: form.blood_pressure || "",
        weight_kg: form.weight_kg ? Number(form.weight_kg) : null,
        notes: form.notes || "",
      };
      const created = await medicalApi.visits.create(body);
      setForm({ ...EMPTY_FORM, branch: form.branch });
      setSelected(created);
      await refreshVisits();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/medical/visits");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر إنشاء الزيارة");
    } finally {
      setSaving(false);
    }
  };

  const selectedRx = (prescriptions.data ?? []).find(
    (r) => r.visit === selected?.id,
  );
  const selectedLabs = (labOrders.data ?? []).filter(
    (l) => l.visit === selected?.id,
  );

  return (
    <div>
      <PageHeader
        title={isNew ? "إنشاء زيارة" : "الزيارات"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "الكشف والتشخيص — زيارة واحدة لكل موعد، وزيارة بلا موعد تعني دخول مباشر"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/medical/visits">← رجوع للقائمة</Link>
        </div>
      )}

      {isNew && canCreate && (
        <Card title="بيانات الزيارة">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>الفرع *</span>
              <select value={form.branch} onChange={(e) => setF("branch", e.target.value)} required>
                <option value="">— اختر الفرع —</option>
                {(branches.data ?? []).map((b) => (
                  <option key={b.id} value={String(b.id)}>{b.name}</option>
                ))}
              </select>
            </label>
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
              <span>الموعد (اختياري)</span>
              <select value={form.appointment} onChange={(e) => {
                const id = e.target.value;
                setF("appointment", id);
                const appt = (appointments.data ?? []).find((a) => String(a.id) === id);
                if (appt) {
                  setForm((prev) => ({
                    ...prev,
                    patient: String(appt.patient),
                    doctor: String(appt.doctor),
                  }));
                }
              }}>
                <option value="">— دخول مباشر بلا موعد —</option>
                {(appointments.data ?? [])
                  .filter((a) => a.status === "BOOKED" || a.status === "CONFIRMED")
                  .map((a) => (
                    <option key={a.id} value={String(a.id)}>
                      {a.patient_name} — {a.doctor_name} — {fmtDateTimeDMY(a.appointment_date)}
                    </option>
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
              <span>تاريخ الزيارة *</span>
              <DateInput value={form.visit_date} onChange={(v) => setF("visit_date", v)} required />
            </label>
                          {/* خيارات إضافية (قرار ٢ يناير): التشخيص والعلامات الحيوية
                  ثانوية — الفرع والمريض والموعد والطبيب وتاريخ الزيارة ظاهرين. */}
              <ExtraOptions label="خيارات إضافية (التشخيص والعلامات الحيوية)">
<label className="field">
              <span>كود التشخيص (ICD)</span>
              <input value={form.diagnosis_code} onChange={(e) => setF("diagnosis_code", e.target.value)} placeholder="مثال: J06.9" />
            </label>
            <label className="field">
              <span>التشخيص</span>
              <input value={form.diagnosis} onChange={(e) => setF("diagnosis", e.target.value)} />
            </label>
            <label className="field">
              <span>درجة الحرارة</span>
              <input type="number" step="0.1" value={form.temperature} onChange={(e) => setF("temperature", e.target.value)} />
            </label>
            <label className="field">
              <span>النبض</span>
              <input type="number" value={form.pulse} onChange={(e) => setF("pulse", e.target.value)} />
            </label>
            <label className="field">
              <span>ضغط الدم</span>
              <input value={form.blood_pressure} onChange={(e) => setF("blood_pressure", e.target.value)} placeholder="120/80" />
            </label>
            <label className="field">
              <span>الوزن (كجم)</span>
              <input type="number" step="0.01" value={form.weight_kg} onChange={(e) => setF("weight_kg", e.target.value)} />
            </label>
            <label className="field">
              <span>ملاحظات</span>
              <input value={form.notes} onChange={(e) => setF("notes", e.target.value)} />
            </label>
              </ExtraOptions>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "إنشاء الزيارة"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/medical/visits">رجوع للقائمة</Link>
            </div>
          </form>
          <ErrorBox message={formError} />
        </Card>
      )}

      {selected && (
        <VisitDetail
          companyId={companyId}
          visit={selected}
          rx={selectedRx}
          labs={selectedLabs}
          products={products.data ?? []}
          canPost={canPost}
          canEdit={canEdit}
          canCreate={canCreate}
          examFee={examFee}
          setExamFee={setExamFee}
          detailError={detailError}
          setDetailError={setDetailError}
          onRefresh={async () => {
            await refreshDetail();
            await refreshVisits();
            const fresh = await medicalApi.visits.get(selected.id);
            setSelected(fresh);
          }}
        />
      )}

      {!isNew && (
        <>
      <Card title="قائمة الزيارات">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/medical/visits/new">+ زيارة جديدة</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث باسم المريض…"
          count={(visits.data ?? []).length}
          onClear={() => setSearch("")}
        />
        {visits.loading ? (
          <Loading />
        ) : visits.error ? (
          <ErrorBox message={visits.error} />
        ) : (visits.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد زيارات بعد." />
        ) : (
          <DataTable
            columns={[
              { key: "c1", header: "رقم الزيارة", render: (v) => docNumber(v) },
              {
                // «الطبيب» و«التشخيص» نزلوا سطرًا ثانويًا تحت اسم المريض:
                // عمودان كانا يخرجان الجدول عن الحاوية عند 1024.
                key: "c2",
                header: "المريض",
                emphasis: "name",
                render: (v) => v.patient_name || (v.patient != null ? `#${v.patient}` : "—"),
                secondary: (v) =>
                  [v.doctor_name || (v.doctor != null ? `#${v.doctor}` : null), v.diagnosis]
                    .filter(Boolean)
                    .join(" · ") || "—",
              },
              {
                key: "c4",
                header: "التاريخ",
                className: "nowrap",
                render: (v) => fmtDateDMY(v.visit_date),
              },

              {
                key: "c6",
                header: "الحالة",
                render: (v) => <StatusPill status={v.status} labels={VISIT_STATUS_AR} />,
              },
              {
                key: "actions",
                header: "إجراءات",
                render: (v) => (
                  <><Button variant="outline-primary" size="sm" type="button" onClick={() => setSelected(v)}>
                    التفاصيل
                  </Button>{" "}{v.has_invoice && (
                    <Link className="btn btn-sm btn-outline-secondary" to="/medical/invoices">
                      الفاتورة
                    </Link>
                  )}</>
                ),
              },
            ]}
            rows={visits.data ?? []}
            rowKey={(v) => v.id}
  tableClassName="table--mobile-cards"
/>
        )}
      </Card>
        </>
      )}
    </div>
  );
}

function VisitDetail({
  companyId,
  visit,
  rx,
  labs,
  products,
  canPost,
  canEdit,
  canCreate,
  examFee,
  setExamFee,
  detailError,
  setDetailError,
  onRefresh,
}: {
  companyId: number | null;
  visit: MedicalVisit;
  rx?: Prescription;
  labs: LabOrder[];
  products: Product[];
  canPost: boolean;
  canEdit: boolean;
  canCreate: boolean;
  examFee: string;
  setExamFee: (v: string) => void;
  detailError: string | null;
  setDetailError: (v: string | null) => void;
  onRefresh: () => Promise<void>;
}) {
  const [journalFor, setJournalFor] = useState<number | null>(null);
  // عدّاد الشاشة: روشتات فيها بنود صُرفت بتشغيلة بلا طبقات تكلفة — الحالة
  // متسجّلة، والعدّاد بيخليها ظاهرة لحد ما تتصلح.
  const flagged = useLoad<{ count: number }>(
    () => medicalApi.prescriptions.flaggedCount(companyId ?? 0),
    [companyId, rx?.id],
  );

  const [rxProduct, setRxProduct] = useState("");
  const [rxQty, setRxQty] = useState("1");
  const [rxDosage, setRxDosage] = useState("");
  const [rxDuration, setRxDuration] = useState("");
  const [rxExternal, setRxExternal] = useState("");
  const [labKind, setLabKind] = useState("LAB");
  const [labName, setLabName] = useState("");
  const [labPrice, setLabPrice] = useState("");
  const [busy, setBusy] = useState(false);
  const adjustmentSelection = useAdjustmentSelection(
    "/medical/invoice-adjustment-items/", companyId, "patient", visit.patient,
  );

  const wrap = async (fn: () => Promise<unknown>) => {
    setDetailError(null);
    setBusy(true);
    try {
      await fn();
      await onRefresh();
    } catch (err) {
      setDetailError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    } finally {
      setBusy(false);
    }
  };

  const addRxLine = () =>
    canCreate && wrap(async () => {
      let prescription = rx;
      if (!prescription) {
        prescription = await medicalApi.prescriptions.create({ visit: visit.id, lines: [] });
      }
      if (rxProduct) {
        await medicalApi.prescriptionLines.create({
          prescription: prescription.id,
          product: Number(rxProduct),
          dosage: rxDosage || "",
          duration: rxDuration || "",
          quantity: Number(rxQty || 1),
        });
      } else if (rxExternal.trim()) {
        await medicalApi.prescriptionLines.create({
          prescription: prescription.id,
          medicine_name: rxExternal.trim(),
          dosage: rxDosage || "",
          duration: rxDuration || "",
          quantity: Number(rxQty || 1),
        });
      } else {
        throw new Error("اختر دواء من المخزون أو اكتب اسم دواء خارجي.");
      }
      setRxProduct("");
      setRxQty("1");
      setRxDosage("");
      setRxDuration("");
      setRxExternal("");
    });

  const addLab = () =>
    canCreate && wrap(async () => {
      if (!labName.trim() || !labPrice) throw new Error("اسم الفحص وسعره مطلوبان.");
      await medicalApi.labOrders.create({
        visit: visit.id,
        kind: labKind,
        test_name: labName.trim(),
        price: Number(labPrice),
      });
      setLabName("");
      setLabPrice("");
    });

  return (
    <Card title={`تفاصيل الزيارة ${docNumber(visit)} — ${visit.patient_name ?? ""}`}>
      <p className="muted">
        التشخيص: {visit.diagnosis || "—"} {visit.diagnosis_code ? `(${visit.diagnosis_code})` : ""} —{" "}
        حرارة {visit.temperature ?? "—"} — نبض {visit.pulse ?? "—"} — ضغط {visit.blood_pressure || "—"} — وزن {visit.weight_kg ?? "—"}
      </p>
      {visit.status === "OPEN" && canEdit && (
        <div className="form-actions" style={{ marginBottom: "0.75rem" }}>
          <Button variant="outline-danger" type="button" onClick={() => {
              if (!window.confirm("إلغاء الزيارة؟ لا يمكن متابعة إجراءاتها بعد الإلغاء.")) return;
              void wrap(async () => {
                await medicalApi.visits.cancel(visit.id);
                await onRefresh();
              });
            }}
          >
            إلغاء الزيارة
          </Button>
        </div>
      )}

      <h3>
        الروشتة {rx && <StatusPill status={rx.status} labels={RX_STATUS_AR} />}
        {rx?.journal_entry ? (
          <JournalInlineLink
            number={rx.journal_number}
            onClick={() => setJournalFor(Number(rx.journal_entry))}
          />
        ) : null}
      </h3>
      {(flagged.data?.count ?? 0) > 0 && (
        <div className="alert alert-warning py-2" role="alert">
          {flagged.data?.count} روشتة فيها صرف بتشغيلة بلا طبقات تكلفة — راجع البنود المعلَّمة واصلّح التشغيلات.
        </div>
      )}
      {(rx?.lines ?? []).length > 0 && (
        <DataTable
          columns={[
            { key: "c1", header: "الدواء", render: (l) => l.medicine_name },
            { key: "c2", header: "الجرعة", render: (l) => l.dosage || "—" },
            { key: "c3", header: "المدة", render: (l) => l.duration || "—" },
            { key: "c4", header: "الكمية", render: (l) => String(l.quantity) },
            {
              key: "c5",
              header: "التكلفة",
              render: (l) => l.total_cost != null ? String(l.total_cost) : "—",
            },
            {
              key: "c6",
              header: "الحالة",
              render: (l) => (
                <>{l.dispensed ? "تم الصرف" : l.external ? "خارجي" : "لم يُصرف"}{l.has_missing_batch_layers && (
                  <div className="text-warning small" role="status">
                    ⚠ صُرف بلا طبقة تكلفة:{" "}
                    {(l.batch_layers_missing ?? []).map((row) => row.batch_number).join("، ")}
                  </div>
                )}</>
              ),
            },
          ]}
          rows={rx?.lines ?? []}
          rowKey={(l) => l.id}
  tableClassName="table--mobile-cards"
/>
      )}
      {visit.status === "OPEN" && (canCreate || (canPost && rx?.status === "DRAFT")) && (
        <div className="form-grid">
          {canCreate && <>
          <label className="field">
            <span>دواء من المخزون</span>
            <select value={rxProduct} onChange={(e) => setRxProduct(e.target.value)}>
              <option value="">— اختر الدواء —</option>
              {products.map((p) => (
                <option key={p.id} value={String(p.id)}>{p.name} — سعر البيع {String(p.sale_price)}</option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>أو دواء خارجي بالاسم</span>
            <input value={rxExternal} onChange={(e) => setRxExternal(e.target.value)} placeholder="اسم الدواء" />
          </label>
          <label className="field">
            <span>الكمية</span>
            <input type="number" step="0.001" min="0" value={rxQty} onChange={(e) => setRxQty(e.target.value)} />
          </label>
          <label className="field">
            <span>الجرعة</span>
            <input value={rxDosage} onChange={(e) => setRxDosage(e.target.value)} placeholder="قرص كل 8 ساعات" />
          </label>
          <label className="field">
            <span>المدة</span>
            <input value={rxDuration} onChange={(e) => setRxDuration(e.target.value)} placeholder="5 أيام" />
          </label>
          </>}
          <div className="form-actions">
            {canCreate && <Button variant="outline-primary" type="button" onClick={() => void addRxLine()} disabled={busy}>
              إضافة سطر للروشتة
            </Button>}
            {canPost && rx && rx.status === "DRAFT" && (
              <Button variant="primary" type="button" onClick={() => {
                void wrap(async () => {
                  // تحذير قبل الصرف: الدواء لسه في المخزن، فالمستخدم يشوف
                  // التشغيلات بلا طبقات ويأكّد قبل ما يخرج.
                  const precheck = await medicalApi.prescriptions.dispensePrecheck(rx.id);
                  const missing = precheck.batches ?? [];
                  if (missing.length > 0) {
                    const names = missing
                      .map((row) => `${row.batch_number} (${row.medicine_name}) × ${row.quantity}`)
                      .join("\n");
                    if (
                      !window.confirm(
                        `تحذير: التشغيلات التالية بلا طبقات تكلفة:\n${names}\n\n` +
                          "الصرف سيمرّ وتُسجَّل التشغيلة على البند للمراجعة. تأكد الصرف؟",
                      )
                    )
                      return;
                    await medicalApi.prescriptions.dispense(rx.id, { confirmMissingBatchLayers: true });
                    return;
                  }
                  if (!window.confirm("صرف الوصفة من المخزون؟ سيُخصم الدواء من رصيد المخزن ويُسجَّل صرفه على الزيارة.")) return;
                  await medicalApi.prescriptions.dispense(rx.id);
                });
              }} disabled={busy}>
                صرف الروشتة من المخزون
              </Button>
            )}
          </div>
        </div>
      )}

      <h3>طلبات الفحوصات</h3>
      {labs.length > 0 && (
        <DataTable
          columns={[
            { key: "c1", header: "النوع", render: (l) => LAB_KIND_AR[l.kind] ?? l.kind },
            { key: "c2", header: "الفحص", text: true, render: (l) => l.test_name },
            { key: "c3", header: "السعر", numeric: true, render: (l) => fmtMoney(Number(l.price)) },
            { key: "c4", header: "الحالة", render: (l) => <StatusPill status={l.status} labels={LAB_STATUS_AR} /> },
            { key: "c5", header: "النتيجة", text: true, render: (l) => l.result_text || "—" },
            ...(canEdit
              ? ([
                  {
                    key: "actions",
                    header: "إجراءات",
                    render: (l) =>
                      l.status === "ORDERED" ? (
                        <>
                          <Button variant="outline-primary" size="sm" type="button" onClick={() => {
                            const r = window.prompt("نص النتيجة:", "");
                            if (r != null && r.trim()) {
                              void wrap(() => medicalApi.labOrders.recordResult(l.id, { result_text: r.trim() }));
                            }
                          }}>
                            تسجيل النتيجة
                          </Button>{" "}
                          <Button variant="outline-danger" size="sm" type="button" onClick={() => {
                            if (!window.confirm("إلغاء طلب الفحص؟ لن يُسجَّل له نتيجة بعد الإلغاء.")) return;
                            void wrap(() => medicalApi.labOrders.cancel(l.id));
                          }} disabled={busy}>
                            إلغاء
                          </Button>
                        </>
                      ) : null,
                  },
                ] as DataTableColumn<LabOrder>[])
              : []),
          ] as DataTableColumn<typeof labs[number]>[]}
          rows={labs}
          rowKey={(l) => l.id}
          tableClassName="table--mobile-cards"
        />
      )}
      {visit.status === "OPEN" && canCreate && (
        <div className="form-grid">
          <label className="field">
            <span>نوع الفحص</span>
            <select value={labKind} onChange={(e) => setLabKind(e.target.value)}>
              <option value="LAB">تحليل</option>
              <option value="RADIOLOGY">أشعة</option>
            </select>
          </label>
          <label className="field">
            <span>اسم الفحص *</span>
            <input value={labName} onChange={(e) => setLabName(e.target.value)} />
          </label>
          <label className="field">
            <span>السعر *</span>
            <input type="number" step="0.01" min="0" value={labPrice} onChange={(e) => setLabPrice(e.target.value)} />
          </label>
          <div className="form-actions">
            <Button variant="outline-primary" type="button" onClick={() => void addLab()} disabled={busy}>
              إضافة طلب فحص
            </Button>
          </div>
        </div>
      )}

      {visit.status === "OPEN" && canCreate && canPost && !visit.has_invoice && (
        <div className="form-grid">
          <label className="field">
            <span>رسوم الكشف *</span>
            <input type="number" step="0.01" min="0" value={examFee} onChange={(e) => setExamFee(e.target.value)} />
          </label>
          <AdjustmentSelection items={adjustmentSelection.items} selected={adjustmentSelection.selected} setSelected={adjustmentSelection.setSelected} />
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => {
              const total = Number(examFee) || 0;
              if (
                !window.confirm(
                  `إنشاء فاتورة الزيارة برسوم كشف ${fmtMoney(total)} قبل الإضافات/الخصومات وترحيلها فورًا؟` +
                    " الترحيل يُثبت الإيراد، ولا تُعدّل بعد الترحيل إلا بالعكس.",
                )
              )
                return;
              void wrap(async () => {
                let inv: { id: number } | null = null;
                try {
                  inv = await medicalApi.visits.createInvoice(visit.id, { examination_fee: Number(examFee), adjustments: adjustmentSelection.payload });
                } catch (err) {
                  throw err;
                }
                try {
                  await medicalApi.invoices.post(inv.id);
                } catch (err) {
                  // الفاتورة أُنشئت مسودة والترحيل فشل: الرسالة تقول ذلك
                  // بوضوح بدل ما يُعاد الإنشاء فيُرفض بتكرار الفاتورة.
                  throw new Error(
                    `أُنشئت الفاتورة كمسودة، لكن ترحيلها فشل: ${err instanceof Error ? err.message : "خطأ غير متوقع"}.` +
                      " رحّلها من شاشة فواتير الطبيب — لا تُعِد إنشاءها.",
                  );
                }
              });
            }} disabled={busy}>
              إنشاء الفاتورة وترحيلها
            </Button>
          </div>
        </div>
      )}
      {visit.has_invoice && (
        <p className="muted">
          الزيارة مفوترة — <Link to="/medical/invoices">عرض فواتير الزيارات</Link>
        </p>
      )}
      <ErrorBox message={detailError} />
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد صرف الروشتة" onClose={() => setJournalFor(null)} />
      )}
    </Card>
  );
}
