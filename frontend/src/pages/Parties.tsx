// شاشة الأطراف الموحّدة (٢٧/١٢) — todo: «شاشة طرف واحدة تتفاعل مع كل موديول».
//
// شاشة واحدة لكل أنواع الأطراف، والموديول هو اللي بيحدد اللي يظهر:
//   عميل        → حد الائتمان · مهلة السماح · الرصيد
//   مورد        → شروط التوريد · الرصيد
//   مقاول باطن  → نسبة المحتجز · المستخلصات
//   مريض        → الملف · التأمين
//   صاحب عربية  → البلد · العربيات · المطالبات والعهد
//
// قواعد ثابتة في الشاشة:
// - قراءة فقط: كل نوع بيقرأ من endpoint الموديول نفسه (نفس الأرقام اللي
//   شاشة الموديول بتعرضها)، والتعديل والإنشاء يفضلوا في شاشة الموديول —
//   فمفيش نموذج مكرر ولا حساب موازي.
// - تاب النوع بيظهر لصاحب صلاحية الموديول بس؛ واللي مالوش صلاحية نوع
//   مايشوفش بياناته ولا بيتبعت له أي طلب.
// - مفيش سجل جديد ولا ترحيل بيانات: البطاقة بتعرض سجل الطرف الموجود نفسه.
import { useState } from "react";
import { Link } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  type MedicalPatient,
  type Partner,
  type Subcontractor,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Button } from "../components/Button";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { EmptyState } from "../components/EmptyState";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { oneOfParam } from "../deepLink";

/** صاحب العربية = مورد + ملف مالك (OwnerProfile) في موديول النقل. */
interface OwnerProfileRow {
  id: number;
  owner: number;
  owner_name?: string;
  owner_phone?: string;
  country?: string;
  country_display?: string;
  notes?: string;
  vehicles_count?: number;
}

type PartyKey = "client" | "supplier" | "subcontractor" | "patient" | "owner";
const PARTY_KEYS: readonly PartyKey[] = ["client", "supplier", "subcontractor", "patient", "owner"];

const CREDIT_LABELS: Record<string, { label: string; tone: string | null }> = {
  ok: { label: "ضمن الحد", tone: "badge-on" },
  near: { label: "قريب من الحد", tone: null },
  over: { label: "تجاوز الحد", tone: "badge-off" },
};

/** صف تفاصيل: عنوان وقيمة — كل نوع بيعرض حقوله هو بس. */
function Field({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="kv-row">
      <span className="kv-label">{label}</span>
      <span className="kv-value">{value === "" || value === null || value === undefined ? "—" : value}</span>
    </div>
  );
}

function DetailsCard({
  title,
  fields,
  links,
  onClose,
}: {
  title: string;
  fields: { label: string; value: React.ReactNode }[];
  links: { to: string; label: string }[];
  onClose: () => void;
}) {
  return (
    <Card title={`بطاقة الطرف — ${title}`}>
      <div className="kv-list">
        {fields.map((field) => (
          <Field key={field.label} label={field.label} value={field.value} />
        ))}
      </div>
      <div className="form-actions" style={{ marginTop: 12 }}>
        {links.map((link) => (
          <Link key={link.to} className="btn btn-outline-secondary btn-sm" to={link.to}>
            {link.label}
          </Link>
        ))}
        <Button variant="outline-secondary" size="sm" onClick={onClose}>
          إغلاق
        </Button>
      </div>
    </Card>
  );
}

