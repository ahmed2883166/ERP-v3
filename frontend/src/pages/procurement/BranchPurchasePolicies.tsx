import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { apiDelete, apiGet, apiPatch, apiPost, companyIdOf } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad, CreateLink } from "../../components/ui";
import { useLookups } from "../commercial";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

// سياسة شراء لكل فرع: تعطيل الشراء في الفرع أو حصر مورديه المسموحين.
// فرع بلا سياسة = شراء غير مقيد. تُفرض السياسة عند إنشاء أمر الشراء
// وفاتورة الشراء (رفض عربي واضح).
export interface BranchPurchasePolicy {
  id: number;
  branch: number;
  branch_name?: string;
  purchasing_enabled: boolean;
  allowed_suppliers: number[];
  allowed_supplier_names: string[];
  notes?: string;
}

export default function BranchPurchasePoliciesPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("purchasing:create");
  const canEdit = hasPerm("purchasing:edit");
  const canDelete = hasPerm("purchasing:delete");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/purchasing/branch-policies/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [branch, setBranch, defaultBranch] = useDefaultBranch();
  const [enabled, setEnabled] = useState(true);
  const [allowed, setAllowed] = useState<string[]>([]);

  const policies = useLoad<BranchPurchasePolicy[]>(
    () =>
      apiGet<BranchPurchasePolicy[]>(
        `/purchasing/branch-purchase-policies/?company=${companyId}`,
      ),
    [companyId],
  );
  const reload = async () => {
    policies.setData(
      await apiGet<BranchPurchasePolicy[]>(
        `/purchasing/branch-purchase-policies/?company=${companyId}`,
      ),
    );
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!branch) return setFormError("اختر الفرع.");
    if (!enabled && !window.confirm("تعطيل الشراء لهذا الفرع بالكامل؟ لن يستطيع أحد إنشاء أوامر أو فواتير شراء عليه.")) return;
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<BranchPurchasePolicy>("/purchasing/branch-purchase-policies/", {
        company: companyId,
        branch: Number(branch),
        purchasing_enabled: enabled,
        allowed_suppliers: allowed.map(Number),
      });
      setBranch(defaultBranch);
      setEnabled(true);
      setAllowed([]);
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/purchasing/branch-policies");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ السياسة");
    } finally {
      setSaving(false);
    }
  };

  const toggleEnabled = async (policy: BranchPurchasePolicy) => {
    setFormError(null);
    try {
      await apiPatch<BranchPurchasePolicy>(
        `/purchasing/branch-purchase-policies/${policy.id}/`,
        { purchasing_enabled: !policy.purchasing_enabled },
      );
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر تعديل السياسة");
    }
  };

  const remove = async (policy: BranchPurchasePolicy) => {
    if (!window.confirm("حذف سياسة الشراء لهذا الفرع؟ سيعود الفرع للسياسة الافتراضية.")) return;
    setFormError(null);
    try {
      await apiDelete(`/purchasing/branch-purchase-policies/${policy.id}/`);
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف السياسة");
    }
  };

  const branchesWithPolicy = new Set((policies.data ?? []).map((p) => p.branch));

  return (
    <div>
      <PageHeader
        title={isNew ? "سياسة فرع جديدة" : "سياسات شراء الفروع"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "تفعيل أو تعطيل الشراء لكل فرع وحصر مورديه المسموحين"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/purchasing/branch-policies">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && canCreate && (
        <Card title="بيانات السياسة">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>الفرع *</span>
                <select value={branch} onChange={(e) => setBranch(e.target.value)} required>
                  <option value="">— اختر الفرع —</option>
                  {(lookups.branches.data ?? [])
                    .filter((b) => !branchesWithPolicy.has(b.id))
                    .map((b) => (
                      <option key={b.id} value={String(b.id)}>{b.name}</option>
                    ))}
                </select>
              </label>
              <label className="field">
                <span>الشراء مفعّل في هذا الفرع</span>
                <input
                  type="checkbox"
                  checked={enabled}
                  onChange={(e) => setEnabled(e.target.checked)}
                />
              </label>
              <label className="field">
                <span>الموردون المسموحون (فارغ = الكل)</span>
                <select
                  multiple
                  value={allowed}
                  onChange={(e) =>
                    setAllowed(Array.from(e.target.selectedOptions, (o) => o.value))
                  }
                >
                  {(lookups.suppliers.data ?? []).map((s) => (
                    <option key={s.id} value={String(s.id)}>{s.name}</option>
                  ))}
                </select>
              </label>
            </div>
            <p className="muted small">
              فرع بلا سياسة شراؤه غير مقيد. سياسة معطّلة ترفض إنشاء أوامر
              وفاتير شراء للفرع، وقائمة موردين غير فارغة ترفض من خارجها.
            </p>
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ السياسة"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/purchasing/branch-policies">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="سياسات الفروع">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/purchasing/branch-policies/new">+ جديد</CreateLink>
        </div>
        {policies.loading ? (
          <Loading />
        ) : policies.error ? (
          <ErrorBox message={policies.error} />
        ) : (policies.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد سياسات — شراء كل الفروع غير مقيد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الفرع</th><th>الشراء</th><th>الموردون المسموحون</th>
                  {(canEdit || canDelete) && <th>إجراءات</th>}
                </tr>
              </thead>
              <tbody>
                {(policies.data ?? []).map((p) => (
                  <tr key={p.id}>
                    <td>{p.branch_name ?? p.branch}</td>
                    <td>
                      <StatusBadge tone={p.purchasing_enabled ? "green" : "red"}>
                        {p.purchasing_enabled ? "مفعّل" : "معطّل"}
                      </StatusBadge>
                    </td>
                    <td>
                      {p.allowed_supplier_names.length > 0
                        ? p.allowed_supplier_names.join("، ")
                        : "كل الموردين"}
                    </td>
                    {(canEdit || canDelete) && (
                      <td className="row-actions">
                        {canEdit && (
                          <Button variant="outline-secondary" size="sm" type="button" onClick={() => void toggleEnabled(p)}
                          >
                            {p.purchasing_enabled ? "تعطيل الشراء" : "تفعيل الشراء"}
                          </Button>
                        )}
                        {canDelete && (
                          <Button variant="outline-secondary" size="sm" type="button" onClick={() => void remove(p)}
                          >
                            حذف السياسة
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
