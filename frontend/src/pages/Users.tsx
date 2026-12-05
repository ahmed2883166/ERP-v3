import { useState, type FormEvent } from "react";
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
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";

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
  phone?: string;
  role?: string;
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

export default function UsersPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const canManage = hasPerm("core:manage");

  const [editing, setEditing] = useState<ManagedUser | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [tempPassword, setTempPassword] = useState("");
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
        role,
        branch: branch ? Number(branch) : null,
      };
      if (editing) {
        await apiPatch(`/core/users/${editing.id}/`, body);
        setNotice(`تم حفظ المستخدم ${username.trim()}.`);
      } else {
        body.password = password;
        await apiPost(`/core/users/`, body);
        setNotice(`تم إنشاء المستخدم ${username.trim()}.`);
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
  return (
    <div>
      <PageHeader title="المستخدمون" subtitle="إنشاء المستخدمين وتعديل أدوارهم وفروعهم وإيقافهم." />
      {formError && <ErrorBox message={formError} />}
      {notice && <div className="alert alert-success">{notice}</div>}

      <Card title={editing ? `تعديل: ${editing.username}` : "مستخدم جديد"}>
        <form onSubmit={onSubmit} className="form-grid">
          <label>
            اسم المستخدم *
            <input value={username} onChange={(e) => setUsername(e.target.value)} disabled={!!editing} />
          </label>
          {!editing && (
            <label>
              كلمة المرور *
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="new-password"
              />
            </label>
          )}
          <label>
            الاسم الأول
            <input value={firstName} onChange={(e) => setFirstName(e.target.value)} />
          </label>
          <label>
            اسم العائلة
            <input value={lastName} onChange={(e) => setLastName(e.target.value)} />
          </label>
          <label>
            البريد الإلكتروني
            <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} dir="ltr" />
          </label>
          <label>
            الهاتف
            <input value={phone} onChange={(e) => setPhone(e.target.value)} dir="ltr" />
          </label>
          <label>
            الدور
            <select value={role} onChange={(e) => setRole(e.target.value)}>
              {ROLES.map((r) => (
                <option key={r.code} value={r.code}>
                  {r.label}
                </option>
              ))}
            </select>
          </label>
          <label>
            الفرع
            <select value={branch} onChange={(e) => setBranch(e.target.value)}>
              <option value="">— بلا فرع —</option>
              {(branches.data ?? []).map((b) => (
                <option key={b.id} value={String(b.id)}>
                  {b.name}
                </option>
              ))}
            </select>
          </label>
          <div className="form-actions">
            <button type="submit" className="btn btn-primary" disabled={saving}>
              {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "إنشاء المستخدم"}
            </button>
            {editing && (
              <button type="button" className="btn" onClick={startCreate}>
                إلغاء التعديل
              </button>
            )}
          </div>
        </form>
      </Card>

      <Card title={`المستخدمون (${list.length})`}>
        <table className="table">
          <thead>
            <tr>
              <th>المستخدم</th>
              <th>الاسم</th>
              <th>البريد</th>
              <th>الدور</th>
              <th>الفرع</th>
              <th>الحالة</th>
              <th>إجراءات</th>
            </tr>
          </thead>
          <tbody>
            {list.map((u) => (
              <tr key={u.id}>
                <td>{u.username}</td>
                <td>
                  {[u.first_name, u.last_name].filter(Boolean).join(" ") || "—"}
                </td>
                <td dir="ltr">{u.email || "—"}</td>
                <td>{roleLabel(u.role)}</td>
                <td>{branchName(u.branch)}</td>
                <td>{u.is_active === false ? "موقوف" : "نشط"}</td>
                <td>
                  <div className="row-actions">
                    <button type="button" className="btn btn-sm" onClick={() => startEdit(u)}>
                      تعديل
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={busyId === u.id}
                      onClick={() => toggleActive(u)}
                    >
                      {u.is_active === false ? "تفعيل" : "إيقاف"}
                    </button>
                    {resetFor === u.id ? (
                      <span className="row-actions">
                        <input
                          type="password"
                          placeholder="كلمة مؤقتة"
                          value={tempPassword}
                          onChange={(e) => setTempPassword(e.target.value)}
                          autoComplete="new-password"
                        />
                        <button
                          type="button"
                          className="btn btn-sm"
                          disabled={busyId === u.id}
                          onClick={() => onResetPassword(u)}
                        >
                          تأكيد
                        </button>
                        <button type="button" className="btn btn-sm" onClick={() => setResetFor(null)}>
                          إلغاء
                        </button>
                      </span>
                    ) : (
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => {
                          setResetFor(u.id);
                          setTempPassword("");
                          setFormError(null);
                        }}
                      >
                        كلمة مرور
                      </button>
                    )}
                    {u.id !== user?.id && (
                      <button
                        type="button"
                        className="btn btn-sm btn-danger"
                        disabled={busyId === u.id}
                        onClick={() => onDelete(u)}
                      >
                        حذف
                      </button>
                    )}
                  </div>
                </td>
              </tr>
            ))}
            {list.length === 0 && (
              <tr>
                <td colSpan={7} className="muted">
                  لا يوجد مستخدمون بعد.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </Card>
    </div>
  );
}
