import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  companyIdOf,
  hrApi,
  type AttendanceRecord,
  type Employee,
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
  useLoad,
  type BadgeTone,
  DataTable,
} from "../../components/ui";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { ListFilters } from "../../components/ListFilters";
import { RowActions } from "../../components/RowActions";
import { labelOfStatus } from "../../labels";

// ملاحظة: حالات الحضور في النظام هي حضور / غياب / إجازة / إجازة بدون راتب /
// عطلة — ولا توجد حالة «متأخر» مستقلة؛ التأخير يُسجَّل في «دقائق التأخير».
const STATUS_LABELS: Record<string, string> = {
  present: "حضور",
  absent: "غياب",
  leave: "إجازة",
  unpaid_leave: "إجازة بدون راتب",
  holiday: "عطلة",
};

/** شيبس فلتر الحالة — نفس تسميات الجدول حتى لا يختلف المصطلح. */
const STATUS_OPTIONS = [
  { value: "present", label: "حضور" },
  { value: "absent", label: "غياب" },
  { value: "leave", label: "إجازة" },
  { value: "unpaid_leave", label: "إجازة بدون راتب" },
  { value: "holiday", label: "عطلة" },
];

/** لون شارة كل حالة بنفس دلالات البرنامج: أخضر حاضر، أحمر غائب، كهرماني إجازة. */
const STATUS_TONE: Record<string, BadgeTone> = {
  present: "green",
  absent: "red",
  leave: "amber",
  unpaid_leave: "grey",
  holiday: "blue",
};

/** ساعات/دقائق: 8 تظهر 8 و7.5 تظهر 7.5 — بلا كسور زائدة وبأرقام لاتينية (معيار §4). */
function fmtHours(value: number | null | undefined): string {
  if (value == null || Number.isNaN(Number(value))) return "0";
  return Number(value).toLocaleString("en-US", { maximumFractionDigits: 2 });
}


function today(): string {
  return todayISO();
}

