import { useMemo, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPost,
  companyIdOf,
  type PermissionItem,
  type Role,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { EmptyState } from "../components/EmptyState";
import { Button } from "../components/Button";

function asList<T>(data: T[] | { results?: T[] } | null): T[] {
  if (!data) return [];
  if (Array.isArray(data)) return data;
  return data.results ?? [];
}

/** خلية الصلاحيات: عدد + زر فتح/غلق.
 *  الدور الافتراضي عنده 170+ صلاحية، وعرضها كلها شرائح كان بيمد صف الجدول
 *  لآلاف البكسلات ويحوّل الشاشة لعمود شرائح واحد بلا فايدة. */
function PermissionCell({ codes }: { codes: string[] }) {
  const [open, setOpen] = useState(false);
  if (codes.length === 0) return <span className="muted">—</span>;
  return (
    <>
      <Button variant="outline-secondary" size="sm" type="button" aria-expanded={open} onClick={() => setOpen((v) => !v)}
      >
        {codes.length} صلاحية {open ? "▲" : "▼"}
      </Button>
      {open && (
        <span className="tag-list" style={{ display: "flex", flexWrap: "wrap", gap: 4, marginTop: 6 }}>
          {codes.map((p) => (
            <span key={p} className="tag" dir="ltr">
              {p}
            </span>
          ))}
        </span>
      )}
    </>
  );
}

export default function RolesPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const canCreate = hasPerm("permissions:create");
  // شاشتان: قائمة الأدوار ومسار إضافة دور.
  const isNew = Boolean(useMatch("/permissions/roles/new"));
  const navigate = useNavigate();
  const canDelete = hasPerm("permissions:delete");

  const [nameAr, setNameAr] = useState("");
  const [code, setCode] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);

  const roles = useLoad<Role[]>(
    () => apiGet<Role[] | { results: Role[] }>(`/permissions/roles/?company=${companyId}`).then(asList),
    [companyId],
  );
  const allPerms = useLoad<PermissionItem[]>(
    () =>
      apiGet<PermissionItem[] | { results: PermissionItem[] }>("/permissions/permissions/").then(
        asList,
      ),
    [],
  );

  // Permissions grouped by module, in first-seen order, for the multi-select.
  const grouped = useMemo(() => {
    const groups: { module: string; items: PermissionItem[] }[] = [];
    for (const p of allPerms.data ?? []) {
      const label = p.module_name || p.module_code;
      const hit = groups.find((g) => g.module === label);
      if (hit) hit.items.push(p);
      else groups.push({ module: label, items: [p] });
    }
    return groups;
  }, [allPerms.data]);

  const reload = async () => {
    const fresh = await apiGet<Role[] | { results: Role[] }>(
      `/permissions/roles/?company=${companyId}`,
    );
    roles.setData(asList(fresh));
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<Role>("/permissions/roles/", {
        company: companyId,
        name_ar: nameAr,
        code: code.trim(),
        permission_codes: selected,
      });
      setNameAr("");
      setCode("");
      setSelected([]);
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/permissions/roles");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الدور");
    } finally {
      setSaving(false);
    }
  };

  const remove = async (role: Role) => {
    if (!window.confirm(`حذف الدور «${role.name_ar}»؟`)) return;
    setBusyId(role.id);
    try {
      await apiDelete(`/permissions/roles/${role.id}/`);
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف الدور");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "إضافة دور" : "الأدوار والصلاحيات"}
        subtitle={isNew ? "اسم الدور وصلاحياته — الحفظ يرجع للقائمة" : "أدوار الشركة المخصصة والصلاحيات الممنوحة لكل دور"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/permissions/roles">← رجوع للقائمة</Link>
        </div>
      )}
      <ErrorBox message={formError} />

      {isNew && canCreate && (
        <Card title="بيانات الدور">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>اسم الدور *</span>
              <input value={nameAr} onChange={(e) => setNameAr(e.target.value)} required />
            </label>
            <label className="field">
              <span>الكود *</span>
              <input
                value={code}
                onChange={(e) => setCode(e.target.value)}
                required
                placeholder="مثال: storekeeper"
                dir="ltr"
              />
            </label>
            <label className="field">
              <span>الصلاحيات (اختر أكثر من واحدة)</span>
              {allPerms.loading ? (
                <Loading />
              ) : (
                <select
                  multiple
                  size={8}
                  value={selected}
                  onChange={(e) =>
                    setSelected(Array.from(e.target.selectedOptions).map((o) => o.value))
                  }
                >
                  {grouped.map((g) => (
                    <optgroup key={g.module} label={g.module}>
                      {g.items.map((p) => (
                        <option key={p.id} value={p.code}>
                          {p.name_ar} ({p.code})
                        </option>
                      ))}
                    </optgroup>
                  ))}
                </select>
              )}
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ الدور"}
              </Button>
            </div>
          </form>
          <ErrorBox message={formError} />
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="الأدوار">
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-primary" to="/permissions/roles/new">+ دور جديد</Link>
        </div>
        {roles.loading ? (
          <Loading />
        ) : roles.error ? (
          <ErrorBox message={roles.error} />
        ) : (roles.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد أدوار بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الاسم</th>
                  <th>الكود</th>
                  <th>النوع</th>
                  <th>الصلاحيات</th>
                  {canDelete && <th>إجراءات</th>}
                </tr>
              </thead>
              <tbody>
                {(roles.data ?? []).map((r) => (
                  <tr key={r.id}>
                    <td>{r.name_ar}</td>
                    <td dir="ltr">{r.code}</td>
                    <td>{r.is_default ? <span className="badge badge-core">افتراضي</span> : "مخصص"}</td>
                    <td>
                      <PermissionCell codes={r.permissions ?? []} />
                    </td>
                    {canDelete && (
                      <td>
                        {!r.is_default && (
                          <Button variant="outline-danger" size="sm" type="button" disabled={busyId === r.id} onClick={() => void remove(r)}
                          >
                            حذف
                          </Button>
                        )}
                      </td>
                    )}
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
