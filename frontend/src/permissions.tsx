import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { notifyLoadError } from "./components/ui";
import { apiGet, getActiveBranch, subscribeActiveBranch } from "./api";
import { useAuth } from "./auth";

interface MyPermissions {
  roles: string[];
  permissions: string[];
  company_permissions?: string[];
}

interface PermissionsState {
  roles: string[];
  permissions: string[];
  loading: boolean;
  /** True if the current user has the "module:action" permission. */
  hasPerm: (code: string) => boolean;
  hasCompanyPerm: (code: string) => boolean;
}

const PermissionsContext = createContext<PermissionsState | null>(null);

/**
 * Loads GET /api/permissions/me/ per login and per active branch.
 * The backend scopes permissions to the active branch (company-wide roles
 * plus the active branch's roles), so the list is refetched whenever the
 * branch changes — otherwise a stale set would show menus the branch no
 * longer allows.
 * The backend expands roles (incl. admin) into the full permission list,
 * so hasPerm is plain set membership — no client-side role shortcuts.
 */
export function PermissionsProvider({ children }: { children: ReactNode }) {
  const { authed, loading: authLoading } = useAuth();
  const [roles, setRoles] = useState<string[]>([]);
  const [permissions, setPermissions] = useState<string[]>([]);
  const [companyPermissions, setCompanyPermissions] = useState<string[]>([]);
  // «تمّ التحميل مرة» غير «جارٍ التحميل الآن»: القائمة تصل لا حقًا، فبين
  // اكتمال الدخول ووصول الصلاحيات كانت هناك لقطة تكون فيها القائمة فارغة
  // وloading=false — فتومض «ليس لديك صلاحية» للمدير على شاشات محروسة.
  const [loaded, setLoaded] = useState(false);
  const [fetching, setFetching] = useState(false);
  // الفرع النشط جزء من مفتاح التحميل: تبديله يغيّر مجموعة الصلاحيات.
  const [branch, setBranch] = useState<string | null>(() => getActiveBranch());

  useEffect(() => subscribeActiveBranch(() => setBranch(getActiveBranch())), []);

  useEffect(() => {
    if (!authed) {
      setRoles([]);
      setPermissions([]);
      setCompanyPermissions([]);
      setFetching(false);
      setLoaded(false);
      return;
    }
    let alive = true;
    setFetching(true);
    apiGet<MyPermissions>("/permissions/me/")
      .then((d) => {
        if (alive) {
          setRoles(d.roles ?? []);
          setPermissions(d.permissions ?? []);
          setCompanyPermissions(d.company_permissions ?? []);
        }
      })
      .catch((err: unknown) => {
        if (!alive) return;
        setRoles([]);
        setPermissions([]);
        setCompanyPermissions([]);
        // الفشل كان يُبتلع فتختفي القائمة والأزرار بلا أي تفسير للمستخدم.
        notifyLoadError(
          err instanceof Error ? err.message : "تعذّر تحميل الصلاحيات",
        );
      })
      .finally(() => {
        if (alive) {
          setFetching(false);
          setLoaded(true);
        }
      });
    return () => {
      alive = false;
    };
  }, [authed, branch]);

  // لا يُعلن «ممنوع» قبل أن تصل الصلاحيات فعلًا (ولا أثناء تبديل الفرع).
  const loading = authLoading || (authed && (!loaded || fetching));

  const hasPerm = useCallback(
    (code: string) => permissions.includes(code),
    [permissions],
  );

  const hasCompanyPerm = useCallback(
    (code: string) => companyPermissions.includes(code),
    [companyPermissions],
  );

  const value = useMemo<PermissionsState>(
    () => ({ roles, permissions, loading, hasPerm, hasCompanyPerm }),
    [roles, permissions, loading, hasPerm, hasCompanyPerm],
  );

  return (
    <PermissionsContext.Provider value={value}>{children}</PermissionsContext.Provider>
  );
}

/**
 * هل يملك المستخدم أيًّا من هذه الصلاحيات؟
 *
 * المستندات المشتركة بين موديولين (إيصال عميل، دفعة مقدمة من عميل،
 * مدفوعات وسلف الموردين) تُقبل بالصلاحية الأصلية أو بصلاحية `partners` —
 * بديل إضافي لا استبدال، فلا يُسحب شيء ممن كان يعمل.
 */
export function hasAnyPerm(
  hasPerm: (code: string) => boolean,
  codes: string[],
): boolean {
  return codes.some((code) => hasPerm(code));
}

export function usePermissions(): PermissionsState {
  const ctx = useContext(PermissionsContext);
  if (!ctx) throw new Error("usePermissions must be used inside PermissionsProvider");
  return ctx;
}
