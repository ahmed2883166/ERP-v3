import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  companyIdOf,
  type PermissionItem,
  type Role,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../components/ui";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";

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
  // ثلاث شاشات: القائمة، إضافة دور، وتعديل دور قائم.
  const isNew = Boolean(useMatch("/permissions/roles/new"));
  const editMatch = useMatch("/permissions/roles/:id/edit");
  const editingId = editMatch ? Number(editMatch.params.id) : null;
  const showForm = isNew || editingId !== null;
  const navigate = useNavigate();
  const canDelete = hasPerm("permissions:delete");
  const canEdit = hasPerm("permissions:edit");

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

  // تعبئة النموذج مرة واحدة عند فتح شاشة التعديل: التحديث التالي للقائمة
  // (بعد الحفظ أو إعادة التحميل) لا يمسح ما كتبه المستخدم.
  const prefilledFor = useRef<number | null>(null);
  const editingRole = (roles.data ?? []).find((r) => r.id === editingId) ?? null;
  useEffect(() => {
    if (editingId === null || !editingRole || prefilledFor.current === editingId) return;
    prefilledFor.current = editingId;
    setNameAr(editingRole.name_ar);
    setCode(editingRole.code);
    setSelected(editingRole.permissions ?? []);
  }, [editingId, editingRole]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    setFormError(null);
    setSaving(true);
    try {
      if (editingId !== null) {
        // الدور الافتراضي: الكود معرّف نظامي لا يُرسل أصلًا (الخادم يرفض تغييره).
        const body: Record<string, unknown> = {
          name_ar: nameAr,
          permission_codes: selected,
        };
        if (!editingRole?.is_default) body.code = code.trim();
        await apiPatch<Role>(`/permissions/roles/${editingId}/`, body);
        await reload();
        navigate("/permissions/roles");
        return;
      }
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
        title={editingId !== null ? "تعديل دور" : isNew ? "إضافة دور" : "الأدوار والصلاحيات"}
        subtitle={
          editingId !== null
            ? "عدّل الاسم أو الصلاحيات — الحفظ يرجع للقائمة"
            : isNew
              ? "اسم الدور وصلاحياته — الحفظ يرجع للقائمة"
              : "أدوار الشركة المخصصة والصلاحيات الممنوحة لكل دور"
        }
      />
      {showForm && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/permissions/roles">← رجوع للقائمة</Link>
        </div>
      )}
      <ErrorBox message={formError} />

      {showForm && (editingId !== null ? canEdit : canCreate) && (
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
                disabled={Boolean(editingRole?.is_default)}
              />
              {editingRole?.is_default && (
                <small className="muted">كود الدور الافتراضي معرّف نظامي لا يُعدَّل — عدّل الاسم أو الصلاحيات.</small>
              )}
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
                {saving ? "جارٍ الحفظ…" : editingId !== null ? "حفظ التعديل" : "حفظ الدور"}
              </Button>
            </div>
          </form>
          <ErrorBox message={formError} />
        </Card>
      )}

      {!showForm && (
        <>
      <Card title="الأدوار">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/permissions/roles/new">+ دور جديد</CreateLink>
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
                  {(canEdit || canDelete) && <th>إجراءات</th>}
                </tr>
              </thead>
              <tbody>
                {(roles.data ?? []).map((r) => (
                  <tr key={r.id}>
                    <td>{r.name_ar}</td>
                    <td dir="ltr">{r.code}</td>
                    <td>{r.is_default ? <span className="badge badge-core">افتراضي</span> : "مخصص"}</td>
                    <td>
                      <span className="tag-list">
                        {(r.permissions ?? []).map((p) => (
                          <span key={p} className="tag" dir="ltr">
                            {p}
                          </span>
                        ))}
                      </span>
                    </td>
                    {(canEdit || canDelete) && (
                      <td className="row-actions">
                        {canEdit && (
                          <Link className="btn btn-sm btn-outline-primary" to={`/permissions/roles/${r.id}/edit`}>
                            تعديل
                          </Link>
                        )}{" "}
                        {canDelete && !r.is_default && (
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
