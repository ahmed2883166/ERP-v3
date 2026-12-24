// بنود المرتب: الاستحقاقات والاستقطاعات — قائمة وبحث وفلترة.
// الإضافة والتعديل في شاشة مستقلة (PayrollComponentForm.tsx).
import { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  hrApi,
  type Account,
  type PayrollComponent,
} from "../../api";
import { useAuth } from "../../auth";
import { ListFilters } from "../../components/ListFilters";
import { usePermissions } from "../../permissions";
import {
  accountPathLabel,
  buildAccountTree,
  type AccountTreeNode,
} from "../../components/AccountPicker";
import {
  Card,
  ErrorBox,
  Loading,
  PageHeader,
  useLoad, CreateLink } from "../../components/ui";
import {
  COMPONENT_KIND_LABELS,
  COMPONENT_METHOD_LABELS,
  isSystemComponent,
  kindLabel,
  methodLabel,
} from "./payrollComponentOptions";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

/** تطبيع البحث العربي: بلا تشكيل، واختلافات الألف والياء والتاء المربوطة. */
function normalize(value: string): string {
  return value
    .trim()
    .toLocaleLowerCase("ar")
    .replace(/[\u064B-\u065F\u0670]/g, "")
    .replace(/[إأآ]/g, "ا")
    .replace(/ى/g, "ي")
    .replace(/ة/g, "ه");
}

type LinkFilter = "all" | "system" | "manual";
type StatusFilter = "all" | "active" | "inactive";

