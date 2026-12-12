import { Fragment, useMemo, useState, type FormEvent } from "react";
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

function asList<T>(data: T[] | { results?: T[] } | null): T[] {
  if (!data) return [];
  if (Array.isArray(data)) return data;
  return data.results ?? [];
}

export default function RolesPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const canCreate = hasPerm("permissions:create");
  const canDelete = hasPerm("permissions:delete");

  const [nameAr, setNameAr] = useState("");
  const [code, setCode] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [expanded, setExpanded] = useState<number | null>(null);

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
      <PageHeader title="الأدوار والصلاحيات" subtitle="أدوار الشركة المخصصة والصلاحيات الممنوحة لكل دور" />
      <ErrorBox message={formError} />

      {canCreate && (
        <Card title="إضافة دور">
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
              <button className="btn btn-primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ الدور"}
              </button>
            </div>
          </form>
          <ErrorBox message={formError} />
        </Card>
      )}

      <Card title="الأدوار">
        {roles.loading ? (
          <Loading />
        ) : roles.error ? (
          <ErrorBox message={roles.error} />
        ) : (roles.data ?? []).length === 0 ? (
          <p className="muted">لا توجد أدوار بعد.</p>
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
                  <Fragment key={r.id}>
                  <tr>
                    <td>{r.name_ar}</td>
                    <td dir="ltr">{r.code}</td>
                    <td>{r.is_default ? <span className="badge badge-core">افتراضي</span> : "مخصص"}</td>
                    <td>
                      {/* الصف يبقى بارتفاع طبيعي: أول ٣ صلاحيات وزر للباقي. */}
                      <span className="tag-list">
                        {(r.permissions ?? []).slice(0, 3).map((p) => (
                          <span key={p} className="tag" dir="ltr">
                            {p}
                          </span>
                        ))}
                        {(r.permissions ?? []).length > 3 && (
                          <button
                            type="button"
                            className="btn btn-sm btn-outline-secondary"
                            aria-expanded={expanded === r.id}
                            onClick={() => setExpanded(expanded === r.id ? null : r.id)}
                          >
                            {expanded === r.id ? "إخفاء" : `عرض (${(r.permissions ?? []).length})`}
                          </button>
                        )}
                      </span>
                    </td>
                    {canDelete && (
                      <td>
                        {!r.is_default && (
                          <button
                            className="btn btn-sm btn-outline-danger"
                            disabled={busyId === r.id}
                            onClick={() => void remove(r)}
                          >
                            حذف
                          </button>
                        )}
                      </td>
                    )}
                  </tr>
                  {expanded === r.id && (
                    <tr>
                      <td colSpan={canDelete ? 5 : 4}>
                        <div className="tag-list">
                          {(r.permissions ?? []).map((p) => (
                            <span key={p} className="tag" dir="ltr">
                              {p}
                            </span>
                          ))}
                        </div>
                      </td>
                    </tr>
                  )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