function ClientTab({ companyId, search }: { companyId: number; search: string }) {
  const [selected, setSelected] = useState<Partner | null>(null);
  const rows = useLoad<Partner[]>(
    () => apiGet<Partner[]>(`/partners/customers/?company=${companyId}&search=${encodeURIComponent(search)}`),
    [companyId, search],
  );
  const terms = useLoad<{ id: number; name: string }[]>(
    () => apiGet(`/partners/payment-terms/?company=${companyId}`),
    [companyId],
  );
  const termName = (id?: number | null) => terms.data?.find((term) => term.id === id)?.name ?? "—";
  const list = rows.data ?? [];

  return (
    <>
      <Card title="العملاء">
        {rows.loading ? (
          <Loading />
        ) : rows.error ? (
          <ErrorBox message={rows.error} />
        ) : list.length === 0 ? (
          <EmptyState title="لا يوجد عملاء مطابقين." />
        ) : (
          <DataTable
            columns={[
              { key: "name", header: "العميل", text: true, render: (row) => row.name },
              { key: "phone", header: "الهاتف", text: true, render: (row) => row.phone || "—" },
              { key: "credit_limit", header: "حد الائتمان", numeric: true, render: (row) => fmtMoney(row.credit_limit ?? 0) },
              { key: "outstanding", header: "الرصيد", numeric: true, render: (row) => fmtMoney(row.outstanding ?? 0) },
              {
                key: "credit_status",
                header: "الائتمان",
                render: (row) => {
                  const badge = CREDIT_LABELS[String(row.credit_status ?? "ok")];
                  if (!badge) return "—";
                  return badge.tone ? (
                    <span className={`badge ${badge.tone}`}>{badge.label}</span>
                  ) : (
                    <span className="muted">{badge.label}</span>
                  );
                },
              },
              {
                key: "terms",
                header: "مهلة السماح",
                render: (row) =>
                  row.payment_terms_days != null ? `${row.payment_terms_days} يوم` : termName(row.payment_term),
              },
              {
                key: "open",
                header: "",
                render: (row) => (
                  <Button variant="outline-secondary" size="sm" onClick={() => setSelected(row)}>
                    البطاقة
                  </Button>
                ),
              },
            ]}
            rows={list}
            rowKey={(row) => row.id}
            tableClassName="table--mobile-cards"
          />
        )}
      </Card>
      {selected && (
        <DetailsCard
          title={selected.name}
          onClose={() => setSelected(null)}
          fields={[
            { label: "الهاتف", value: selected.phone },
            { label: "البريد", value: selected.email },
            { label: "الرقم الضريبي", value: selected.tax_number },
            { label: "العنوان", value: selected.address },
            { label: "حد الائتمان", value: fmtMoney(selected.credit_limit ?? 0) },
            { label: "الرصيد الحالي", value: fmtMoney(selected.outstanding ?? 0) },
            { label: "مهلة السماح", value: selected.payment_terms_days != null ? `${selected.payment_terms_days} يوم` : termName(selected.payment_term) },
            { label: "شرط السداد", value: termName(selected.payment_term) },
            { label: "خصم العميل (نسبة)", value: `${selected.discount_percent ?? 0}%` },
            { label: "خصم العميل (مبلغ ثابت)", value: fmtMoney(selected.discount_fixed ?? 0) },
            { label: "الرصيد الافتتاحي", value: fmtMoney(selected.opening_balance ?? 0) },
          ]}
          links={[
            // الرابط كان بيفتح الكشف فاضي (بلا الطرف) فيعيد المستخدم
            // الاختيار من الأول. الكشف يقرأ ?partner=&partner_type= ويبدأ
            // على نفس الطرف فورًا (PartnerStatement.tsx:108-116).
            {
              to: `/reports/statement?party=partner&partner=${selected.id}&partner_type=customer`,
              label: "كشف حساب العميل",
            },
            { to: "/partners", label: "شاشة العملاء والموردين" },
          ]}
        />
      )}
    </>
  );
}