export default function PayrollComponentsPage() {
  const { user } = useAuth();
  const { hasPerm, hasCompanyPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const canEditCompany = hasCompanyPerm("hr:edit");
  const canCreate = hasPerm("hr:create") && canEditCompany;
  const canEdit = hasPerm("hr:edit") && canEditCompany;
  const canDelete = hasPerm("hr:delete") && hasCompanyPerm("hr:delete");

  const location = useLocation();
  const navigate = useNavigate();
  // رسالة النجاح تصل مع الرجوع من شاشة الإضافة/التعديل.
  const [flash, setFlash] = useState<string | null>(() => {
    const state = location.state as { flash?: string } | null;
    return state?.flash ?? null;
  });
  useEffect(() => {
    if (location.state) navigate(location.pathname, { replace: true, state: null });
  }, [location.pathname, location.state, navigate]);

  const [search, setSearch] = useState("");
  const [kind, setKind] = useState("");
  const [method, setMethod] = useState("");
  const [link, setLink] = useState<LinkFilter>("all");
  const [status, setStatus] = useState<StatusFilter>("all");
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);

  const components = useLoad<PayrollComponent[]>(
    () => hrApi.payrollComponents.list(companyId ?? 0),
    [companyId],
  );
  const accounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId ?? 0}`),
    [companyId],
  );
  // بنود استحقاق معفاة بلا سند إعفاء: صفوف قديمة سبقت الإصلاح — تتعرض
  // للعين بدل ما تفضل مدفونة وتنقص وعاء الضريبة بصمت.
  const exemptReview = useLoad<{
    count: number;
    components: { id: number; code: string; name_ar: string; is_active: boolean }[];
  }>(
    () => apiGet(`/hr/payroll-components/tax-exempt-review/?company=${companyId ?? 0}`),
    [companyId],
  );
  const accountNodes = useMemo(
    () => buildAccountTree(accounts.data ?? []),
    [accounts.data],
  );
  const accountById = useMemo(() => {
    const map = new Map<number, AccountTreeNode>();
    for (const node of accountNodes) map.set(node.account.id, node);
    return map;
  }, [accountNodes]);

  const refresh = async () => {
    components.setData(await hrApi.payrollComponents.list(companyId ?? 0));
  };

  const rows = useMemo(() => {
    const needle = normalize(search);
    return (components.data ?? []).filter((component) => {
      if (needle) {
        const haystack = normalize(`${component.code} ${component.name_ar}`);
        if (!haystack.includes(needle)) return false;
      }
      if (kind && component.kind !== kind) return false;
      if (method && component.method !== method) return false;
      const system = isSystemComponent(component);
      if (link === "system" && !system) return false;
      if (link === "manual" && system) return false;
      if (status === "active" && component.is_active === false) return false;
      if (status === "inactive" && component.is_active !== false) return false;
      return true;
    });
  }, [components.data, search, kind, method, link, status]);

  const total = (components.data ?? []).length;

  /** الحساب المحاسبي لكل بند: حساب المصروف للاستحقاق، وحساب الالتزام
   *  للاستقطاع، والاثنان لحصة صاحب العمل. */
  const accountsOf = (component: PayrollComponent) => {
    const ids: Array<number | null | undefined> = [];
    if (component.kind === "earning" || component.kind === "employer_share")
      ids.push(component.expense_account);
    if (component.kind === "deduction" || component.kind === "employer_share")
      ids.push(component.payable_account);
    return ids.map((id) => (id ? accountById.get(id) ?? null : null));
  };
  const filtering =
    search.trim() !== "" || kind !== "" || method !== "" || link !== "all" || status !== "all";

  const resetFilters = () => {
    setSearch("");
    setKind("");
    setMethod("");
    setLink("all");
    setStatus("all");
  };

  const remove = async (component: PayrollComponent) => {
    if (!window.confirm(`حذف البند ${component.code} — ${component.name_ar}؟`)) return;
    setActionError(null);
    setBusyId(component.id);
    try {
      await hrApi.payrollComponents.remove(component.id);
      await refresh();
      setFlash(`تم حذف البند ${component.name_ar}.`);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر حذف البند");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div>
      <PageHeader
        title="تعريف البنود"
        subtitle="كل بند مرة واحدة: الاسم وطريقة الحساب والنوع والمعالجة الضريبية والتأمينية وقواعد تطبيقه — ولا بند يُعرَّف في شاشتين"
      />

      {flash && (
        <div className="success-box" role="status">
          {flash}
        </div>
      )}
      <ErrorBox message={actionError} />

      {(exemptReview.data?.count ?? 0) > 0 && (
        <div className="notice-box" role="status">
          <strong>{exemptReview.data?.count} بند استحقاق معفى من ضريبة المرتبات بلا سند إعفاء.</strong>{" "}
          الإعفاء يحتاج مادة أو بند أو سبب مكتوب (م ١٣ — قانون ٩١/٢٠٠٥)؛ البنود دي خارج وعاء
          الضريبة لحد ما تصححها:
          <ul style={{ margin: "0.4rem 0 0", paddingInlineStart: "1.1rem" }}>
            {(exemptReview.data?.components ?? []).map((component) => (
              <li key={component.id}>
                <Link to={`/hr/payroll-components/${component.id}`}>
                  {component.code} — {component.name_ar}
                </Link>
                {component.is_active ? "" : " (موقوف)"}
              </li>
            ))}
          </ul>
        </div>
      )}

      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          {canCreate && (
            <CreateLink className="btn btn-primary" to="/hr/payroll-components/new">
              + بند جديد
            </CreateLink>
          )}
        </div>

        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث بالكود أو الاسم…"
        />

        <div
          style={{
            display: "flex",
            gap: "0.5rem",
            flexWrap: "wrap",
            alignItems: "end",
            marginBottom: "0.75rem",
          }}
        >
          <label className="field" style={{ minWidth: "10rem" }}>
            <span>النوع</span>
            <select value={kind} onChange={(e) => setKind(e.target.value)}>
              <option value="">— الكل —</option>
              {Object.entries(COMPONENT_KIND_LABELS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="field" style={{ minWidth: "12rem" }}>
            <span>طريقة الحساب</span>
            <select value={method} onChange={(e) => setMethod(e.target.value)}>
              <option value="">— الكل —</option>
              {Object.entries(COMPONENT_METHOD_LABELS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="field" style={{ minWidth: "10rem" }}>
            <span>الارتباط</span>
            <select
              value={link}
              onChange={(e) => setLink(e.target.value as LinkFilter)}
            >
              <option value="all">— الكل —</option>
              <option value="system">مرتبط بالنظام</option>
              <option value="manual">يدوي</option>
            </select>
          </label>
          <label className="field" style={{ minWidth: "10rem" }}>
            <span>الحالة</span>
            <select
              value={status}
              onChange={(e) => setStatus(e.target.value as StatusFilter)}
            >
              <option value="all">— الكل —</option>
              <option value="active">نشط</option>
              <option value="inactive">موقوف</option>
            </select>
          </label>
          {filtering && (
            <Button variant="outline-secondary" type="button" onClick={resetFilters}>
              مسح الفلاتر
            </Button>
          )}
          <span style={{ color: "var(--muted)" }}>
            عدد النتائج: {filtering ? `${rows.length} من ${total}` : total}
          </span>
        </div>

        {components.loading ? (
          <Loading />
        ) : components.error ? (
          <ErrorBox message={components.error} />
        ) : total === 0 ? (
          <EmptyState title="لا توجد بنود مرتب بعد." />
        ) : rows.length === 0 ? (
          <EmptyState title="لا توجد بنود مطابقة للبحث أو الفلاتر." />
        ) : (
          <>
            <div className="table-wrap">
              <table className="table sticky-actions table--excel">
                <thead>
                  <tr>
                    <th>الكود</th>
                    <th>الاسم</th>
                    <th>النوع</th>
                    <th>طريقة الحساب</th>
                    <th>الحساب المحاسبي</th>
                    <th>الارتباط</th>
                    <th>الحالة</th>
                    <th>إجراءات</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((component) => {
                    const system = isSystemComponent(component);
                    return (
                      <tr key={component.id}>
                        <td>{component.code}</td>
                        <td style={{ maxWidth: "9rem" }}>{component.name_ar}</td>
                        <td>{kindLabel(component.kind)}</td>
                        <td style={{ maxWidth: "8rem" }}>{methodLabel(component.method)}</td>
                        <td style={{ maxWidth: "14rem" }}>
                          {accountsOf(component).map((node, index) =>
                            node ? (
                              <div
                                key={node.account.id}
                                title={accountPathLabel(node)}
                                style={{
                                  whiteSpace: "nowrap",
                                  overflow: "hidden",
                                  textOverflow: "ellipsis",
                                }}
                              >
                                {node.account.code} — {node.account.name_ar}
                              </div>
                            ) : (
                              <Link
                                key={`missing-${index}`}
                                className="badge bg-danger"
                                to={`/hr/payroll-components/${component.id}/edit`}
                                title="اربط البند بالحساب الناقص — البند بلا حساب لا يُطبَّق"
                              >
                                بلا حساب — اربطه
                              </Link>
                            ),
                          )}
                        </td>
                        <td>
                          <span
                            className={`badge ${system ? "bg-info text-dark" : "bg-secondary"}`}
                          >
                            {system ? "مرتبط بالنظام" : "يدوي"}
                          </span>
                        </td>
                        <td>
                          <span
                            className={`badge ${component.is_active === false ? "bg-danger" : "bg-success"}`}
                          >
                            {component.is_active === false ? "موقوف" : "نشط"}
                          </span>
                        </td>
                        <td>
                          {canEdit && (
                            <Link
                              className="btn btn-sm btn-outline-secondary"
                              to={`/hr/payroll-components/${component.id}/edit`}
                            >
                              تعديل
                            </Link>
                          )}{" "}
                          {canDelete && (
                            <Button variant="outline-danger" size="sm" type="button" disabled={busyId === component.id} onClick={() => void remove(component)}
                            >
                              حذف
                            </Button>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </>
        )}
      </Card>
    </div>
  );
}
