// شاشة «أصحاب العربيات»: صاحب العربية وبلده، وعربياته تحته.
//
// البلد يُقرأ من مصدر البلاد في الخادم (/logistics/owner-profiles/countries/)
// لا من قائمة مكرّرة في الواجهة؛ والعربيات تُقرأ من المركبات المسجَّلة بمالكها
// (/logistics/vehicles/?owner=) فلا قائمة ثانية تُخزَّن أو تتعارض.
import { useState } from "react";
import { apiGet, apiPatch, apiPost, companyIdOf, fmtMoney, type Partner } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { DateInput } from "../../components/DateInput";
import { SearchSelect } from "../../components/SearchSelect";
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

const MEMBERSHIP_LABELS: Record<string, string> = {
  MEMBER: "عضو",
  NON_MEMBER: "غير عضو",
};

// كل حقول ملف صاحب العربية في مكان واحد؛ النسبة الافتراضية تُقرأ من هنا وقت
// حفظ البوليصة، فالشاشة لا تعيد كتابتها في كل بوليصة.
const EMPTY_FORM = {
  owner: "",
  country: "",
  notes: "",
  membership_type: "NON_MEMBER",
  membership_number: "",
  membership_date: "",
  freeze_date: "",
  member_commission_rate: "",
  non_member_commission_rate: "",
};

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
  const [form, setForm] = useState(EMPTY_FORM);
  const [edit, setEdit] = useState<Row | null>(null);
  // بحث واحد يجيب الصاحب من أي معلومة يعرفها المستخدم: الاسم، رقم العضوية،
  // التليفون، رقم اللوحة، أو البلد/المحافظة — بلا تنقّل بين شاشات.
  const [q, setQ] = useState("");

  const suppliers = useLoad<Partner[]>(() => apiGet(`/partners/suppliers/?company=${companyId ?? 0}`), [companyId]);
  const countries = useLoad<CountryOption[]>(() => apiGet("/logistics/owner-profiles/countries/"), []);
  const profiles = useLoad<Row[]>(() => apiGet(`/logistics/owner-profiles/?company=${companyId ?? 0}`), [companyId]);

  const rows = profiles.data ?? [];
  const needle = q.trim().toLocaleLowerCase("ar");
  const shown = needle
    ? rows.filter((r) => {
        const hay = [
          r.owner_name,
          r.owner_phone,
          r.membership_number,
          MEMBERSHIP_LABELS[String(r.membership_type)],
          r.country_display,
          ...(r.vehicles ?? []).flatMap((v: Row) => [v.plate_number, v.vehicle_type, v.model]),
        ];
        return hay.some((part) => String(part ?? "").toLocaleLowerCase("ar").includes(needle));
      })
    : rows;
  const current = shown.find((r) => r.id === selected) ?? shown[0] ?? null;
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
        membership_type: form.membership_type,
        membership_number: form.membership_number,
        membership_date: form.membership_date || null,
        freeze_date: form.freeze_date || null,
        member_commission_rate: form.member_commission_rate || "0",
        non_member_commission_rate: form.non_member_commission_rate || "0",
      });
      setSelected(created.id);
      setForm(EMPTY_FORM);
    }, "تم حفظ صاحب العربية");

  const saveEdit = () =>
    run(
      () =>
        apiPatch(`/logistics/owner-profiles/${edit?.id}/`, {
          country: edit?.country ?? "",
          notes: edit?.notes ?? "",
          membership_type: edit?.membership_type ?? "NON_MEMBER",
          membership_number: edit?.membership_number ?? "",
          membership_date: edit?.membership_date || null,
          freeze_date: edit?.freeze_date || null,
          member_commission_rate: String(edit?.member_commission_rate ?? "0"),
          non_member_commission_rate: String(edit?.non_member_commission_rate ?? "0"),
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
            <SearchSelect
              label="صاحب العربية"
              required
              value={form.owner}
              onChange={(v) => setForm({ ...form, owner: v })}
              options={ownersWithoutProfile.map((s) => ({
                value: String(s.id),
                label: s.name,
                extra: String(s.phone ?? ""),
              }))}
              emptyLabel={null}
              placeholder="اكتب اسم المورّد أو تليفونه"
            />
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
            <label>
              نوع العضوية
              <select
                value={form.membership_type}
                onChange={(e) => setForm({ ...form, membership_type: e.target.value })}
              >
                <option value="NON_MEMBER">غير عضو</option>
                <option value="MEMBER">عضو</option>
              </select>
            </label>
            <Field
              label="رقم العضوية"
              value={form.membership_number}
              onChange={(v) => setForm({ ...form, membership_number: v })}
            />
            <label>
              تاريخ العضوية
              <DateInput value={form.membership_date} onChange={(v) => setForm({ ...form, membership_date: v })} />
            </label>
            <label>
              تاريخ التجميد
              <DateInput value={form.freeze_date} onChange={(v) => setForm({ ...form, freeze_date: v })} />
            </label>
            <Field
              label="نسبة عمولة العضو %"
              value={form.member_commission_rate}
              onChange={(v) => setForm({ ...form, member_commission_rate: v })}
            />
            <Field
              label="نسبة عمولة غير العضو %"
              value={form.non_member_commission_rate}
              onChange={(v) => setForm({ ...form, non_member_commission_rate: v })}
            />
            <Field label="ملاحظات" value={form.notes} onChange={(v) => setForm({ ...form, notes: v })} />
            <Button plain type="submit" className="btn btn-primary" disabled={!form.owner || busy}>
              {busy ? "جارٍ الحفظ…" : "حفظ صاحب العربية"}
            </Button>
          </form>
        )}
      </Card>

      <Card title="أصحاب العربيات المسجَّلون">
        <div className="form-grid">
          <label>
            بحث
            <input
              type="search"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="الاسم، رقم العضوية، التليفون، رقم اللوحة، المحافظة"
            />
          </label>
        </div>
        {needle && (
          <p className="muted small">
            {shown.length === 0 ? "مفيش صاحب عربية مطابق للبحث." : `${shown.length} نتيجة من ${rows.length}.`}
          </p>
        )}
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>صاحب العربية</th>
                <th>الهاتف</th>
                <th>البلد</th>
                <th>العضوية</th>
                <th>نسبة العمولة</th>
                <th>تاريخ التجميد</th>
                <th>عدد العربيات</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 && <TableEmpty colSpan={8} text="لا يوجد أصحاب عربيات مسجَّلون بعد." />}
              {rows.length > 0 && shown.length === 0 && (
                <TableEmpty colSpan={8} text="مفيش صاحب عربية مطابق للبحث." />
              )}
              {shown.map((r) => (
                <tr key={r.id} className={current?.id === r.id ? "table-active" : undefined}>
                  <td>{r.owner_name}</td>
                  <td>{r.owner_phone || "—"}</td>
                  <td>{r.country_display || "—"}</td>
                  <td>
                    {MEMBERSHIP_LABELS[String(r.membership_type)] ?? "غير عضو"}
                    {r.membership_number ? ` · ${r.membership_number}` : ""}
                  </td>
                  <td className="num">{Number(r.effective_commission_rate ?? 0) > 0 ? `${r.effective_commission_rate}%` : "—"}</td>
                  <td className="nowrap">{r.freeze_date || "—"}</td>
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
            <label>
              نوع العضوية
              <select
                value={edit.membership_type ?? "NON_MEMBER"}
                onChange={(e) => setEdit({ ...edit, membership_type: e.target.value })}
              >
                <option value="NON_MEMBER">غير عضو</option>
                <option value="MEMBER">عضو</option>
              </select>
            </label>
            <Field
              label="رقم العضوية"
              value={edit.membership_number ?? ""}
              onChange={(v) => setEdit({ ...edit, membership_number: v })}
            />
            <label>
              تاريخ العضوية
              <DateInput
                value={edit.membership_date ?? ""}
                onChange={(v) => setEdit({ ...edit, membership_date: v })}
              />
            </label>
            <label>
              تاريخ التجميد
              <DateInput value={edit.freeze_date ?? ""} onChange={(v) => setEdit({ ...edit, freeze_date: v })} />
            </label>
            <Field
              label="نسبة عمولة العضو %"
              value={String(edit.member_commission_rate ?? "")}
              onChange={(v) => setEdit({ ...edit, member_commission_rate: v })}
            />
            <Field
              label="نسبة عمولة غير العضو %"
              value={String(edit.non_member_commission_rate ?? "")}
              onChange={(v) => setEdit({ ...edit, non_member_commission_rate: v })}
            />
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