function SupplierTab({ companyId, search }: { companyId: number; search: string }) {
  const [selected, setSelected] = useState<Partner | null>(null);
  const rows = useLoad<Partner[]>(
    () => apiGet<Partner[]>(`/partners/suppliers/?company=${companyId}&search=${encodeURIComponent(search)}`),
    [companyId, search],
  );
  const terms = useLoad<{ id: number; name: string }[]>(
    () => apiGet(`/partners/payment-terms/?company=${companyId}`),
    [companyId],
  );
  const termName = (id?: number | null) => terms.data?.find((term) => term.id === id)?.name ?? "—";
  const list = rows.data ?? [];

  return (
    <>
      <Card title="الموردون">
        {rows.loading ? (
          <Loading />
        ) : rows.error ? (
          <ErrorBox message={rows.error} />
        ) : list.length === 0 ? (
          <EmptyState title="لا يوجد موردون مطابقون." />
        ) : (
          <DataTable
            columns={[
              { key: "name", header: "المورد", text: true, render: (row) => row.name },
              { key: "phone", header: "الهاتف", text: true, render: (row) => row.phone || "—" },
              { key: "outstanding", header: "الرصيد", numeric: true, render: (row) => fmtMoney(row.outstanding ?? 0) },
              { key: "term", header: "شرط السداد", render: (row) => termName(row.payment_term) },
              {
                key: "days",
                header: "مهلة السداد",
                render: (row) => (row.payment_terms_days != null ? `${row.payment_terms_days} يوم` : "—"),
              },
              {
                key: "open",
                header: "",
                render: (row) => (
                  <Button variant="outline-secondary" size="sm" onClick={() => setSelected(row)}>
                    البطاقة
                  </Button>
                ),
              },
            ]}
            rows={list}
            rowKey={(row) => row.id}
            tableClassName="table--mobile-cards"
          />
        )}
      </Card>
      {selected && (
        <DetailsCard
          title={selected.name}
          onClose={() => setSelected(null)}
          fields={[
            { label: "الهاتف", value: selected.phone },
            { label: "البريد", value: selected.email },
            { label: "الرقم الضريبي", value: selected.tax_number },
            { label: "العنوان", value: selected.address },
            { label: "الرصيد الحالي", value: fmtMoney(selected.outstanding ?? 0) },
            { label: "شرط السداد", value: termName(selected.payment_term) },
            { label: "مهلة السداد", value: selected.payment_terms_days != null ? `${selected.payment_terms_days} يوم` : "—" },
            { label: "الرصيد الافتتاحي", value: fmtMoney(selected.opening_balance ?? 0) },
          ]}
          links={[
            // الرابط كان بيفتح الكشف فاضي (بلا الطرف) فيعيد المستخدم
            // الاختيار من الأول. الكشف يقرأ ?partner=&partner_type= ويبدأ
            // على نفس الطرف فورًا (PartnerStatement.tsx:108-116).
            {
              to: `/reports/statement?party=partner&partner=${selected.id}&partner_type=supplier`,
              label: "كشف حساب المورّد",
            },
            { to: "/partners", label: "شاشة العملاء والموردين" },
          ]}
        />
      )}
    </>
  );
}

function SubcontractorTab({ companyId, search }: { companyId: number; search: string }) {
  const [selected, setSelected] = useState<Subcontractor | null>(null);
  const rows = useLoad<Subcontractor[]>(
    () => apiGet<Subcontractor[]>(`/contracting/subcontractors/?company=${companyId}`),
    [companyId],
  );
  const list = (rows.data ?? []).filter(
    (row) => !search || row.name.toLowerCase().includes(search.toLowerCase()) || (row.phone ?? "").includes(search),
  );

  return (
    <>
      <Card title="مقاولو الباطن">
        {rows.loading ? (
          <Loading />
        ) : rows.error ? (
          <ErrorBox message={rows.error} />
        ) : list.length === 0 ? (
          <EmptyState title="لا يوجد مقاولو باطن مطابقون." />
        ) : (
          <DataTable
            columns={[
              { key: "name", header: "المقاول", text: true, render: (row) => row.name },
              { key: "specialty", header: "التخصص", text: true, render: (row) => row.specialty || "—" },
              { key: "phone", header: "الهاتف", text: true, render: (row) => row.phone || "—" },
              { key: "tax", header: "الرقم الضريبي", text: true, render: (row) => row.tax_number || "—" },
              {
                key: "active",
                header: "الحالة",
                render: (row) =>
                  row.is_active === false ? (
                    <span className="badge badge-off">موقوف</span>
                  ) : (
                    <span className="badge badge-on">نشط</span>
                  ),
              },
              {
                key: "open",
                header: "",
                render: (row) => (
                  <Button variant="outline-secondary" size="sm" onClick={() => setSelected(row)}>
                    البطاقة
                  </Button>
                ),
              },
            ]}
            rows={list}
            rowKey={(row) => row.id}
            tableClassName="table--mobile-cards"
          />
        )}
      </Card>
      {selected && (
        <DetailsCard
          title={selected.name}
          onClose={() => setSelected(null)}
          fields={[
            { label: "التخصص", value: selected.specialty },
            { label: "الهاتف", value: selected.phone },
            { label: "الرقم الضريبي", value: selected.tax_number },
            { label: "المورد المرتبط", value: selected.supplier_name },
            { label: "الحالة", value: selected.is_active === false ? "موقوف" : "نشط" },
            { label: "المحتجز والمستخلصات", value: "في عقود المقاولة تحت اسمه" },
          ]}
          links={[
            // الكشف يقرأ ?subcontractor= ويفتح على نفس المقاول.
            {
              to: `/reports/statement?party=subcontractor&subcontractor=${selected.id}`,
              label: "كشف حساب المقاول",
            },
            { to: "/contracting/subcontractors", label: "شاشة مقاولي الباطن" },
          ]}
        />
      )}
    </>
  );
}

