import { useState, type FormEvent } from "react";
import { apiGet, apiPatch, apiPost, companyIdOf } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad } from "../../components/ui";
import { ListFilters } from "../../components/ListFilters";
import { Button } from "../../components/Button";
import { usePermissions } from "../../permissions";

type Row = Record<string, any>;

function Field({ label, value, onChange, required }: { label: string; value: string; onChange: (v: string) => void; required?: boolean }) {
  return <label>{label}<input required={required} value={value} onChange={(e) => onChange(e.target.value)} /></label>;
}

/**
 * شاشة أسماء البلاد — «إدراج البلد».
 *
 * البلد الواحد مرة واحدة: الخادم يطبّع الاسم (مسافات/همزات/تاء مربوطة/
 * تشكيل/حالة أحرف) ويرفض المكرر بـ400 ورسالة عربية، والشاشة تعرضها كما
 * هي بدل ما تخمّن بنفسها. القائمة دي هي مصدر «من/إلى» في كل شاشات النقل.
 */
export function CitiesPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("logistics:create");
  const canEdit = hasPerm("logistics:edit");
  const cities = useLoad<Row[]>(() => apiGet(`/logistics/cities/?company=${companyId ?? 0}`), [companyId]);
  const [name, setName] = useState("");
  const [editId, setEditId] = useState<number | null>(null);
  const [search, setSearch] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const reload = async () => cities.setData(await apiGet(`/logistics/cities/?company=${companyId ?? 0}`));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const payload = { name: name.trim() };
      if (editId === null) await apiPost("/logistics/cities/", payload);
      else await apiPatch(`/logistics/cities/${editId}/`, payload);
      setNotice(editId === null ? `تم إدراج «${payload.name}» في أسماء البلاد` : "تم حفظ التعديل");
      setName("");
      setEditId(null);
      await reload();
    } catch (err) {
      // الخادم يرد باسم الحقل («name: البلد … موجود بالفعل»)؛ الشاشة تعرض
      // نص الرسالة وحده بلا اسم الحقل.
      const raw = err instanceof Error ? err.message : "تعذّر الحفظ";
      setError(raw.replace(/^name:\s*/, ""));
    } finally {
      setBusy(false);
    }
  };

  const startEdit = (row: Row) => {
    setEditId(row.id);
    setName(row.name ?? "");
    setError(null);
    setNotice(null);
  };

  const shown = (cities.data ?? []).filter((row) => !search.trim() || String(row.name ?? "").includes(search.trim()));

  return (
    <div>
      <PageHeader
        title="أسماء البلاد"
        subtitle="قائمة بلاد الشركة: تُضاف مرة واحدة، ولا تُقبل مرتين بأي كتابة (مسافة زائدة، همزة، تاء مربوطة، تشكيل). وهي مصدر «من/إلى» في الشحنات وأسعار الخطوط."
      />
      <ErrorBox message={error} />
      {notice && <div className="success-box">{notice}</div>}
      <Card title={editId !== null ? "تعديل بلد" : "إدراج بلد"}>
        <form className="form-grid" onSubmit={(e) => void submit(e)}>
          <Field label="اسم البلد" required value={name} onChange={setName} />
          <Button plain type="submit" className="btn btn-primary" disabled={busy || (editId === null ? !canCreate : !canEdit)}>
            {busy ? "جارٍ الحفظ…" : editId !== null ? "حفظ التعديل" : "إدراج البلد"}
          </Button>
          {editId !== null && (
            <Button plain type="button" className="btn btn-outline-secondary" onClick={() => { setEditId(null); setName(""); }}>
              إلغاء التعديل
            </Button>
          )}
        </form>
      </Card>
      <Card title="البلاد المسجلة">
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث باسم البلد…"
          count={shown.length}
          onClear={() => setSearch("")}
        />
        {cities.loading ? (
          <Loading />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>اسم البلد</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((row) => (
                  <tr key={row.id}>
                    <td><strong>{row.name}</strong></td>
                    <td>
                      <StatusBadge tone={row.is_active === false ? "grey" : "green"}>
                        {row.is_active === false ? "موقوف" : "نشط"}
                      </StatusBadge>
                    </td>
                    <td>
                      {canEdit && (
                        <Button plain type="button" className="btn btn-sm btn-outline-primary" onClick={() => startEdit(row)}>
                          تعديل
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
                {shown.length === 0 && (
                  <tr>
                    <td colSpan={3} className="muted">
                      {search.trim() ? "لا يوجد بلد بهذا الاسم — أدرجه من النموذج فوق." : "لم يُدرج أي بلد بعد."}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
