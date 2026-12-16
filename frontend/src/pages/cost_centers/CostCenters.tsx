// مراكز التكلفة — إدارة القائمة المسطحة (كود فريد لكل شركة + اسم).
// لا بذرة افتراضية: كل شركة تعرّف مراكزها بنفسها.
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  costCentersApi,
  type CostCenter,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

export default function CostCentersPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyWide = hasPerm("core:branch_all");
  const canCreate = hasPerm("cost_centers:create") && companyWide;
  const canEdit = hasPerm("cost_centers:edit") && companyWide;
  const canDelete = hasPerm("cost_centers:delete") && companyWide;
  const companyId = companyIdOf(user);
  // ثلاث شاشات: القائمة، الإنشاء، وتعديل مركز قائم.
  const isNew = Boolean(useMatch("/cost-centers/new"));
  const editMatch = useMatch("/cost-centers/:id/edit");
  const editingId = editMatch ? Number(editMatch.params.id) : null;
  const showForm = isNew || editingId !== null;
  const navigate = useNavigate();

  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [formError, setFormError] = useState<string | null>(null);
  const [rowError, setRowError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);

  const centersQuery = () => {
    const q = new URLSearchParams();
    q.set("company", String(companyId ?? 0));
    if (debouncedSearch) q.set("search", debouncedSearch);
    return `/cost_centers/cost-centers/?${q.toString()}`;
  };

  const centers = useLoad<CostCenter[]>(
    () => apiGet<CostCenter[]>(centersQuery()),
    [companyId, debouncedSearch],
  );

  const refresh = async () => {
    centers.setData(await apiGet<CostCenter[]>(centersQuery()));
  };

  // تعبئة نموذج التعديل مرة واحدة (لا تُمسح الكتابة عند تحديث القائمة).
  const prefilledFor = useRef<number | null>(null);
  const editingCenter = (centers.data ?? []).find((c) => c.id === editingId) ?? null;
  useEffect(() => {
    if (editingId === null || !editingCenter || prefilledFor.current === editingId) return;
    prefilledFor.current = editingId;
    setCode(editingCenter.code);
    setName(editingCenter.name);
  }, [editingId, editingCenter]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId || !code.trim() || !name.trim()) return;
    setFormError(null);
    setSaving(true);
    try {
      if (editingId !== null) {
        await costCentersApi.update(editingId, { code: code.trim(), name: name.trim() });
        await refresh();
        navigate("/cost-centers");
        return;
      }
      await costCentersApi.create({
        code: code.trim(),
        name: name.trim(),
      });
      setCode("");
      setName("");
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/cost-centers");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ مركز التكلفة");
    } finally {
      setSaving(false);
    }
  };

  const toggleActive = async (c: CostCenter) => {
    setBusyId(c.id);
    setRowError(null);
    try {
      await costCentersApi.update(c.id, { is_active: !c.is_active });
      await refresh();
    } catch (err) {
      setRowError(err instanceof Error ? err.message : "تعذّر تحديث مركز التكلفة");
    } finally {
      setBusyId(null);
    }
  };

  const remove = async (c: CostCenter) => {
    // الحذف كان بضغطة واحدة: مركز مستخدم في سطور قيود لا يُسترجع رقمه.
    if (
      !window.confirm(
        `حذف مركز التكلفة «${c.name}»؟ لا يمكن التراجع — والتاريخ المحاسبي يفقد إسناده لهذا المركز.`,
      )
    )
      return;
    setBusyId(c.id);
    setRowError(null);
    try {
      await costCentersApi.remove(c.id);
      await refresh();
    } catch (err) {
      setRowError(err instanceof Error ? err.message : "تعذّر حذف مركز التكلفة");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div>
      <PageHeader
        title={editingId !== null ? "تعديل مركز تكلفة" : isNew ? "مركز تكلفة جديد" : "مراكز التكلفة"}
        subtitle={
          editingId !== null
            ? "عدّل الكود أو الاسم — الحفظ يرجع للقائمة"
            : isNew
              ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
              : "المصروف التحليلي — إسناد مصروفات القيود إلى مراكز"
        }
      />
      {showForm && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/cost-centers">← رجوع للقائمة</Link>
        </div>
      )}
      {showForm && (editingId !== null ? canEdit : canCreate) && (
        <Card title="بيانات المركز">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>الكود *</span>
                <input
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                  placeholder="مثال: CC-ADM"
                />
              </label>
              <label className="field">
                <span>الاسم *</span>
                <input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="مثال: الإدارة"
                />
              </label>
            </div>
            {formError && <ErrorBox message={formError} />}
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : editingId !== null ? "حفظ التعديل" : "إضافة"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/cost-centers">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}
      {!showForm && (
        <>
      <Card title="المراكز">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/cost-centers/new">+ مركز تكلفة جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث بالكود أو الاسم…"
          count={(centers.data ?? []).length}
          onClear={() => setSearch("")}
        />
        {centers.loading ? (
          <Loading />
        ) : centers.error ? (
          <ErrorBox message={centers.error} />
        ) : (centers.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد مراكز تكلفة بعد — أضف مراكز شركتك من الأعلى." />
        ) : (
          <>
            {rowError && <ErrorBox message={rowError} />}
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>الكود</th>
                    <th>الاسم</th>
                    <th>الحالة</th>
                    <th>إجراءات</th>
                  </tr>
                </thead>
                <tbody>
                  {(centers.data ?? []).map((c) => (
                    <tr key={c.id}>
                      <td>{c.code}</td>
                      <td>{c.name}</td>
                      <td>{c.is_active ? "نشط" : "موقوف"}</td>
                      <td>
                        {canEdit && (
                          <>
                            <Link className="btn btn-sm btn-outline-primary" to={`/cost-centers/${c.id}/edit`}>
                              تعديل
                            </Link>{" "}
                            <button
                              className="btn btn-ghost"
                              type="button"
                              disabled={busyId === c.id}
                              onClick={() => toggleActive(c)}
                            >
                              {c.is_active ? "إيقاف" : "تفعيل"}
                            </button>
                          </>
                        )}{" "}
                        {canDelete && (
                          <Button variant="danger" type="button" disabled={busyId === c.id} onClick={() => remove(c)}
                          >
                            حذف
                          </Button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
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