function PatientTab({ companyId, search }: { companyId: number; search: string }) {
  const [selected, setSelected] = useState<MedicalPatient | null>(null);
  const rows = useLoad<MedicalPatient[]>(
    () => apiGet<MedicalPatient[]>(`/medical/patients/?company=${companyId}`),
    [companyId],
  );
  const list = (rows.data ?? []).filter(
    (row) => !search || row.name.toLowerCase().includes(search.toLowerCase()) || (row.phone ?? "").includes(search),
  );

  return (
    <>
      <Card title="المرضى">
        {rows.loading ? (
          <Loading />
        ) : rows.error ? (
          <ErrorBox message={rows.error} />
        ) : list.length === 0 ? (
          <EmptyState title="لا يوجد مرضى مطابقون." />
        ) : (
          <DataTable
            columns={[
              { key: "name", header: "المريض", text: true, render: (row) => row.name },
              { key: "phone", header: "الهاتف", text: true, render: (row) => row.phone || "—" },
              { key: "age", header: "العمر", render: (row) => (row.age == null ? "—" : row.age) },
              { key: "gender", header: "النوع", render: (row) => (row.gender === "FEMALE" ? "أنثى" : "ذكر") },
              { key: "blood", header: "فصيلة الدم", render: (row) => row.blood_type || "—" },
              { key: "insurance", header: "شركة التأمين", text: true, render: (row) => row.insurance_company || "—" },
              {
                key: "coverage",
                header: "التغطية",
                render: (row) => (row.insurance_coverage_pct ? `${row.insurance_coverage_pct}%` : "—"),
              },
              {
                key: "open",
                header: "",
                render: (row) => (
                  <Button variant="outline-secondary" size="sm" onClick={() => setSelected(row)}>
                    البطاقة
                  </Button>
                ),
              },
            ]}
            rows={list}
            rowKey={(row) => row.id}
            tableClassName="table--mobile-cards"
          />
        )}
      </Card>
      {selected && (
        <DetailsCard
          title={selected.name}
          onClose={() => setSelected(null)}
          fields={[
            { label: "الهاتف", value: selected.phone },
            { label: "العمر / النوع", value: `${selected.age ?? "—"} / ${selected.gender === "FEMALE" ? "أنثى" : "ذكر"}` },
            { label: "الرقم القومي", value: selected.national_id },
            { label: "فصيلة الدم", value: selected.blood_type },
            { label: "أمراض مزمنة", value: selected.chronic_conditions },
            { label: "حساسية", value: selected.allergies },
            { label: "شركة التأمين", value: selected.insurance_company },
            { label: "رقم الوثيقة", value: selected.insurance_policy_number },
            { label: "نسبة التغطية", value: selected.insurance_coverage_pct ? `${selected.insurance_coverage_pct}%` : "—" },
            { label: "جهة الاتصال للطوارئ", value: `${selected.emergency_contact_name ?? "—"} · ${selected.emergency_contact_phone ?? "—"}` },
          ]}
          links={[
            // الكشف يقرأ ?patient= ويفتح على نفس المريض.
            {
              to: `/reports/statement?party=patient&patient=${selected.id}`,
              label: "كشف حساب المريض",
            },
            { to: "/medical/patients", label: "شاشة المرضى" },
          ]}
        />
      )}
    </>
  );
}

