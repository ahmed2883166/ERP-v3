import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  type Branch,
  type Company,
  type MenuItem,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { groupMenus, isMenuVisible, MODULE_LABELS } from "../nav";
import { Card, ErrorBox, Loading, PageHeader } from "../components/ui";

/** الترجمة العربية لأفعال الصلاحيات كما تأتي من الخادم "module:action". */
const ACTION_LABELS: Record<string, string> = {
  view: "عرض",
  create: "إنشاء",
  edit: "تعديل",
  delete: "حذف",
  post: "ترحيل",
  reverse: "عكس",
  approve: "اعتماد",
  manage: "إدارة",
};

/**
 * لوحة المستخدم — "لوحتي": بيانات الحساب والدور والشركة والفروع،
 * واختصارات سريعة حسب الدور (نفس قوائم القائمة الجانبية بعد تصفية
 * الصلاحيات)، وملخص الصلاحيات مجمّعة حسب الموديول.
 */
export default function UserPanelPage() {
  const { user } = useAuth();
  const { roles, permissions, hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const [companyName, setCompanyName] = useState("");
  const [branches, setBranches] = useState<Branch[]>([]);
  const [menus, setMenus] = useState<MenuItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!companyId) return;
    let alive = true;
    (async () => {
      setLoading(true);
      try {
        const [companies, branchList, menuList] = await Promise.all([
          apiGet<Company[]>(`/core/companies/`),
          apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
          apiGet<MenuItem[]>(`/modules/my-menus/?company=${companyId}`),
        ]);
        if (!alive) return;
        const hit = companies.find((c) => c.id === companyId);
        setCompanyName(
          hit?.name ??
            (typeof user?.company === "object" ? (user.company?.name ?? "") : ""),
        );
        setBranches(branchList);
        setMenus(menuList);
        setError(null);
      } catch (e) {
        if (alive)
          setError(e instanceof Error ? e.message : "تعذّر تحميل بيانات المستخدم");
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, [companyId, user]);

  const visibleMenus = useMemo(
    () => menus.filter((m) => isMenuVisible(m, hasPerm)),
    [menus, hasPerm],
  );
  const groups = useMemo(() => groupMenus(visibleMenus), [visibleMenus]);

  /** الصلاحيات مجمّعة حسب الموديول: "retail:view" → المبيعات: عرض. */
  const permGroups = useMemo(() => {
    const map = new Map<string, string[]>();
    for (const p of permissions) {
      const [mod, act] = p.split(":");
      if (!mod) continue;
      if (!map.has(mod)) map.set(mod, []);
      map.get(mod)!.push(act ?? "");
    }
    return [...map.entries()].sort((a, b) => a[0].localeCompare(b[0], "ar"));
  }, [permissions]);

  const displayName = user?.first_name || user?.username || "مستخدم";

  return (
    <div>
      <PageHeader
        title="لوحتي"
        subtitle={`مرحبًا ${displayName} — بيانات حسابك وصلاحياتك واختصاراتك حسب دورك`}
      />
      <ErrorBox message={error} />
      {loading ? (
        <Loading />
      ) : (
        <>
          <Card title="بيانات المستخدم">
            <div className="user-profile">
              <span className="user-avatar user-avatar-lg" aria-hidden="true">
                {displayName.trim().charAt(0)}
              </span>
              <div>
                <div className="user-profile-name">{displayName}</div>
                <div className="muted">@{user?.username}</div>
                <div className="tag-list">
                  {(roles.length > 0 ? roles : [user?.role ?? "مستخدم"]).map(
                    (r) => (
                      <span key={r} className="tag">
                        {r}
                      </span>
                    ),
                  )}
                </div>
                <div className="muted small">
                  الشركة: {companyName || "—"}
                </div>
                <div className="muted small">
                  الفروع:{" "}
                  {branches.length > 0
                    ? branches.map((b) => b.name).join("، ")
                    : "—"}
                </div>
              </div>
            </div>
          </Card>

          <Card title="اختصارات سريعة حسب دوري">
            {groups.length === 0 ? (
              <p className="muted">لا توجد شاشات متاحة لدورك بعد.</p>
            ) : (
              groups.map((g) => (
                <div key={g.key} className="quick-group">
                  <h3 className="sub-title">{g.label}</h3>
                  <div className="row-actions">
                    {g.items.map((m) => (
                      <Link
                        key={m.key}
                        to={m.path}
                        className="btn btn-outline-primary btn-sm"
                      >
                        {m.label_ar}
                      </Link>
                    ))}
                  </div>
                </div>
              ))
            )}
          </Card>

          <Card title="صلاحياتي">
            {permGroups.length === 0 ? (
              <p className="muted">لا توجد صلاحيات مسجلة.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>الموديول</th>
                      <th>الإجراءات المسموحة</th>
                    </tr>
                  </thead>
                  <tbody>
                    {permGroups.map(([mod, acts]) => (
                      <tr key={mod}>
                        <td>{MODULE_LABELS[mod] ?? mod}</td>
                        <td>
                          <div className="tag-list">
                            {acts.map((a) => (
                              <span key={a} className="tag">
                                {ACTION_LABELS[a] ?? a}
                              </span>
                            ))}
                          </div>
                        </td>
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
