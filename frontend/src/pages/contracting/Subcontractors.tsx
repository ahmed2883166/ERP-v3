import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  contractingApi,
  type Subcontractor,
} from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink,
  DataTable,
} from "../../components/ui";
import { useContractingLookups, useRowFilter } from "./shared";
import { Button } from "../../components/Button";
import { RowActions } from "../../components/RowActions";
import { EmptyState } from "../../components/EmptyState";
import { ListFilters } from "../../components/ListFilters";
import { StatusBadge } from "../../components/ui";
import { SearchSelect } from "../../components/SearchSelect";

interface SubForm {
  name: string;
  supplier: string;
  phone: string;
  specialty: string;
  tax_number: string;
  is_active: boolean;
}

const EMPTY_FORM: SubForm = {
  name: "",
  supplier: "",
  phone: "",
  specialty: "",
  tax_number: "",
  is_active: true,
};

export default function SubcontractorsPage() {
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("contracting:create");
  const canEdit = hasPerm("contracting:edit");
  const canDelete = hasPerm("contracting:delete");
  const { companyId, suppliers } = useContractingLookups();
  // شاشتان: قائمة مقاولي الباطن ومسار الإنشاء (التعديل يفضل في القائمة من صف الجدول).
  const isNew = Boolean(useMatch("/contracting/subcontractors/new"));
  const navigate = useNavigate();

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState<Subcontractor | null>(null);
  const [form, setForm] = useState<SubForm>(EMPTY_FORM);

  const list = useLoad<Subcontractor[]>(
    () => contractingApi.subcontractors.list(companyId ?? 0),
    [companyId],
  );
  const { search, setSearch, filtered } = useRowFilter(list.data ?? []);

  const refresh = async () => {
    list.setData(await contractingApi.subcontractors.list(companyId ?? 0));
  };

  const setF = <K extends keyof SubForm>(key: K, value: SubForm[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const startCreate = () => {
    setEditing(null);
    setForm(EMPTY_FORM);
    setFormError(null);
  };

  const startEdit = (s: Subcontractor) => {
    setEditing(s);
    setForm({
      name: s.name,
      supplier: s.supplier ? String(s.supplier) : "",
      phone: s.phone ?? "",
      specialty: s.specialty ?? "",
      tax_number: s.tax_number ?? "",
      is_active: s.is_active ?? true,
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
        supplier: form.supplier ? Number(form.supplier) : null,
        phone: form.phone || "",
        specialty: form.specialty || "",
        tax_number: form.tax_number || "",
        is_active: form.is_active,
      };
      if (editing) await contractingApi.subcontractors.update(editing.id, body);
      else await contractingApi.subcontractors.create(body);
      setForm(EMPTY_FORM);
      setEditing(null);
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/contracting/subcontractors");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ مقاول الباطن");
    } finally {
      setSaving(false);
    }
  };

  const remove = async (s: Subcontractor) => {
    if (!window.confirm(`حذف مقاول الباطن ${s.name}؟`)) return;
    try {
      await contractingApi.subcontractors.remove(s.id);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف مقاول الباطن");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "مقاول باطن جديد" : "مقاولو الباطن"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "سجل مقاولي الباطن — التخصص والهاتف والرقم الضريبي والمورّد المرتبط"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/contracting/subcontractors">← رجوع للقائمة</Link>
        </div>
      )}

      {(isNew || editing) && (editing ? canEdit : canCreate) && (
        <Card title={editing ? `تعديل مقاول الباطن ${editing.name}` : "بيانات مقاول الباطن"}>
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>الاسم *</span>
              <input value={form.name} onChange={(e) => setF("name", e.target.value)} required />
            </label>
            <label className="field">
              <span>المورّد المرتبط</span>
              <SearchSelect
                bare
                ariaLabel="المورّد المرتبط"
                value={form.supplier}
                onChange={(v) => setF("supplier", v)}
                emptyLabel="— بدون مورّد —"
                placeholder="اكتب الاسم أو الموبايل"
                options={(suppliers.data ?? []).map((s) => ({
                  value: String(s.id),
                  label: s.name,
                  extra: [s.phone, s.tax_number].filter(Boolean).join(" "),
                }))}
              />
            </label>
            <label className="field">
              <span>الهاتف</span>
              <input value={form.phone} onChange={(e) => setF("phone", e.target.value)} />
            </label>
            <label className="field">
              <span>التخصص</span>
              <input value={form.specialty} onChange={(e) => setF("specialty", e.target.value)} />
            </label>
            <label className="field">
              <span>الرقم الضريبي</span>
              <input value={form.tax_number} onChange={(e) => setF("tax_number", e.target.value)} />
            </label>
            <label className="field checkbox-field">
              <span>نشط</span>
              <input type="checkbox" checked={form.is_active} onChange={(e) => setF("is_active", e.target.checked)} />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "حفظ مقاول الباطن"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/contracting/subcontractors">رجوع للقائمة</Link>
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
          <CreateLink className="btn btn-primary" to="/contracting/subcontractors/new">+ مقاول باطن جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث بالاسم أو التخصص أو الهاتف…"
          count={filtered.length}
          onClear={() => setSearch("")}
        />
        {list.loading ? (
          <Loading />
        ) : list.error ? (
          <ErrorBox message={list.error} />
        ) : filtered.length === 0 ? (
          <EmptyState
            title={search.trim() ? "لا نتائج مطابقة للبحث." : "لا يوجد مقاولو باطن بعد."}
          />
        ) : (
          <DataTable
            columns={[
              {
                // «المورّد» و«الهاتف» و«التخصص» و«الرقم الضريبي» نزلوا سطرًا
                // ثانويًا تحت الاسم: أربعة أعمدة كانت تخرج الجدول عند 1024.
                key: "c1",
                header: "الاسم",
                emphasis: "name",
                render: (s) => s.name,
                secondary: (s) =>
                  [
                    s.supplier_name ? `مورّد ${s.supplier_name}` : null,
                    s.phone,
                    s.specialty,
                    s.tax_number ? `ضريبي ${s.tax_number}` : null,
                  ]
                    .filter(Boolean)
                    .join(" · ") || "—",
              },
              {
                key: "c6",
                header: "نشط",
                render: (s) => (
                  <StatusBadge tone={s.is_active ? "green" : "grey"}>
                    {s.is_active ? "نشط" : "موقوف"}
                  </StatusBadge>
                ),
              },
              {
                key: "actions",
                header: "إجراءات",
                render: (s) => (
                  <RowActions
                    primary={
                      canEdit ? (
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => startEdit(s)}>
                          تعديل
                        </Button>
                      ) : null
                    }
                  >
                    {canDelete && (
                      <Button variant="outline-danger" size="sm" type="button" onClick={() => void remove(s)}>
                        حذف
                      </Button>
                    )}
                  </RowActions>
                ),
              },
            ]}
            rows={filtered}
            rowKey={(s) => s.id}
  tableClassName="table--mobile-cards"
/>
        )}
      </Card>
        </>
      )}
    </div>
  );
}
