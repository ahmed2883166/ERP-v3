import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  contractingApi,
  fmtMoney,
  type ContractingContract,
} from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import {
  CONTRACT_STATUS_AR,
  StatusPill,
  today,
  useContractingLookups,
} from "./shared";
import { fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { EmptyState } from "../../components/EmptyState";
import { Button } from "../../components/Button";
import { missingReason } from "../../forms/validation";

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

  // الزرار مقفول لحد ما البيانات المطلوبة توصل.
  const createBlocker = missingReason([
    { label: "بداية العقد", ok: Boolean(form.start_date) },
    { label: "نهاية العقد", ok: Boolean(form.end_date) },
  ]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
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

      {(isNew || editing) && (canCreate || canEdit) && (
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
              <Button
                variant="primary"
                type="submit"
                disabled={saving || Boolean(createBlocker)}
                title={createBlocker ?? undefined}
              >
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
          <Link className="btn btn-primary" to="/contracting/contracts/new">+ عقد جديد</Link>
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
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th>
                  <th>العنوان</th>
                  <th>المشروع</th>
                  <th className="num">القيمة</th>
                  <th className="num">محجوز %</th>
                  <th>البداية</th>
                  <th>النهاية</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(contracts.data ?? []).map((c) => (
                  <tr key={c.id}>
                    <td>{c.display_number ?? c.number}</td>
                    <td>{c.title}</td>
                    <td>{c.project_name ?? "—"}</td>
                    <td className="num">{fmtMoney(c.amount)}</td>
                    <td>{Number(c.retention_rate ?? 0)}%</td>
                    <td className="nowrap">{fmtDateDMY(c.start_date)}</td>
                    <td className="nowrap">{fmtDateDMY(c.end_date)}</td>
                    <td><StatusPill status={c.status} labels={CONTRACT_STATUS_AR} /></td>
                    <td>
                      {canEdit && (
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => startEdit(c)}>
                          تعديل
                        </Button>
                      )}{" "}
                      {canDelete && c.status === "DRAFT" && (
                        <Button variant="outline-danger" size="sm" type="button" onClick={() => void remove(c)}>
                          حذف
                        </Button>
                      )}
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
