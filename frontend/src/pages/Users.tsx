import { useMemo, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  companyIdOf,
  type Branch,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { DataTable, Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { Button } from "../components/Button";
import { FloatingMenu } from "../components/FloatingMenu";

function asList<T>(data: T[] | { results?: T[] } | null): T[] {
  if (!data) return [];
  if (Array.isArray(data)) return data;
  return data.results ?? [];
}

interface ManagedUser {
  id: number;
  username: string;
  first_name?: string;
  last_name?: string;
  email?: string;
  email_verified?: boolean;
  pending_email?: string;
  phone?: string;
  role?: string;
  assigned_roles?: { code: string; name_ar: string }[];
  company_name?: string;
  branch?: number | null;
  is_active?: boolean;
}

const ROLES: { code: string; label: string }[] = [
  { code: "admin", label: "مدير النظام" },
  { code: "accountant", label: "محاسب" },
  { code: "hr", label: "موارد بشرية" },
  { code: "sales", label: "مبيعات" },
  { code: "viewer", label: "مشاهدة فقط" },
];

const roleLabel = (code?: string) => ROLES.find((r) => r.code === code)?.label ?? code ?? "—";

/** اسم الدور المعروض: الأدوار المسندة فعلًا (UserRole)، وإلا الحقل القديم. */
const roleNames = (u: { role?: string; assigned_roles?: { code: string; name_ar: string }[] }) => {
  const names = (u.assigned_roles ?? []).map((r) => r.name_ar).filter(Boolean);
  return names.length > 0 ? names.join("، ") : roleLabel(u.role);
};

export default function UsersPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const canManage = hasPerm("core:manage");
  // إنشاء مستخدم بدور أو تغييره يحتاج permissions:manage (السيرفر يفرضه
  // أيضًا) — الشاشة لا ترسله ولا تعرض اختياره بدونه.
  const canAssignRole = hasPerm("permissions:manage");

  const [editing, setEditing] = useState<ManagedUser | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [tempPassword, setTempPassword] = useState("");
  const [q, setQ] = useState("");
  const [menuFor, setMenuFor] = useState<number | null>(null);
  // أزرار الإجراءات لكل صف — القائمة الطافية تُحسب من موضع زرها.
  const menuAnchors = useRef<Record<number, HTMLButtonElement | null>>({});
  const [resetFor, setResetFor] = useState<number | null>(null);

  // نموذج الإنشاء / التعديل.
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [role, setRole] = useState("viewer");
  const [branch, setBranch] = useState("");

  const users = useLoad<ManagedUser[]>(
    () => apiGet<ManagedUser[] | { results: ManagedUser[] }>(`/core/users/?company=${companyId}`).then(asList),
    [companyId],
  );
  const branches = useLoad<Branch[]>(
    () => apiGet<Branch[] | { results: Branch[] }>(`/core/branches/?company=${companyId}`).then(asList),
    [companyId],
  );

  // الأدوار القابلة للاختيار: الأدوار التي صلاحياتها ⊆ صلاحيات المستخدم
  // الحالي. إن تعذّر تحميلها (بلا permissions:view) تُعرض القائمة العامة
  // ويبقى السيرفر هو من يرفض ما يتجاوز الصلاحيات.
  interface RoleRow {
    code: string;
    name_ar: string;
    description?: string;
    permissions?: string[];
  }
  const roleList = useLoad<RoleRow[]>(
    () =>
      canAssignRole
        ? apiGet<RoleRow[] | { results: RoleRow[] }>(`/permissions/roles/?company=${companyId}`).then(asList)
        : Promise.resolve([]),
    [canAssignRole, companyId],
  );

  const roleOptions = useMemo(() => {
    const allowed = (roleList.data ?? [])
      .filter((r) => (r.permissions ?? []).every((code) => hasPerm(code)))
      .map((r) => ({ code: r.code, label: r.name_ar, description: r.description }));
    const base = allowed.length > 0 ? allowed : ROLES.map((r) => ({ ...r, description: undefined }));
    return base.some((r) => r.code === role)
      ? base
      : [{ code: role, label: roleLabel(role), description: undefined }, ...base];
  }, [roleList.data, hasPerm, role]);

  // وصف الدور المختار: القوالب الجاهزة بصلاحياتها — المالك يعرف من الشرح
  // ماذا يفعل الدور وما لا يمنحه قبل الإسناد.
  const roleHint = roleOptions.find((r) => r.code === role)?.description;

  const reload = async () => {
    const fresh = await apiGet<ManagedUser[] | { results: ManagedUser[] }>(
      `/core/users/?company=${companyId}`,
    ).then(asList);
    users.setData(fresh);
  };

  if (!canManage) {
    return (
      <div>
        <PageHeader title="المستخدمون" />
        <ErrorBox message="هذه الصفحة للإدارة فقط." />
      </div>
    );
  }
  if (users.loading || branches.loading) return <Loading label="جارٍ تحميل المستخدمين…" />;
  if (users.error)
    return (
      <div>
        <PageHeader title="المستخدمون" />
        <ErrorBox message={users.error} />
      </div>
    );

  const branchName = (id?: number | null) =>
    (branches.data ?? []).find((b) => b.id === id)?.name ?? "—";

  const startCreate = () => {
    setEditing(null);
    setUsername("");
    setPassword("");
    setFirstName("");
    setLastName("");
    setEmail("");
    setPhone("");
    setRole("viewer");
    setBranch("");
    setFormError(null);
    setNotice(null);
  };

  const startEdit = (u: ManagedUser) => {
    setEditing(u);
    setUsername(u.username);
    setPassword("");
    setFirstName(u.first_name ?? "");
    setLastName(u.last_name ?? "");
    setEmail(u.email ?? "");
    setPhone(u.phone ?? "");
    setRole(u.role ?? "viewer");
    setBranch(u.branch ? String(u.branch) : "");
    setFormError(null);
    setNotice(null);
  };

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    setNotice(null);
    if (!username.trim()) {
      setFormError("اسم المستخدم مطلوب.");
      return;
    }
    if (!editing && password.length < 6) {
      setFormError("كلمة المرور 6 أحرف فأكثر.");
      return;
    }
    setSaving(true);
    try {
      const body: Record<string, unknown> = {
        username: username.trim(),
        first_name: firstName.trim(),
        last_name: lastName.trim(),
        email: email.trim(),
        phone: phone.trim(),
        branch: branch ? Number(branch) : null,
      };
      // الدور لا يُرسل إلا لحامل permissions:manage؛ إرساله لغيره يرفض
      // الطلب كله على السيرفر، وإغفاله يبقي الدور كما هو.
      if (canAssignRole) body.role = role;
      if (editing) {
        await apiPatch(`/core/users/${editing.id}/`, body);
        setNotice(`تم حفظ المستخدم ${username.trim()}.`);
      } else {
        body.password = password;
        // الخادم يغلق الاعتماد الذاتي تلقائيًا عند أول مستخدم ثانٍ، ويقول ذلك
        // في الرد: التنبيه للمدير ضروري لأن سياسة الشركة تغيّرت بلا طلب منه.
        const created = await apiPost<{ notice_ar?: string }>(`/core/users/`, body);
        setNotice(
          created?.notice_ar
            ? `تم إنشاء المستخدم ${username.trim()}. ${created.notice_ar}`
            : `تم إنشاء المستخدم ${username.trim()}.`,
        );
      }
      await reload();
      startCreate();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر الحفظ.");
    } finally {
      setSaving(false);
    }
  };

  const toggleActive = async (u: ManagedUser) => {
    const nextActive = !u.is_active;
    if (
      !window.confirm(
        nextActive
          ? `تفعيل المستخدم ${u.username}؟ سيستطيع الدخول مرة أخرى بصلاحياته الحالية.`
          : `إيقاف المستخدم ${u.username}؟ سيُقطع دخوله فورًا ولا يستطيع العمل حتى يُعاد تفعيله.`,
      )
    )
      return;
    setBusyId(u.id);
    try {
      await apiPatch(`/core/users/${u.id}/`, { is_active: !u.is_active });
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر التغيير.");
    } finally {
      setBusyId(null);
    }
  };

  const onResetPassword = async (u: ManagedUser) => {
    if (tempPassword.length < 6) {
      setFormError("كلمة المرور المؤقتة 6 أحرف فأكثر.");
      return;
    }
    if (
      !window.confirm(
        `تعيين كلمة مرور مؤقتة للمستخدم ${u.username}؟ ستصبح كلمة مروره الحالية غير صالحة، ويجب إبلاغه بها خارج النظام.`,
      )
    )
      return;
    setBusyId(u.id);
    try {
      await apiPost(`/core/users/${u.id}/reset-password/`, { password: tempPassword });
      setNotice(`تم تعيين كلمة مرور مؤقتة للمستخدم ${u.username} — أبلغه بها خارج النظام.`);
      setTempPassword("");
      setResetFor(null);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر إعادة التعيين.");
    } finally {
      setBusyId(null);
    }
  };

  const onCancelEmailChange = async (u: ManagedUser) => {
    setBusyId(u.id);
    setFormError(null);
    try {
      const res = await apiPost<{ detail: string }>(
        `/core/users/${u.id}/cancel-email-change/`,
        {},
      );
      setNotice(res.detail);
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر إلغاء تغيير البريد.");
    } finally {
      setBusyId(null);
    }
  };

  const onDelete = async (u: ManagedUser) => {
    if (u.id === user?.id) return;
    if (!window.confirm(`حذف المستخدم ${u.username} نهائيًا؟`)) return;
    setBusyId(u.id);
    try {
      await apiDelete(`/core/users/${u.id}/`);
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر الحذف.");
    } finally {
      setBusyId(null);
    }
  };

  const list = users.data ?? [];
  const term = q.trim().toLowerCase();
  const shown = term
    ? list.filter((u) =>
        [u.username, u.first_name, u.last_name, u.email]
          .filter(Boolean)
          .some((v) => String(v).toLowerCase().includes(term)),
      )
    : list;

  return (
    <div>
      <PageHeader
        title="المستخدمون والصلاحيات"
        subtitle="إنشاء المستخدمين وتعديل أدوارهم وفروعهم وإيقافهم."
      />
      {formError && <ErrorBox message={formError} />}
      {notice && <div className="alert alert-success">{notice}</div>}

      <div className="tabs">
        <Button plain type="button">
          المستخدمون <span className="tab-count">{list.length}</span>
        </Button>
        <Link className="tab" to="/permissions/roles">
          الأدوار
        </Link>
        <Link className="tab" to="/core/companies">
          إعدادات الشركة
        </Link>
      </div>

      <div className="split-layout">
        <Card title={`المستخدمون (${shown.length})`}>
          <div className="users-search">
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="ابحث بالاسم أو اسم الدخول أو البريد…"
            />
          </div>
          <DataTable
            tableClassName="users-table"
            searchable={false}
            emptyMessage={
              list.length === 0 ? "لا يوجد مستخدمون بعد." : "لا نتائج مطابقة للبحث."
            }
            columns={[
              {
                key: "user",
                header: "المستخدم",
                text: true,
                render: (u) => (
                  <div className="user-cell">
                    <span className="user-avatar">{(u.first_name || u.username).slice(0, 1)}</span>
                    <span className="user-id">
                      <strong>{[u.first_name, u.last_name].filter(Boolean).join(" ") || u.username}</strong>
                      <small dir="ltr">{u.email || u.username}</small>
                      {u.pending_email && (
                        <small className="muted" dir="ltr">
                          بانتظار التأكيد: {u.pending_email}
                        </small>
                      )}
                    </span>
                  </div>
                ),
              },
              {
                key: "roles",
                header: "الدور",
                width: "9rem",
                render: (u) => <span className="chip-soft">{roleNames(u)}</span>,
              },
              {
                key: "branch",
                header: "الفرع",
                width: "9rem",
                render: (u) => branchName(u.branch),
              },
              {
                key: "status",
                header: "الحالة",
                width: "6.5rem",
                render: (u) => (
                  <span className={u.is_active === false ? "status-dot is-off" : "status-dot"}>
                    {u.is_active === false ? "موقوف" : "نشط"}
                  </span>
                ),
              },
              {
                key: "actions",
                header: "إجراءات",
                className: "actions-cell",
                render: (u) => (
                  <div className="row-menu-wrap">
                    <Button
                      plain
                      type="button"
                      aria-label="إجراءات"
                      aria-haspopup="menu"
                      aria-expanded={menuFor === u.id}
                      ref={(element: HTMLButtonElement | null) => {
                        menuAnchors.current[u.id] = element;
                      }}
                      onClick={() => setMenuFor(menuFor === u.id ? null : u.id)}
                    >
                      ⋯
                    </Button>
                    {menuFor === u.id && (
                      <FloatingMenu anchor={menuAnchors.current[u.id]} onClose={() => setMenuFor(null)}>
                        <Button
                          plain
                          type="button"
                          onClick={() => {
                            startEdit(u);
                            setMenuFor(null);
                          }}
                        >
                          تعديل
                        </Button>
                        <Button
                          plain
                          type="button"
                          disabled={busyId === u.id}
                          onClick={() => {
                            void toggleActive(u);
                            setMenuFor(null);
                          }}
                        >
                          {u.is_active === false ? "تفعيل" : "إيقاف"}
                        </Button>
                        {u.pending_email && (
                          <Button
                            plain
                            type="button"
                            disabled={busyId === u.id}
                            onClick={() => {
                              setMenuFor(null);
                              void onCancelEmailChange(u);
                            }}
                          >
                            إلغاء البريد المعلّق
                          </Button>
                        )}
                        <Button
                          plain
                          type="button"
                          onClick={() => {
                            setResetFor(u.id);
                            setTempPassword("");
                            setFormError(null);
                          }}
                        >
                          كلمة مرور
                        </Button>
                        {resetFor === u.id && (
                          <div className="menu-reset">
                            <input
                              type="password"
                              placeholder="كلمة مؤقتة"
                              value={tempPassword}
                              onChange={(e) => setTempPassword(e.target.value)}
                              autoComplete="new-password"
                            />
                            <div className="menu-reset-actions">
                              <Button
                                variant="primary"
                                size="sm"
                                type="button"
                                disabled={busyId === u.id}
                                onClick={() => void onResetPassword(u)}
                              >
                                تأكيد
                              </Button>
                              <Button
                                variant="primary"
                                size="sm"
                                type="button"
                                onClick={() => setResetFor(null)}
                              >
                                إلغاء
                              </Button>
                            </div>
                          </div>
                        )}
                        {u.id !== user?.id && (
                          <Button
                            plain
                            type="button"
                            disabled={busyId === u.id}
                            onClick={() => {
                              setMenuFor(null);
                              void onDelete(u);
                            }}
                          >
                            حذف
                          </Button>
                        )}
                      </FloatingMenu>
                    )}
                  </div>
                ),
              },
            ]}
            rows={shown}
            rowKey={(u) => u.id}
          />
        </Card>

        <aside className="side-panel">
          <div className="side-panel-head">
            <h3>{editing ? `تعديل: ${editing.username}` : "مستخدم جديد"}</h3>
            {editing ? (
              <Button variant="primary" size="sm" type="button" onClick={startCreate}>
                جديد
              </Button>
            ) : (
              <span className="chip-soft">مسودة</span>
            )}
          </div>
          <form onSubmit={onSubmit} className="form-grid">
            <label className="field">
              <span>اسم الدخول *</span>
              <input value={username} onChange={(e) => setUsername(e.target.value)} disabled={!!editing} />
            </label>
            {!editing && (
              <label className="field">
                <span>كلمة المرور *</span>
                <input
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  autoComplete="new-password"
                />
              </label>
            )}
            <label className="field">
              <span>الاسم الأول</span>
              <input value={firstName} onChange={(e) => setFirstName(e.target.value)} />
            </label>
            <label className="field">
              <span>اسم العائلة</span>
              <input value={lastName} onChange={(e) => setLastName(e.target.value)} />
            </label>
            <label className="field field-wide">
              <span>البريد الإلكتروني</span>
              <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} dir="ltr" />
            </label>
            <label className="field">
              <span>الهاتف</span>
              <input value={phone} onChange={(e) => setPhone(e.target.value)} dir="ltr" />
            </label>
            {canAssignRole ? (
              <label className="field">
                <span>الدور</span>
                <select value={role} onChange={(e) => setRole(e.target.value)}>
                  {roleOptions.map((r) => (
                    <option key={r.code} value={r.code}>
                      {r.label}
                    </option>
                  ))}
                </select>
                {roleHint ? <small className="muted">{roleHint}</small> : null}
              </label>
            ) : (
              <label className="field">
                <span>الدور</span>
                <input value={editing ? roleNames(editing) : "بلا دور"} disabled readOnly />
                <small>
                  {editing
                    ? "تغيير الدور يحتاج صلاحية إدارة الصلاحيات — يُسند من شاشة الصلاحيات."
                    : "سيُنشأ بلا دور — أسند الدور من شاشة الصلاحيات."}
                </small>
              </label>
            )}
            <label className="field field-wide">
              <span>الفرع</span>
              <select value={branch} onChange={(e) => setBranch(e.target.value)}>
                <option value="">— بلا فرع —</option>
                {(branches.data ?? []).map((b) => (
                  <option key={b.id} value={String(b.id)}>
                    {b.name}
                  </option>
                ))}
              </select>
            </label>
            <div className="form-actions field-wide">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "إنشاء المستخدم"}
              </Button>
              {editing && (
                <Button variant="primary" type="button" onClick={startCreate}>
                  إلغاء التعديل
                </Button>
              )}
            </div>
          </form>
        </aside>
      </div>
    </div>
  );
}
