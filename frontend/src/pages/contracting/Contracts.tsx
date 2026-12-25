import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  contractingApi,
  fmtMoney,
  type ContractingContract,
} from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink,
  DataTable,
} from "../../components/ui";
import {
  CONTRACT_STATUS_AR,
  StatusPill,
  today,
  useContractingLookups,
} from "./shared";
import { fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { RowActions } from "../../components/RowActions";
import { EmptyState } from "../../components/EmptyState";
import { fmtQty } from "../reports/format";

interface ContractForm {
  project: string;
  number: string;
  display_number?: string;
  title: string;
  amount: string;
  retention_rate: string;
  start_date: string;
  end_date: string;
  status: string;
}

const EMPTY_FORM: ContractForm = {
  project: "",
  number: "",
  title: "",
  amount: "",
  retention_rate: "5",
  start_date: today(),
  end_date: "",
  status: "DRAFT",
};

export default function ContractsPage() {
  const { hasPerm } = usePermissions();
  // صف التفاصيل عند الطلب: صف واحد مفتوح في كل مرة.
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const canCreate = hasPerm("contracting:create");
  const canEdit = hasPerm("contracting:edit");
  const canDelete = hasPerm("contracting:delete");
  const { companyId, projects } = useContractingLookups();
  // شاشتان: قائمة العقود ومسار الإنشاء (التعديل يفضل في القائمة من صف الجدول).
  const isNew = Boolean(useMatch("/contracting/contracts/new"));
  const navigate = useNavigate();

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState<ContractingContract | null>(null);
  const [form, setForm] = useState<ContractForm>(EMPTY_FORM);
  const [projectFilter, setProjectFilter] = useState("");

  const contracts = useLoad<ContractingContract[]>(
    () =>
      contractingApi.contracts.list(companyId ?? 0, {
        project: projectFilter ? Number(projectFilter) : undefined,
      }),
    [companyId, projectFilter],
  );

  const refresh = async () => {
    contracts.setData(
      await contractingApi.contracts.list(companyId ?? 0, {
        project: projectFilter ? Number(projectFilter) : undefined,
      }),
    );
  };

  const setF = <K extends keyof ContractForm>(key: K, value: ContractForm[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const startCreate = () => {
    setEditing(null);
    setForm(EMPTY_FORM);
    setFormError(null);
  };

  const startEdit = (c: ContractingContract) => {
    setEditing(c);
    setForm({
      project: String(c.project),
      number: c.number,
      title: c.title,
      amount: String(c.amount ?? 0),
      retention_rate: String(c.retention_rate ?? 5),
      start_date: c.start_date ?? "",
      end_date: c.end_date ?? "",
      status: c.status ?? "DRAFT",
    });
    setFormError(null);
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (editing ? !canEdit : !canCreate) return;
    if (!companyId) return;
    if (form.start_date && form.end_date && form.end_date < form.start_date) {
      setFormError("تاريخ نهاية العقد قبل تاريخ بدايته.");
      return;
    }
    setFormError(null);
    setSaving(true);
    try {
      const body = {
        project: Number(form.project),
        title: form.title,
        amount: Number(form.amount || 0),
        retention_rate: Number(form.retention_rate || 0),
        start_date: form.start_date || null,
        end_date: form.end_date || null,
        status: form.status,
      };
      if (editing) await contractingApi.contracts.update(editing.id, body);
      else await contractingApi.contracts.create(body);
      setForm(EMPTY_FORM);
      setEditing(null);
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/contracting/contracts");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ العقد");
    } finally {
      setSaving(false);
    }
  };

  const remove = async (c: ContractingContract) => {
    if (!window.confirm(`حذف العقد ${c.display_number ?? c.number} — ${c.title}؟`)) return;
    try {
      await contractingApi.contracts.remove(c.id);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف العقد");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "عقد مقاولات جديد" : "عقود المقاولات"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "عقود المشاريع — القيمة ونسبة محجوز الضمان والمدة"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/contracting/contracts">← رجوع للقائمة</Link>
        </div>
      )}

      {(isNew || editing) && (editing ? canEdit : canCreate) && (
        <Card title={editing ? `تعديل العقد ${editing.display_number ?? editing.number}` : "بيانات العقد"}>
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>المشروع *</span>
              <select value={form.project} onChange={(e) => setF("project", e.target.value)} required>
                <option value="">— اختر المشروع —</option>
                {(projects.data ?? []).map((p) => (
                  <option key={p.id} value={String(p.id)}>{p.name}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>رقم العقد</span>
              <input value={editing ? editing.display_number ?? editing.number : "يُرقَّم عند تفعيل العقد"} readOnly disabled />
            </label>
            <label className="field">
              <span>عنوان العقد *</span>
              <input value={form.title} onChange={(e) => setF("title", e.target.value)} required />
            </label>
            <label className="field">
              <span>قيمة العقد</span>
              <input type="number" step="0.01" min="0" value={form.amount} onChange={(e) => setF("amount", e.target.value)} />
            </label>
            <label className="field">
              <span>نسبة محجوز الضمان %</span>
              <input type="number" step="0.01" min="0" max="100" value={form.retention_rate} onChange={(e) => setF("retention_rate", e.target.value)} />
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
              <span>الحالة *</span>
              <select value={form.status} onChange={(e) => setF("status", e.target.value)}>
                {Object.entries(CONTRACT_STATUS_AR).map(([v, l]) => (
                  <option key={v} value={v}>{l}</option>
                ))}
              </select>
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "حفظ العقد"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/contracting/contracts">رجوع للقائمة</Link>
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
          <CreateLink className="btn btn-primary" to="/contracting/contracts/new">+ عقد جديد</CreateLink>
        </div>
        <form
          className="form-grid"
          onSubmit={(e) => {
            e.preventDefault();
            void refresh();
          }}
        >
          <label className="field">
            <span>المشروع</span>
            <select value={projectFilter} onChange={(e) => setProjectFilter(e.target.value)}>
              <option value="">— كل المشاريع —</option>
              {(projects.data ?? []).map((p) => (
                <option key={p.id} value={String(p.id)}>{p.name}</option>
              ))}
            </select>
          </label>
        </form>
        {contracts.loading ? (
          <Loading />
        ) : contracts.error ? (
          <ErrorBox message={contracts.error} />
        ) : (contracts.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد عقود بعد." />
        ) : (
          <DataTable
            columns={[
                       { key: "c1", header: "الرقم", render: (c) => c.display_number ?? c.number },
                       { key: "c2", header: "العنوان", render: (c) => c.title },
                       { key: "c4", header: "القيمة", numeric: true, render: (c) => fmtMoney(c.amount) },
                       {
                key: "c6",
                header: "البداية",
                className: "nowrap",
                render: (c) => fmtDateDMY(c.start_date),
              },
                       {
                key: "c8",
                header: "الحالة",
                render: (c) => <StatusPill status={c.status} labels={CONTRACT_STATUS_AR} />,
              },
                       {
                key: "actions",
                header: "إجراءات",
                render: (c) => (
                  <RowActions
                    primary={
                      canEdit ? (
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => startEdit(c)}>
                          تعديل
                        </Button>
                      ) : null
                    }
                  >
                    {canDelete && c.status === "DRAFT" && (
                      <Button variant="outline-danger" size="sm" type="button" onClick={() => void remove(c)}>
                        حذف
                      </Button>
                    )}
                    <Button
                      variant="outline-secondary"
                      size="sm"
                      type="button"
                      onClick={() => setExpandedId(expandedId === c.id ? null : c.id)}
                    >
                      {expandedId === c.id ? "إخفاء التفاصيل" : "التفاصيل"}
                    </Button>
                  </RowActions>
                ),
              },
                     ]}
            rows={contracts.data ?? []}
        renderDetailRow={(c) =>
          expandedId === c.id ? (
          <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
            <span>المشروع: <strong>{c.project_name ?? "—"}</strong></span>
            <span>محجوز %: <strong>{<>{fmtQty(c.retention_rate ?? 0)}%</>}</strong></span>
            <span>النهاية: <strong>{fmtDateDMY(c.end_date)}</strong></span>
          </div>
          ) : null
        }
            rowKey={(c) => c.id}
  tableClassName="table--mobile-cards"
/>
        )}
      </Card>
        </>
      )}
    </div>
  );
}
