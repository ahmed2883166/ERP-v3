// مراكز التكلفة — إدارة القائمة المسطحة (كود فريد لكل شركة + اسم).
// لا بذرة افتراضية: كل شركة تعرّف مراكزها بنفسها.
import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  costCentersApi,
  type CostCenter,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import { EmptyState } from "../../components/EmptyState";
import { Button } from "../../components/Button";
import { firstError, missingReason, requiredText } from "../../forms/validation";

export default function CostCentersPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("cost_centers:create");
  const canEdit = hasPerm("cost_centers:edit");
  const canDelete = hasPerm("cost_centers:delete");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/cost-centers/new"));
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

  // الزرار مقفول لحد ما البيانات المطلوبة توصل — وبيقول الناقص بدل ما يدوس ويطلع خطأ.
  const createBlocker = missingReason([
    { label: "كود المركز", ok: code.trim() !== "" },
    { label: "اسم المركز", ok: name.trim() !== "" },
  ]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const invalid = firstError(
      requiredText(code, "كود المركز"),
      requiredText(name, "اسم المركز"),
    );
    if (invalid) {
      setFormError(invalid);
      return;
    }
    setFormError(null);
    setSaving(true);
    try {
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
        title={isNew ? "مركز تكلفة جديد" : "مراكز التكلفة"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "المصروف التحليلي — إسناد مصروفات القيود إلى مراكز"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/cost-centers">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && canCreate && (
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
              <Button
                variant="primary"
                type="submit"
                disabled={saving || Boolean(createBlocker)}
                title={createBlocker ?? undefined}
              >
                {saving ? "جارٍ الحفظ…" : "إضافة"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/cost-centers">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}
      {!isNew && (
        <>
      <Card title="المراكز">
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-primary" to="/cost-centers/new">+ مركز تكلفة جديد</Link>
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
                          <Button plain className="btn btn-ghost"
                            type="button"
                            disabled={busyId === c.id}
                            onClick={() => toggleActive(c)}
                          >
                            {c.is_active ? "إيقاف" : "تفعيل"}
                          </Button>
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
