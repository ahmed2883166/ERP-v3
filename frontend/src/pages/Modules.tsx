import { useState } from "react";
import { apiGet, apiPost, companyIdOf, type ModuleInfo } from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";

export default function ModulesPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const { hasPerm } = usePermissions();
  // modules:manage هي صلاحية التفعيل والإيقاف (وحدها)، وmodules:view للعرض.
  const canManage = hasPerm("modules:manage") && hasPerm("core:branch_all");
  // قرار ترخيص لا قرار تشغيل: التفعيل والإيقاف لحساب مالك الشركة وحده
  // (أو المشرف العام). الخادم يرفض غيره بـ403، والواجهة توضّح السبب.
  const isOwner = Boolean(user?.is_owner ?? user?.is_superuser);
  const canToggle = canManage && isOwner;
  const [busyCode, setBusyCode] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const modules = useLoad<ModuleInfo[]>(
    () => apiGet<ModuleInfo[]>(`/modules/available/?company=${companyId}`),
    [companyId],
  );

  const toggle = async (m: ModuleInfo) => {
    if (!companyId || m.is_core || !canToggle) return;
    if (
      m.is_active &&
      !window.confirm(
        `إيقاف وحدة «${m.name_ar ?? m.code}»؟ شاشاتها ووظائفها ستختفي من الشركة حتى إعادة تفعيلها.`,
      )
    )
      return;
    setBusyCode(m.code);
    setError(null);
    try {
      await apiPost("/modules/" + (m.is_active ? "deactivate" : "activate") + "/", {
        company: companyId,
        code: m.code,
      });
      // Refresh list.
      const fresh = await apiGet<ModuleInfo[]>(`/modules/available/?company=${companyId}`);
      modules.setData(fresh);
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر تغيير حالة الوحدة");
    } finally {
      setBusyCode(null);
    }
  };

  return (
    <div>
      <PageHeader title="إدارة الوحدات" subtitle="فعّل الوحدات التي تحتاجها وعطّل ما لا تستخدمه — الوحدات الأساسية لا يمكن تعطيلها" />
      {canManage && !isOwner ? (
        <p className="muted small">
          تفعيل وإيقاف الوحدات من صلاحية حساب مالك الشركة وحده — كلّم المالك لتغيير وحدات الشركة.
        </p>
      ) : null}
      <ErrorBox message={error} />
      {modules.loading ? (
        <Loading />
      ) : modules.error ? (
        <ErrorBox message={modules.error} />
      ) : (
        <div className="module-grid">
          {(modules.data ?? []).map((m) => (
            <Card key={m.code}>
              <div className="module-head">
                <h3>{m.name_ar}</h3>
                {m.is_core ? (
                  <span className="badge badge-core">أساسي</span>
                ) : m.is_active ? (
                  <span className="badge badge-on">مفعّلة</span>
                ) : (
                  <span className="badge badge-off">معطّلة</span>
                )}
              </div>
              <p className="muted">{m.description_ar || m.name_en}</p>
              <div className="muted small">
                {m.activity ? `النشاط: ${m.activity}` : ""} {m.version ? `• الإصدار: ${m.version}` : ""}
              </div>
              <button type="button"
                className={`btn ${m.is_active ? "btn-outline-danger" : "btn-primary"}`}
                disabled={!canToggle || m.is_core || busyCode === m.code}
                onClick={() => void toggle(m)}
              >
                {m.is_core
                  ? "وحدة أساسية"
                  : busyCode === m.code
                    ? "جارٍ التنفيذ…"
                    : !canToggle
                      ? "التفعيل بإيد المالك"
                      : m.is_active
                        ? "تعطيل"
                        : "تفعيل"}
              </button>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
