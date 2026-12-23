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
  // بحث داخل قائمة الصلاحيات: كانت قائمة واحدة عملاقة بأكواد إنجليزية خام.
  const [permSearch, setPermSearch] = useState("");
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

  // خريطة الكود → الصلاحية (الاسم العربي والموديول) لعرض مفهوم بدل الكود.
  const permByCode = useMemo(() => {
    const map = new Map<string, PermissionItem>();
    for (const p of allPerms.data ?? []) map.set(p.code, p);
    return map;
  }, [allPerms.data]);
  const moduleOfPerm = (permCode: string) =>
    permByCode.get(permCode)?.module_name || permByCode.get(permCode)?.module_code || "أخرى";
  const nameOfPerm = (permCode: string) => permByCode.get(permCode)?.name_ar || permCode;

  // المجموعات بعد البحث (بالاسم العربي أو الكود).
  const filteredGroups = useMemo(() => {
    const q = permSearch.trim().toLowerCase();
    if (!q) return grouped;
    return grouped
      .map((g) => ({
        ...g,
        items: g.items.filter(
          (p) =>
            p.name_ar.toLowerCase().includes(q) || p.code.toLowerCase().includes(q),
        ),
      }))
      .filter((g) => g.items.length > 0);
  }, [grouped, permSearch]);

  const togglePerm = (permCode: string, on: boolean) =>
    setSelected((prev) =>
      on ? [...new Set([...prev, permCode])] : prev.filter((c) => c !== permCode),
    );

  const setModulePerms = (items: PermissionItem[], on: boolean) => {
    const codes = items.map((i) => i.code);
    setSelected((prev) =>
      on
        ? [...new Set([...prev, ...codes])]
        : prev.filter((c) => !codes.includes(c)),
    );
  };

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
              : "أدوار جاهزة بصلاحياتها — أسند الدور للموظف فيشتغل على طول، وعدّل صلاحياته من هنا"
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
            <div className="field perm-picker">
              <span>الصلاحيات — {selected.length} مختارة</span>
              {allPerms.loading ? (
                <Loading />
              ) : (
                <>
                  <input
                    type="search"
                    value={permSearch}
                    onChange={(e) => setPermSearch(e.target.value)}
                    placeholder="ابحث بالاسم العربي أو الكود…"
                    aria-label="بحث في الصلاحيات"
                  />
                  <div className="perm-groups">
                    {filteredGroups.length === 0 && (
                      <p className="muted small">لا صلاحية تطابق «{permSearch}».</p>
                    )}
                    {filteredGroups.map((g) => {
                      const onCount = g.items.filter((p) =>
                        selected.includes(p.code),
                      ).length;
                      const allOn = onCount === g.items.length;
                      return (
                        <div className="perm-group" key={g.module}>
                          <div className="perm-group-head">
                            <strong>{g.module}</strong>
                            <span className="muted small">
                              {onCount}/{g.items.length}
                            </span>
                            <button
                              type="button"
                              className="btn btn-sm btn-outline-secondary"
                              onClick={() => setModulePerms(g.items, !allOn)}
                            >
                              {allOn ? "إلغاء الكل" : "تحديد الكل"}
                            </button>
                          </div>
                          <div className="perm-items">
                            {g.items.map((p) => (
                              <label key={p.id} className="perm-item">
                                <input
                                  type="checkbox"
                                  checked={selected.includes(p.code)}
                                  onChange={(e) => togglePerm(p.code, e.target.checked)}
                                />
                                <span>{p.name_ar}</span>
                                <code dir="ltr">{p.code}</code>
                              </label>
                            ))}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </>
              )}
            </div>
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
                    <td>
                      <div>{r.name_ar}</div>
                      {/* الوصف يشرح لماذا هذا القالب موجود وما لا يمنحه — كان
                          مخزَّنًا في الخادم ولا يظهر في القائمة. */}
                      {r.description ? <small className="muted">{r.description}</small> : null}
                    </td>
                    <td dir="ltr">{r.code}</td>
                    <td>{r.is_default ? <span className="badge badge-core">قالب جاهز</span> : "مخصص"}</td>
                    <td>
                      {/* كانت أكوادًا إنجليزية خام في خلية واحدة عملاقة.
                          الآن: ملخص بالموديول، وبفتحه تظهر الأسماء العربية. */}
                      {(r.permissions ?? []).length === 0 ? (
                        <span className="muted">—</span>
                      ) : (
                        <details className="perm-summary">
                          <summary>
                            {(r.permissions ?? []).length} صلاحية في{" "}
                            {
                              new Set((r.permissions ?? []).map((p) => moduleOfPerm(p)))
                                .size
                            }{" "}
                            موديول
                          </summary>
                          <div className="perm-summary-body">
                            {Array.from(
                              (r.permissions ?? []).reduce((acc, p) => {
                                const mod = moduleOfPerm(p);
                                const list = acc.get(mod) ?? [];
                                list.push(p);
                                acc.set(mod, list);
                                return acc;
                              }, new Map<string, string[]>()),
                            ).map(([mod, codes]) => (
                              <div key={mod} className="perm-summary-row">
                                <strong>{mod}:</strong>{" "}
                                <span>
                                  {codes.map((c) => nameOfPerm(c)).join("، ")}
                                </span>
                              </div>
                            ))}
                          </div>
                        </details>
                      )}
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
