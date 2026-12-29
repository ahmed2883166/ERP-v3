import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  contractingApi,
  fmtMoney,
  type ContractingProject,
} from "../../api";
import { usePermissions } from "../../permissions";
import { Card, CreatePermissionNotice, ErrorBox, Loading, PageHeader, useLoad, CreateLink,
  DataTable,
} from "../../components/ui";
import {
  PROJECT_STATUS_AR,
  StatusPill,
  today,
  useContractingLookups,
} from "./shared";
import { fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { RowActions } from "../../components/RowActions";
import { EmptyState } from "../../components/EmptyState";
import { resolveDefaultBranch } from "../../hooks/useDefaultBranch";
import { SearchSelect } from "../../components/SearchSelect";

interface ProjectForm {
  name: string;
  branch: string;
  client: string;
  location: string;
  start_date: string;
  end_date: string;
  budget: string;
  status: string;
}

const EMPTY_FORM: Omit<ProjectForm, "branch"> = {
  name: "",
  client: "",
  location: "",
  start_date: today(),
  end_date: "",
  budget: "",
  status: "PLANNING",
};

export default function ProjectsPage() {
  const { hasPerm } = usePermissions();
  // صف التفاصيل عند الطلب: صف واحد مفتوح في كل مرة.
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const canCreate = hasPerm("contracting:create");
  const canEdit = hasPerm("contracting:edit");
  const canDelete = hasPerm("contracting:delete");
  const { companyId, customers, branches } = useContractingLookups();
  // شاشتان: قائمة المشاريع ومسار الإنشاء (التعديل يفضل في القائمة من صف الجدول).
  const isNew = Boolean(useMatch("/contracting/projects/new"));
  const navigate = useNavigate();

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState<ContractingProject | null>(null);
  // شاشة إنشاء: تبدأ بفرع الترويسة بدل حقل فارغ (بند ٩٩).
  const defaultBranch = resolveDefaultBranch();
  const [form, setForm] = useState<ProjectForm>(() => ({ ...EMPTY_FORM, branch: defaultBranch }));

  const projects = useLoad<ContractingProject[]>(
    () => contractingApi.projects.list(companyId ?? 0),
    [companyId],
  );

  const refresh = async () => {
    projects.setData(await contractingApi.projects.list(companyId ?? 0));
  };

  const setF = <K extends keyof ProjectForm>(key: K, value: ProjectForm[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const startCreate = () => {
    setEditing(null);
    setForm({ ...EMPTY_FORM, branch: defaultBranch });
    setFormError(null);
  };

  const startEdit = (p: ContractingProject) => {
    setEditing(p);
    setForm({
      name: p.name,
      branch: p.branch ? String(p.branch) : "",
      client: p.client ? String(p.client) : "",
      location: p.location ?? "",
      start_date: p.start_date ?? "",
      end_date: p.end_date ?? "",
      budget: String(p.budget ?? 0),
      status: p.status ?? "PLANNING",
    });
    setFormError(null);
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (editing ? !canEdit : !canCreate) return;
    if (!companyId) return;
    setFormError(null);
    setSaving(true);
    try {
      const body = {
        name: form.name,
        branch: form.branch ? Number(form.branch) : null,
        client: form.client ? Number(form.client) : null,
        location: form.location || "",
        start_date: form.start_date || null,
        end_date: form.end_date || null,
        budget: Number(form.budget || 0),
        status: form.status,
      };
      if (editing) await contractingApi.projects.update(editing.id, body);
      else await contractingApi.projects.create(body);
      setForm({ ...EMPTY_FORM, branch: defaultBranch });
      setEditing(null);
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/contracting/projects");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ المشروع");
    } finally {
      setSaving(false);
    }
  };

  const remove = async (p: ContractingProject) => {
    if (!window.confirm(`حذف المشروع ${p.name}؟`)) return;
    try {
      await contractingApi.projects.remove(p.id);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف المشروع");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "مشروع جديد" : "المشاريع"}
        subtitle={
          isNew
            ? canCreate
              ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا. المقاولات بعملة الشركة فقط: أي عملة أخرى تُرفض، حوّل المبلغ قبل الإدخال"
              : undefined
            : "مشاريع المقاولات — الميزانية والحالة وتقرير التكلفة لكل مشروع. كل المبالغ بعملة الشركة فقط"
        }
      />
      {isNew && canCreate && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/contracting/projects">← رجوع للقائمة</Link>
        </div>
      )}

      {isNew && !canCreate && (
        <CreatePermissionNotice
          subject="مشروع"
          permission="contracting:create"
          returnTo="/contracting/projects"
        />
      )}
      {(isNew || editing) && (editing ? canEdit : canCreate) && (
        <Card title={editing ? `تعديل المشروع ${editing.name}` : "بيانات المشروع"}>
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>اسم المشروع *</span>
              <input value={form.name} onChange={(e) => setF("name", e.target.value)} required />
            </label>
            <label className="field">
              <span>الفرع</span>
              <select value={form.branch} onChange={(e) => setF("branch", e.target.value)}>
                <option value="">— على مستوى الشركة —</option>
                {(branches.data ?? []).map((b) => (
                  <option key={b.id} value={String(b.id)}>{b.name}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>العميل</span>
              <SearchSelect
                bare
                ariaLabel="العميل"
                value={form.client}
                onChange={(v) => setF("client", v)}
                emptyLabel="— بدون عميل —"
                placeholder="اكتب الاسم أو الموبايل"
                options={(customers.data ?? []).map((c) => ({
                  value: String(c.id),
                  label: c.name,
                  extra: [c.phone, c.tax_number].filter(Boolean).join(" "),
                }))}
              />
            </label>
            <label className="field">
              <span>الموقع</span>
              <input value={form.location} onChange={(e) => setF("location", e.target.value)} />
            </label>
            <label className="field">
              <span>تاريخ البداية</span>
              <DateInput value={form.start_date} onChange={(v) => setF("start_date", v)} />
            </label>
            <label className="field">
              <span>تاريخ النهاية</span>
              <DateInput value={form.end_date} onChange={(v) => setF("end_date", v)} />
            </label>
            <label className="field">
              <span>الميزانية</span>
              <input type="number" step="0.01" min="0" value={form.budget} onChange={(e) => setF("budget", e.target.value)} />
            </label>
            <label className="field">
              <span>الحالة *</span>
              <select value={form.status} onChange={(e) => setF("status", e.target.value)}>
                {Object.entries(PROJECT_STATUS_AR).map(([v, l]) => (
                  <option key={v} value={v}>{l}</option>
                ))}
              </select>
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "حفظ المشروع"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/contracting/projects">رجوع للقائمة</Link>
              {editing && (
                <Button variant="outline-secondary" type="button" onClick={startCreate}>
                  إلغاء التعديل
                </Button>
              )}
            </div>
          </form>
          <ErrorBox message={formError} />
        </Card>
      )}

      {!isNew && (
        <>
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/contracting/projects/new">+ مشروع جديد</CreateLink>
        </div>
        {projects.loading ? (
          <Loading />
        ) : projects.error ? (
          <ErrorBox message={projects.error} />
        ) : (projects.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد مشاريع بعد." />
        ) : (
          <DataTable
            columns={[
                       { key: "c1", header: "المشروع", render: (p) => p.name },
                       { key: "c2", header: "العميل", render: (p) => p.client_name ?? "—" },
                       { key: "c3", header: "الموقع", render: (p) => p.location || "—" },
                       {
                key: "c4",
                header: "البداية",
                className: "nowrap",
                render: (p) => fmtDateDMY(p.start_date),
              },
                       {
                key: "c7",
                header: "الحالة",
                render: (p) => <StatusPill status={p.status} labels={PROJECT_STATUS_AR} />,
              },
                       {
                key: "actions",
                header: "إجراءات",
                render: (p) => (
                  <RowActions
                    primary={
                      canEdit ? (
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => startEdit(p)}>
                          تعديل
                        </Button>
                      ) : (
                        <Link
                          className="btn btn-sm btn-outline-secondary"
                          to={`/reports/project-profitability?project=${p.id}`}
                        >
                          تقرير التكلفة
                        </Link>
                      )
                    }
                  >
                    <Link
                      className="btn btn-sm btn-outline-primary"
                      to={`/reports/project-profitability?project=${p.id}`}
                    >
                      تقرير التكلفة
                    </Link>
                    {canDelete && (
                      <Button variant="outline-danger" size="sm" type="button" onClick={() => void remove(p)}>
                        حذف
                      </Button>
                    )}
                    <Button
                      variant="outline-secondary"
                      size="sm"
                      type="button"
                      onClick={() => setExpandedId(expandedId === p.id ? null : p.id)}
                    >
                      {expandedId === p.id ? "إخفاء التفاصيل" : "التفاصيل"}
                    </Button>
                  </RowActions>
                ),
              },
                     ]}
            rows={projects.data ?? []}
        renderDetailRow={(p) =>
          expandedId === p.id ? (
          <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
            <span>النهاية: <strong>{fmtDateDMY(p.end_date)}</strong></span>
            <span>الميزانية: <strong>{fmtMoney(p.budget)}</strong></span>
          </div>
          ) : null
        }
            rowKey={(p) => p.id}
  tableClassName="table--mobile-cards"
/>
        )}
      </Card>
        </>
      )}
    </div>
  );
}
