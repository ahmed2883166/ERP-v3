import { useEffect, useState, type FormEvent } from "react";
import { Link, useLocation, useMatch, useNavigate } from "react-router-dom";
import {
  companyIdOf,
  fmtMoney,
  hrApi,
  type Department,
  type JobGrade,
  type JobPosition,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import {
  Card,
  CreateLink,
  ErrorBox,
  Loading,
  PageHeader,
  StatusBadge,
  type BadgeTone,
} from "../../components/ui";
import { Button } from "../../components/Button";
import { TableEmpty } from "../../components/TableEmpty";
import { ListFilters } from "../../components/ListFilters";
import { RowActions } from "../../components/RowActions";

// شاشات الهيكل التنظيمي: الإدارات، الدرجات، المسميات الوظيفية.
// كل واحدة بنمط واحد: قائمة + شاشة إنشاء/تعديل مستقلة، وبعد الحفظ رجوع
// للقائمة مع رسالة نجاح.

type Flash = { flash?: string };

/** شارة الحالة: نشط أخضر، موقوف رمادي — نفس دلالات باقي قوائم البرنامج. */
const ACTIVE_TONE: BadgeTone = "green";
const INACTIVE_TONE: BadgeTone = "grey";
const STATUS_OPTIONS = [
  { value: "active", label: "نشطة" },
  { value: "inactive", label: "موقوفة" },
];

/** فلترة القائمة على العميل: بحث بالكود/الاسم + شيبس الحالة. */
function filterRows<T extends { code: string; name_ar: string; is_active?: boolean }>(
  rows: T[],
  search: string,
  status: string,
): T[] {
  return rows.filter((row) => {
    if (status === "active" && row.is_active === false) return false;
    if (status === "inactive" && row.is_active !== false) return false;
    const needle = search.trim();
    return !needle || row.code.includes(needle) || row.name_ar.includes(needle);
  });
}

function useFlash() {
  const location = useLocation();
  const state = location.state as Flash | null;
  return state?.flash ?? null;
}

function FlashBox({ text }: { text: string | null }) {
  if (!text) return null;
  return <div className="alert alert-success">{text}</div>;
}

/* ------------------------------- الإدارات ------------------------------- */

export function DepartmentsPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const navigate = useNavigate();
  const flash = useFlash();
  const isNew = Boolean(useMatch("/hr/departments/new"));
  const editMatch = useMatch("/hr/departments/:id/edit");
  const editId = editMatch ? Number(editMatch.params.id) : null;

  const [rows, setRows] = useState<Department[]>([]);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const filtered = filterRows(rows, search, statusFilter);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [code, setCode] = useState("");
  const [nameAr, setNameAr] = useState("");
  const [isActive, setIsActive] = useState(true);

  const isForm = isNew || editId !== null;
  const { hasPerm } = usePermissions();
  const canEdit = hasPerm("hr:edit");
  const canSave = editId !== null ? canEdit : hasPerm("hr:create");

  const load = async () => {
    setLoading(true);
    try {
      setRows(await hrApi.departments.list(companyId ?? 0));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تحميل الإدارات");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [companyId]);

  useEffect(() => {
    if (editId === null) {
      setCode("");
      setNameAr("");
      setIsActive(true);
      return;
    }
    const row = rows.find((r) => r.id === editId);
    if (row) {
      setCode(row.code);
      setNameAr(row.name_ar);
      setIsActive(row.is_active ?? true);
    }
  }, [editId, rows]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canSave) return;
    setSaving(true);
    setError(null);
    try {
      const body = { code, name_ar: nameAr, is_active: isActive };
      if (editId !== null) await hrApi.departments.update(editId, body);
      else await hrApi.departments.create(body);
      await load();
      navigate("/hr/departments", {
        state: { flash: editId !== null ? "تم حفظ تعديل الإدارة." : "أُضيفت الإدارة." },
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حفظ الإدارة");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader
        title={isForm ? (editId !== null ? "تعديل إدارة" : "إدارة جديدة") : "الإدارات"}
        subtitle={
          isForm
            ? "الكود والاسم — الحفظ يرجع للقائمة"
            : "الإدارات التنظيمية التي يُنسب إليها الموظفون والمسميات الوظيفية"
        }
      />
      <ErrorBox message={error} />

      {isForm ? (
        <Card title="بيانات الإدارة">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>كود الإدارة *</span>
              <input value={code} onChange={(e) => setCode(e.target.value)} required />
            </label>
            <label className="field">
              <span>اسم الإدارة *</span>
              <input value={nameAr} onChange={(e) => setNameAr(e.target.value)} required />
            </label>
            <label className="field">
              <span>نشطة</span>
              <select value={isActive ? "1" : "0"} onChange={(e) => setIsActive(e.target.value === "1")}>
                <option value="1">نعم</option>
                <option value="0">لا</option>
              </select>
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={!canSave || saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/hr/departments">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      ) : (
        <Card title="قائمة الإدارات">
          <div style={{ marginBottom: "0.75rem" }}>
            <CreateLink className="btn btn-primary" to="/hr/departments/new">+ إدارة جديدة</CreateLink>
          </div>
          <FlashBox text={flash} />
          <ListFilters
            search={search}
            onSearchChange={setSearch}
            searchPlaceholder="ابحث بالكود أو اسم الإدارة…"
            statusOptions={STATUS_OPTIONS}
            status={statusFilter}
            onStatusChange={setStatusFilter}
            count={filtered.length}
            onClear={() => {
              setSearch("");
              setStatusFilter("");
            }}
          />
          {loading ? (
            <Loading />
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>الكود</th>
                    <th>الاسم</th>
                    <th>الحالة</th>
                    {canEdit && <th>إجراءات</th>}
                  </tr>
                </thead>
                <tbody>
                  {filtered.length === 0 && (
                    <TableEmpty colSpan={canEdit ? 4 : 3} text="لا توجد إدارات بعد." />
                  )}
                  {filtered.map((row) => (
                    <tr key={row.id}>
                      <td>{row.code}</td>
                      <td>{row.name_ar}</td>
                      <td>
                        <StatusBadge tone={row.is_active === false ? INACTIVE_TONE : ACTIVE_TONE} dot>
                          {row.is_active === false ? "موقوفة" : "نشطة"}
                        </StatusBadge>
                      </td>
                      {canEdit && (
                        <td className="row-actions">
                          <RowActions
                            primary={
                              <Link className="btn btn-sm btn-outline-secondary" to={`/hr/departments/${row.id}/edit`}>
                                تعديل
                              </Link>
                            }
                          />
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}
    </div>
  );
}

/* -------------------------------- الدرجات -------------------------------- */

export function JobGradesPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const navigate = useNavigate();
  const flash = useFlash();
  const isNew = Boolean(useMatch("/hr/job-grades/new"));
  const editMatch = useMatch("/hr/job-grades/:id/edit");
  const editId = editMatch ? Number(editMatch.params.id) : null;

  const [rows, setRows] = useState<JobGrade[]>([]);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const filtered = filterRows(rows, search, statusFilter);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [code, setCode] = useState("");
  const [nameAr, setNameAr] = useState("");
  const [minSalary, setMinSalary] = useState("");
  const [maxSalary, setMaxSalary] = useState("");
  const [isActive, setIsActive] = useState(true);

  const isForm = isNew || editId !== null;
  const { hasPerm } = usePermissions();
  const companyWide = hasPerm("core:branch_all");
  const canEdit = hasPerm("hr:edit") && companyWide;
  const canSave = editId !== null ? canEdit : hasPerm("hr:create") && companyWide;

  const load = async () => {
    setLoading(true);
    try {
      setRows(await hrApi.jobGrades.list(companyId ?? 0));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تحميل الدرجات");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [companyId]);

  useEffect(() => {
    if (editId === null) {
      setCode("");
      setNameAr("");
      setMinSalary("");
      setMaxSalary("");
      setIsActive(true);
      return;
    }
    const row = rows.find((r) => r.id === editId);
    if (row) {
      setCode(row.code);
      setNameAr(row.name_ar);
      setMinSalary(row.min_salary ? String(row.min_salary) : "");
      setMaxSalary(row.max_salary ? String(row.max_salary) : "");
      setIsActive(row.is_active ?? true);
    }
  }, [editId, rows]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canSave) return;
    setSaving(true);
    setError(null);
    try {
      const body = {
        code,
        name_ar: nameAr,
        min_salary: minSalary ? Number(minSalary) : null,
        max_salary: maxSalary ? Number(maxSalary) : null,
        is_active: isActive,
      };
      if (editId !== null) await hrApi.jobGrades.update(editId, body);
      else await hrApi.jobGrades.create(body);
      await load();
      navigate("/hr/job-grades", {
        state: { flash: editId !== null ? "تم حفظ تعديل الدرجة." : "أُضيفت الدرجة." },
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حفظ الدرجة");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader
        title={isForm ? (editId !== null ? "تعديل درجة وظيفية" : "درجة وظيفية جديدة") : "الدرجات الوظيفية"}
        subtitle={
          isForm
            ? "الكود والاسم ونطاق الراتب — الحفظ يرجع للقائمة"
            : "درجات السلم الوظيفي ونطاق الراتب لكل درجة"
        }
      />
      <ErrorBox message={error} />

      {isForm ? (
        <Card title="بيانات الدرجة">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>كود الدرجة *</span>
              <input value={code} onChange={(e) => setCode(e.target.value)} required />
            </label>
            <label className="field">
              <span>اسم الدرجة *</span>
              <input value={nameAr} onChange={(e) => setNameAr(e.target.value)} required />
            </label>
            <label className="field">
              <span>أقل راتب</span>
              <input type="number" min="0" step="0.01" value={minSalary} onChange={(e) => setMinSalary(e.target.value)} />
            </label>
            <label className="field">
              <span>أعلى راتب</span>
              <input type="number" min="0" step="0.01" value={maxSalary} onChange={(e) => setMaxSalary(e.target.value)} />
            </label>
            <label className="field">
              <span>نشطة</span>
              <select value={isActive ? "1" : "0"} onChange={(e) => setIsActive(e.target.value === "1")}>
                <option value="1">نعم</option>
                <option value="0">لا</option>
              </select>
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={!canSave || saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/hr/job-grades">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      ) : (
        <Card title="قائمة الدرجات">
          <div style={{ marginBottom: "0.75rem" }}>
            <CreateLink className="btn btn-primary" to="/hr/job-grades/new">+ درجة جديدة</CreateLink>
          </div>
          <FlashBox text={flash} />
          <ListFilters
            search={search}
            onSearchChange={setSearch}
            searchPlaceholder="ابحث بالكود أو اسم الدرجة…"
            statusOptions={STATUS_OPTIONS}
            status={statusFilter}
            onStatusChange={setStatusFilter}
            count={filtered.length}
            onClear={() => {
              setSearch("");
              setStatusFilter("");
            }}
          />
          {loading ? (
            <Loading />
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>الكود</th>
                    <th>الاسم</th>
                    <th className="num">أقل راتب</th>
                    <th className="num">أعلى راتب</th>
                    <th>الحالة</th>
                    {canEdit && <th>إجراءات</th>}
                  </tr>
                </thead>
                <tbody>
                  {filtered.length === 0 && (
                    <TableEmpty colSpan={canEdit ? 6 : 5} text="لا توجد درجات بعد." />
                  )}
                  {filtered.map((row) => (
                    <tr key={row.id}>
                      <td>{row.code}</td>
                      <td>{row.name_ar}</td>
                      <td className="num">{row.min_salary ? fmtMoney(row.min_salary) : "—"}</td>
                      <td className="num">{row.max_salary ? fmtMoney(row.max_salary) : "—"}</td>
                      <td>
                        <StatusBadge tone={row.is_active === false ? INACTIVE_TONE : ACTIVE_TONE} dot>
                          {row.is_active === false ? "موقوفة" : "نشطة"}
                        </StatusBadge>
                      </td>
                      {canEdit && (
                        <td className="row-actions">
                          <RowActions
                            primary={
                              <Link className="btn btn-sm btn-outline-secondary" to={`/hr/job-grades/${row.id}/edit`}>
                                تعديل
                              </Link>
                            }
                          />
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}
    </div>
  );
}

/* --------------------------- المسميات الوظيفية --------------------------- */

export function JobPositionsPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const navigate = useNavigate();
  const flash = useFlash();
  const isNew = Boolean(useMatch("/hr/job-positions/new"));
  const editMatch = useMatch("/hr/job-positions/:id/edit");
  const editId = editMatch ? Number(editMatch.params.id) : null;

  const [rows, setRows] = useState<JobPosition[]>([]);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const filtered = filterRows(rows, search, statusFilter);
  const [departments, setDepartments] = useState<Department[]>([]);
  const [grades, setGrades] = useState<JobGrade[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [code, setCode] = useState("");
  const [nameAr, setNameAr] = useState("");
  const [dept, setDept] = useState("");
  const [grade, setGrade] = useState("");
  const [isActive, setIsActive] = useState(true);

  const isForm = isNew || editId !== null;
  const { hasPerm } = usePermissions();
  const companyWide = hasPerm("core:branch_all");
  const canEdit = hasPerm("hr:edit") && companyWide;
  const canSave = editId !== null ? canEdit : hasPerm("hr:create") && companyWide;

  const load = async () => {
    setLoading(true);
    try {
      const [pos, deps, grs] = await Promise.all([
        hrApi.jobPositions.list(companyId ?? 0),
        hrApi.departments.list(companyId ?? 0),
        hrApi.jobGrades.list(companyId ?? 0),
      ]);
      setRows(pos);
      setDepartments(deps);
      setGrades(grs);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تحميل المسميات الوظيفية");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [companyId]);

  useEffect(() => {
    if (editId === null) {
      setCode("");
      setNameAr("");
      setDept("");
      setGrade("");
      setIsActive(true);
      return;
    }
    const row = rows.find((r) => r.id === editId);
    if (row) {
      setCode(row.code);
      setNameAr(row.name_ar);
      setDept(row.department ? String(row.department) : "");
      setGrade(row.grade ? String(row.grade) : "");
      setIsActive(row.is_active ?? true);
    }
  }, [editId, rows]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canSave) return;
    setSaving(true);
    setError(null);
    try {
      const body = {
        code,
        name_ar: nameAr,
        department: dept ? Number(dept) : null,
        grade: grade ? Number(grade) : null,
        is_active: isActive,
      };
      if (editId !== null) await hrApi.jobPositions.update(editId, body);
      else await hrApi.jobPositions.create(body);
      await load();
      navigate("/hr/job-positions", {
        state: { flash: editId !== null ? "تم حفظ تعديل المسمى." : "أُضيف المسمى الوظيفي." },
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حفظ المسمى الوظيفي");
    } finally {
      setSaving(false);
    }
  };

  const deptName = (id?: number | null) =>
    departments.find((d) => d.id === id)?.name_ar ?? "—";
  const gradeName = (id?: number | null) =>
    grades.find((g) => g.id === id)?.name_ar ?? "—";

  return (
    <div>
      <PageHeader
        title={isForm ? (editId !== null ? "تعديل مسمى وظيفي" : "مسمى وظيفي جديد") : "المسميات الوظيفية"}
        subtitle={
          isForm
            ? "الكود والاسم والإدارة والدرجة — الحفظ يرجع للقائمة"
            : "المسميات الوظيفية وربطها بالإدارات والدرجات"
        }
      />
      <ErrorBox message={error} />

      {isForm ? (
        <Card title="بيانات المسمى">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>كود المسمى *</span>
              <input value={code} onChange={(e) => setCode(e.target.value)} required />
            </label>
            <label className="field">
              <span>اسم المسمى *</span>
              <input value={nameAr} onChange={(e) => setNameAr(e.target.value)} required />
            </label>
            <label className="field">
              <span>الإدارة</span>
              <select value={dept} onChange={(e) => setDept(e.target.value)}>
                <option value="">بدون إدارة</option>
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>{d.name_ar}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>الدرجة</span>
              <select value={grade} onChange={(e) => setGrade(e.target.value)}>
                <option value="">بدون درجة</option>
                {grades.map((g) => (
                  <option key={g.id} value={g.id}>{g.name_ar}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>نشط</span>
              <select value={isActive ? "1" : "0"} onChange={(e) => setIsActive(e.target.value === "1")}>
                <option value="1">نعم</option>
                <option value="0">لا</option>
              </select>
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={!canSave || saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/hr/job-positions">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      ) : (
        <Card title="قائمة المسميات">
          <div style={{ marginBottom: "0.75rem" }}>
            <CreateLink className="btn btn-primary" to="/hr/job-positions/new">+ مسمى جديد</CreateLink>
          </div>
          <FlashBox text={flash} />
          <ListFilters
            search={search}
            onSearchChange={setSearch}
            searchPlaceholder="ابحث بالكود أو المسمى…"
            statusOptions={STATUS_OPTIONS}
            status={statusFilter}
            onStatusChange={setStatusFilter}
            count={filtered.length}
            onClear={() => {
              setSearch("");
              setStatusFilter("");
            }}
          />
          {loading ? (
            <Loading />
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>الكود</th>
                    <th>المسمى</th>
                    <th>الإدارة</th>
                    <th>الدرجة</th>
                    <th>الحالة</th>
                    {canEdit && <th>إجراءات</th>}
                  </tr>
                </thead>
                <tbody>
                  {filtered.length === 0 && (
                    <TableEmpty colSpan={canEdit ? 6 : 5} text="لا توجد مسميات بعد." />
                  )}
                  {filtered.map((row) => (
                    <tr key={row.id}>
                      <td>{row.code}</td>
                      <td>{row.name_ar}</td>
                      <td>{deptName(row.department)}</td>
                      <td>{gradeName(row.grade)}</td>
                      <td>
                        <StatusBadge tone={row.is_active === false ? INACTIVE_TONE : ACTIVE_TONE} dot>
                          {row.is_active === false ? "موقوف" : "نشط"}
                        </StatusBadge>
                      </td>
                      {canEdit && (
                        <td className="row-actions">
                          <RowActions
                            primary={
                              <Link className="btn btn-sm btn-outline-secondary" to={`/hr/job-positions/${row.id}/edit`}>
                                تعديل
                              </Link>
                            }
                          />
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}
    </div>
  );
}