export default function AttendancePage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  // صف التفاصيل عند الطلب: صف واحد مفتوح في كل مرة.
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const canCreate = hasPerm("hr:create");
  const canDelete = hasPerm("hr:delete");
  const canEdit = hasPerm("hr:edit");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/hr/attendance/new"));
  const navigate = useNavigate();

  const [filterEmployee, setFilterEmployee] = useState("");
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // تعديل سجل حضور قائم: كانت الشاشة تعرض وتنشئ وتحذف فقط.
  const [editingId, setEditingId] = useState<number | null>(null);

  const [employee, setEmployee] = useState("");
  const [workDate, setWorkDate] = useState(today());
  const [status, setStatus] = useState("present");
  const [workedHours, setWorkedHours] = useState("8");
  const [overtimeHours, setOvertimeHours] = useState("0");
  const [fridayWorked, setFridayWorked] = useState(false);
  const [lateMinutes, setLateMinutes] = useState("0");
  const [notes, setNotes] = useState("");

  const employees = useLoad<Employee[]>(
    () => hrApi.employees.list(companyId ?? 0),
    [companyId],
  );
  const records = useLoad<AttendanceRecord[]>(
    () =>
      hrApi.attendance.list({
        employee: filterEmployee || undefined,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
      }),
    [filterEmployee, dateFrom, dateTo],
  );

  const refresh = async () => {
    records.setData(
      await hrApi.attendance.list({
        employee: filterEmployee || undefined,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
      }),
    );
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    setSaving(true);
    try {
      const body = {
        employee: Number(employee),
        work_date: workDate,
        status,
        worked_hours: Number(workedHours || 0),
        overtime_hours: Number(overtimeHours || 0),
        friday_worked: fridayWorked,
        late_minutes: Number(lateMinutes || 0),
        notes: notes || "",
      };
      if (editingId) await hrApi.attendance.update(editingId, body);
      else await hrApi.attendance.create({
        employee: Number(employee),
        work_date: workDate,
        status,
        worked_hours: Number(workedHours || 0),
        overtime_hours: Number(overtimeHours || 0),
        friday_worked: fridayWorked,
        late_minutes: Number(lateMinutes || 0),
        notes: notes || "",
      });
      setNotes("");
      setEditingId(null);
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/hr/attendance");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الحضور");
    } finally {
      setSaving(false);
    }
  };

  const remove = async (rec: AttendanceRecord) => {
    if (!window.confirm(`حذف سجل حضور ${rec.employee_name ?? rec.employee} بتاريخ ${fmtDateDMY(rec.work_date)}؟`)) return;
    try {
      await hrApi.attendance.remove(rec.id);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف السجل");
    }
  };

  // الفلاتر النصية والحالة على العميل: الخادم يفلتر بالموظف والفترة فقط،
  // والبحث بالاسم والحالة لا يحتاج رحلة أخرى (القائمة صغيرة).
  const rows = (records.data ?? []).filter((r) => {
    if (statusFilter && r.status !== statusFilter) return false;
    const needle = search.trim();
    if (!needle) return true;
    return (r.employee_name ?? "").includes(needle) || String(r.employee).includes(needle);
  });

  const startEdit = (r: AttendanceRecord) => {
    setEditingId(r.id);
    setEmployee(String(r.employee));
    setWorkDate(r.work_date);
    setStatus(r.status);
    setWorkedHours(String(r.worked_hours ?? 0));
    setOvertimeHours(String(r.overtime_hours ?? 0));
    setFridayWorked(Boolean(r.friday_worked));
    setLateMinutes(String(r.late_minutes ?? 0));
    setNotes(r.notes ?? "");
    // من ٢٨/١٢ المستند ما بيمررش (body { overflow:hidden }) والشاشة
    // الداخلية `.main` هي الممرِّرة، فـwindow.scrollTo ما بقاش له أثر
    // والنموذج كان يفتح تحت مكانه. نمرّر الحاوية نفسها.
    document.querySelector<HTMLElement>(".main")?.scrollTo({ top: 0, behavior: "smooth" });
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "تسجيل حضور جديد" : "الحضور"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "تسجيل حضور الموظفين ومتابعته حسب الفترة"}
      />
      <p className="muted small">
        لا يمكن تعديل أو حذف الحضور بعد ترحيل أو صرف مرتبات الفترة — راجع
        خدمة التصحيح الموثق في تلك الحالة.
      </p>

      {(isNew ? canCreate : editingId !== null && canEdit) && (
        <Card title={editingId ? "تعديل سجل الحضور" : "بيانات الحضور"}>
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>الموظف *</span>
              <select value={employee} onChange={(e) => setEmployee(e.target.value)} required>
                <option value="">— اختر الموظف —</option>
                {(employees.data ?? []).map((emp) => (
                  <option key={emp.id} value={String(emp.id)}>
                    {emp.code} — {emp.full_name_ar}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>التاريخ *</span>
              <DateInput value={workDate} onChange={(v) => setWorkDate(v)} required />
            </label>
            <label className="field">
              <span>الحالة *</span>
              <select value={status} onChange={(e) => setStatus(e.target.value)}>
                {Object.entries(STATUS_LABELS).map(([v, l]) => (
                  <option key={v} value={v}>{l}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>ساعات العمل</span>
              <input type="number" step="0.01" min="0" value={workedHours} onChange={(e) => setWorkedHours(e.target.value)} />
            </label>
            <label className="field">
              <span>ساعات إضافية</span>
              <input type="number" step="0.01" min="0" value={overtimeHours} onChange={(e) => setOvertimeHours(e.target.value)} />
            </label>
            <label className="field">
              <span>دقائق التأخير</span>
              <input type="number" min="0" value={lateMinutes} onChange={(e) => setLateMinutes(e.target.value)} />
            </label>
            <label className="field checkbox-field">
              <span>عمل يوم الجمعة</span>
              <input type="checkbox" checked={fridayWorked} onChange={(e) => setFridayWorked(e.target.checked)} />
            </label>
            <label className="field">
              <span>ملاحظات</span>
              <input value={notes} onChange={(e) => setNotes(e.target.value)} />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : editingId ? "حفظ التعديل" : "حفظ الحضور"}
              </Button>
              {editingId !== null && (
                <Button variant="outline-secondary" type="button" onClick={() => setEditingId(null)}
                >
                  إلغاء التعديل
                </Button>
              )}
              <Link className="btn btn-outline-secondary" to="/hr/attendance">رجوع للقائمة</Link>
            </div>
          </form>
          <ErrorBox message={formError} />
        </Card>
      )}

      {!isNew && (
        <>
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/hr/attendance/new">+ جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث باسم الموظف…"
          statusOptions={STATUS_OPTIONS}
          status={statusFilter}
          onStatusChange={setStatusFilter}
          showDates
          dateFrom={dateFrom}
          dateTo={dateTo}
          onDateFromChange={setDateFrom}
          onDateToChange={setDateTo}
          count={rows.length}
          onClear={() => {
            setSearch("");
            setStatusFilter("");
            setFilterEmployee("");
            setDateFrom("");
            setDateTo("");
          }}
          extra={
            <select
              aria-label="فلتر الموظف"
              value={filterEmployee}
              onChange={(e) => setFilterEmployee(e.target.value)}
              style={{ maxWidth: "14rem" }}
            >
              <option value="">كل الموظفين</option>
              {(employees.data ?? []).map((emp) => (
                <option key={emp.id} value={String(emp.id)}>
                  {emp.code} — {emp.full_name_ar}
                </option>
              ))}
            </select>
          }
        />
        {records.loading ? (
          <Loading />
        ) : records.error ? (
          <ErrorBox message={records.error} />
        ) : (records.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد سجلات حضور بعد." />
        ) : (
          <DataTable
            columns={[
                       { key: "c1", header: "التاريخ", className: "nowrap", render: (r) => fmtDateDMY(r.work_date) },
                       { key: "c2", header: "الموظف", render: (r) => r.employee_name ?? r.employee },
                       {
                key: "c3",
                header: "الحالة",
                render: (r) => (
                  <StatusBadge tone={STATUS_TONE[r.status] ?? "grey"} dot>
                    {labelOfStatus(STATUS_LABELS, r.status)}
                  </StatusBadge>
                ),
              },
                       { key: "c4", header: "ساعات العمل", numeric: true, render: (r) => fmtHours(r.worked_hours) },
                       { key: "c5", header: "إضافي", numeric: true, render: (r) => fmtHours(r.overtime_hours) },
                       {
                key: "actions",
                header: "إجراءات",
                render: (r) => (
                  <RowActions
                    primary={
                      canEdit ? (
                        <Button
                          variant="outline-secondary"
                          size="sm"
                          type="button"
                          onClick={() => startEdit(r)}
                        >
                          تعديل
                        </Button>
                      ) : undefined
                    }
                  >
                    {canDelete && (
                      <Button variant="outline-danger" size="sm" type="button" onClick={() => void remove(r)}>
                        حذف
                      </Button>
                    )}
                    <Button
                      variant="outline-secondary"
                      size="sm"
                      type="button"
                      onClick={() => setExpandedId(expandedId === r.id ? null : r.id)}
                    >
                      {expandedId === r.id ? "إخفاء التفاصيل" : "التفاصيل"}
                    </Button>
                  </RowActions>
                ),
              },
                     ]}
            rows={rows}
        renderDetailRow={(r) =>
          expandedId === r.id ? (
          <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
            <span>تأخير (دقيقة): <strong>{fmtHours(r.late_minutes)}</strong></span>
            <span>جمعة: <strong>{r.friday_worked ? "نعم" : "لا"}</strong></span>
          </div>
          ) : null
        }
            rowKey={(r) => r.id}
            emptyMessage="لا توجد سجلات مطابقة للفلاتر."
  tableClassName="table--mobile-cards"
/>
        )}
      </Card>
        </>
      )}
    </div>
  );
}
