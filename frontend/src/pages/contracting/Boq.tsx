import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  contractingApi,
  fmtMoney,
  type BoqItem,
} from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { useContractingLookups, useRowFilter } from "./shared";
import { Button } from "../../components/Button";
import { RowActions } from "../../components/RowActions";
import { EmptyState } from "../../components/EmptyState";
import { ListFilters } from "../../components/ListFilters";

interface BoqForm {
  code: string;
  description: string;
  unit: string;
  quantity: string;
  unit_price: string;
}

const EMPTY_FORM: BoqForm = {
  code: "",
  description: "",
  unit: "م",
  quantity: "",
  unit_price: "",
};

export default function BoqPage() {
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("contracting:create");
  const canEdit = hasPerm("contracting:edit");
  const canDelete = hasPerm("contracting:delete");
  const { companyId, projects } = useContractingLookups();
  // شاشتان: قائمة البنود ومسار الإنشاء (التعديل يفضل في القائمة من صف الجدول).
  const isNew = Boolean(useMatch("/contracting/boq/new"));
  const navigate = useNavigate();

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState<BoqItem | null>(null);
  const [form, setForm] = useState<BoqForm>(EMPTY_FORM);
  const [projectId, setProjectId] = useState("");

  const items = useLoad<BoqItem[]>(
    () =>
      contractingApi.boqItems.list(companyId ?? 0, {
        project: projectId ? Number(projectId) : undefined,
      }),
    [companyId, projectId],
  );
  const { search, setSearch, filtered } = useRowFilter(items.data ?? []);

  const refresh = async () => {
    items.setData(
      await contractingApi.boqItems.list(companyId ?? 0, {
        project: projectId ? Number(projectId) : undefined,
      }),
    );
  };

  const projectTotal = (items.data ?? []).reduce(
    (s, it) => s + Number(it.quantity ?? 0) * Number(it.unit_price ?? 0),
    0,
  );

  const setF = <K extends keyof BoqForm>(key: K, value: BoqForm[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const startCreate = () => {
    setEditing(null);
    setForm(EMPTY_FORM);
    setFormError(null);
  };

  const startEdit = (it: BoqItem) => {
    setEditing(it);
    setForm({
      code: it.code,
      description: it.description,
      unit: it.unit,
      quantity: String(it.quantity ?? 0),
      unit_price: String(it.unit_price ?? 0),
    });
    setFormError(null);
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (editing ? !canEdit : !canCreate) return;
    if (!companyId || !projectId) return;
    setFormError(null);
    setSaving(true);
    try {
      const body = {
        project: Number(projectId),
        code: form.code,
        description: form.description,
        unit: form.unit || "م",
        quantity: Number(form.quantity || 0),
        unit_price: Number(form.unit_price || 0),
      };
      if (editing) await contractingApi.boqItems.update(editing.id, body);
      else await contractingApi.boqItems.create(body);
      setForm(EMPTY_FORM);
      setEditing(null);
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/contracting/boq");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ البند");
    } finally {
      setSaving(false);
    }
  };

  const remove = async (it: BoqItem) => {
    if (!window.confirm(`حذف البند ${it.code} — ${it.description}؟`)) return;
    try {
      await contractingApi.boqItems.remove(it.id);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف البند");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "بند مقايسة جديد" : "بنود المقايسة (BOQ)"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "بنود مقايسة كل مشروع — الكميات والأسعار والإجمالي"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/contracting/boq">← رجوع للقائمة</Link>
        </div>
      )}

      <Card title="اختر المشروع">
        <form className="form-grid" onSubmit={(e) => e.preventDefault()}>
          <label className="field">
            <span>المشروع *</span>
            <select value={projectId} onChange={(e) => setProjectId(e.target.value)}>
              <option value="">— اختر المشروع —</option>
              {(projects.data ?? []).map((p) => (
                <option key={p.id} value={String(p.id)}>{p.name}</option>
              ))}
            </select>
          </label>
        </form>
        {projectId ? (
          <p className="muted">
            إجمالي المقايسة: <strong>{fmtMoney(projectTotal)}</strong>
          </p>
        ) : (
          isNew && <p className="muted">اختر المشروع أولًا لإدخال بند مقايسة.</p>
        )}
      </Card>

      {projectId && (isNew || editing) && (editing ? canEdit : canCreate) && (
        <Card title={editing ? `تعديل البند ${editing.code}` : "بيانات البند"}>
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>كود البند *</span>
              <input value={form.code} onChange={(e) => setF("code", e.target.value)} required />
            </label>
            <label className="field">
              <span>البيان *</span>
              <input value={form.description} onChange={(e) => setF("description", e.target.value)} required />
            </label>
            <label className="field">
              <span>الوحدة</span>
              <input value={form.unit} onChange={(e) => setF("unit", e.target.value)} />
            </label>
            <label className="field">
              <span>الكمية</span>
              <input type="number" step="0.001" min="0" value={form.quantity} onChange={(e) => setF("quantity", e.target.value)} />
            </label>
            <label className="field">
              <span>سعر الوحدة</span>
              <input type="number" step="0.01" min="0" value={form.unit_price} onChange={(e) => setF("unit_price", e.target.value)} />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "حفظ البند"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/contracting/boq">رجوع للقائمة</Link>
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
          <CreateLink className="btn btn-primary" to="/contracting/boq/new">+ بند مقايسة جديد</CreateLink>
        </div>
        {!projectId ? (
          <p className="muted">اختر مشروعًا أولًا لعرض بنود مقايسته.</p>
        ) : items.loading ? (
          <Loading />
        ) : items.error ? (
          <ErrorBox message={items.error} />
        ) : filtered.length === 0 && search.trim() ? (
          <EmptyState title="لا نتائج مطابقة للبحث." />
        ) : (items.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد بنود مقايسة لهذا المشروع بعد." />
        ) : (
          <>
          <ListFilters
            search={search}
            onSearchChange={setSearch}
            searchPlaceholder="ابحث بوصف البند…"
            count={filtered.length}
            onClear={() => setSearch("")}
          />
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الكود</th>
                  <th>البيان</th>
                  <th>الوحدة</th>
                  <th className="num">الكمية</th>
                  <th className="num">سعر الوحدة</th>
                  <th className="num">الإجمالي</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((it) => (
                  <tr key={it.id}>
                    <td>{it.code}</td>
                    <td>{it.description}</td>
                    <td>{it.unit}</td>
                    <td>{Number(it.quantity ?? 0)}</td>
                    <td className="num">{fmtMoney(it.unit_price)}</td>
                    <td className="num">{fmtMoney(it.total ?? Number(it.quantity ?? 0) * Number(it.unit_price ?? 0))}</td>
                    <td className="row-actions">
                      <RowActions
                        primary={
                          canEdit ? (
                            <Button variant="outline-secondary" size="sm" type="button" onClick={() => startEdit(it)}>
                              تعديل
                            </Button>
                          ) : null
                        }
                      >
                        {canDelete && (
                          <Button variant="outline-danger" size="sm" type="button" onClick={() => void remove(it)}>
                            حذف
                          </Button>
                        )}
                      </RowActions>
                    </td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr>
                  <td colSpan={5}><strong>إجمالي المقايسة</strong></td>
                  <td className="num"><strong>{fmtMoney(projectTotal)}</strong></td>
                  <td />
                </tr>
              </tfoot>
            </table>
          </div>
          </>
        )}
      </Card>
        </>
      )}
    </div>
  );
}