function OwnerTab({ companyId, search }: { companyId: number; search: string }) {
  const [selected, setSelected] = useState<OwnerProfileRow | null>(null);
  const rows = useLoad<OwnerProfileRow[]>(
    () => apiGet<OwnerProfileRow[]>(`/logistics/owner-profiles/?company=${companyId}`),
    [companyId],
  );
  const list = (rows.data ?? []).filter(
    (row) =>
      !search ||
      (row.owner_name ?? "").toLowerCase().includes(search.toLowerCase()) ||
      (row.owner_phone ?? "").includes(search),
  );

  return (
    <>
      <Card title="أصحاب العربيات">
        {rows.loading ? (
          <Loading />
        ) : rows.error ? (
          <ErrorBox message={rows.error} />
        ) : list.length === 0 ? (
          <EmptyState title="لا يوجد أصحاب عربيات مطابقون." />
        ) : (
          <DataTable
            columns={[
              { key: "owner", header: "صاحب العربية", text: true, render: (row) => row.owner_name || "—" },
              { key: "phone", header: "الهاتف", text: true, render: (row) => row.owner_phone || "—" },
              { key: "country", header: "البلد", text: true, render: (row) => row.country_display || row.country || "—" },
              { key: "vehicles", header: "العربيات", numeric: true, render: (row) => row.vehicles_count ?? 0 },
              { key: "notes", header: "ملاحظات", text: true, render: (row) => row.notes || "—" },
              {
                key: "open",
                header: "",
                render: (row) => (
                  <Button variant="outline-secondary" size="sm" onClick={() => setSelected(row)}>
                    البطاقة
                  </Button>
                ),
              },
            ]}
            rows={list}
            rowKey={(row) => row.id}
            tableClassName="table--mobile-cards"
          />
        )}
      </Card>
      {selected && (
        <DetailsCard
          title={selected.owner_name || "صاحب عربية"}
          onClose={() => setSelected(null)}
          fields={[
            { label: "الهاتف", value: selected.owner_phone },
            { label: "البلد", value: selected.country_display || selected.country },
            { label: "عدد العربيات", value: selected.vehicles_count ?? 0 },
            { label: "ملاحظات", value: selected.notes },
            { label: "التأمين والمطالبات والعهد", value: "في رحلات ومطالبات صاحب العربية" },
          ]}
          links={[
            { to: "/reports/owner-profitability", label: "ربحية صاحب العربية" },
            { to: "/logistics/owners-aging", label: "أعمار أرصدة أصحاب العربيات" },
            { to: "/logistics/owners", label: "شاشة أصحاب العربيات" },
          ]}
        />
      )}
    </>
  );
}

export default function PartiesPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user) ?? 0;
  const { hasPerm } = usePermissions();
  const [search, setSearch] = useState("");
  const debounced = useDebouncedValue(search);

  const tabs: { key: PartyKey; label: string }[] = [];
  if (hasPerm("partners:view")) {
    tabs.push({ key: "client", label: "عملاء" }, { key: "supplier", label: "موردون" });
  }
  if (hasPerm("contracting:view")) tabs.push({ key: "subcontractor", label: "مقاولو باطن" });
  if (hasPerm("medical:view")) tabs.push({ key: "patient", label: "مرضى" });
  if (hasPerm("logistics:view")) tabs.push({ key: "owner", label: "أصحاب عربيات" });

  const linked = oneOfParam<PartyKey>("party", PARTY_KEYS, tabs[0]?.key ?? "client");
  const [tab, setTab] = useState<PartyKey>(linked);
  const active = tabs.some((entry) => entry.key === tab) ? tab : (tabs[0]?.key ?? "client");

  return (
    <div>
      <PageHeader
        title="الأطراف"
        subtitle="شاشة واحدة لكل الأطراف — الموديول هو اللي بيحدد اللي يظهر: العميل بحد الائتمان والمهلة، المورد بشروط التوريد، المقاول بالمحتجز والمستخلصات، المريض بملفه وتأمينه، وصاحب العربية بعربياته ومطالباته"
      />
      {tabs.length === 0 ? (
        <Card title="الأطراف">
          <EmptyState title="مالكش صلاحية عرض على أي نوع أطراف." />
        </Card>
      ) : (
        <>
          <div className="tabs" role="tablist" aria-label="أنواع الأطراف">
            {tabs.map((entry) => (
              <button
                key={entry.key}
                type="button"
                role="tab"
                aria-selected={active === entry.key}
                className={`tab${active === entry.key ? " active" : ""}`}
                onClick={() => setTab(entry.key)}
              >
                {entry.label}
              </button>
            ))}
          </div>
          <ListFilters search={search} onSearchChange={setSearch} searchPlaceholder="ابحث بالاسم أو الهاتف…" />
          <div data-party-type={active}>
            {active === "client" && <ClientTab companyId={companyId} search={debounced} />}
            {active === "supplier" && <SupplierTab companyId={companyId} search={debounced} />}
            {active === "subcontractor" && <SubcontractorTab companyId={companyId} search={debounced} />}
            {active === "patient" && <PatientTab companyId={companyId} search={debounced} />}
            {active === "owner" && <OwnerTab companyId={companyId} search={debounced} />}
          </div>
        </>
      )}
    </div>
  );
}
