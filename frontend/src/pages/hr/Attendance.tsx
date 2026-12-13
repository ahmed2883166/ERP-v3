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
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";

// ملاحظة: حالات الحضور في النظام هي حضور / غياب / إجازة / إجازة بدون راتب /
// عطلة — ولا توجد حالة «متأخر» مستقلة؛ التأخير يُسجَّل في «دقائق التأخير».
const STATUS_LABELS: Record<string, string> = {
  present: "حضور",
  absent: "غياب",
  leave: "إجازة",
  unpaid_leave: "إجازة بدون راتب",
  holiday: "عطلة",
};

function today(): string {
  return todayISO();
}

export default function AttendancePage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("hr:create");
  const canDelete = hasPerm("hr:delete");
  const canEdit = hasPerm("hr:edit");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/hr/attendance/new"));
  const navigate = useNavigate();

  const [filterEmployee, setFilterEmployee] = useState("");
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
    [],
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
              <button className="btn btn-primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : editingId ? "حفظ التعديل" : "حفظ الحضور"}
              </button>
              {editingId !== null && (
                <button
                  type="button"
                  className="btn btn-outline-secondary"
                  onClick={() => setEditingId(null)}
                >
                  إلغاء التعديل
                </button>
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
          <Link className="btn btn-primary" to="/hr/attendance/new">+ جديد</Link>
        </div>
        <form
          className="form-grid"
          onSubmit={(e) => {
            e.preventDefault();
            void refresh();
          }}
        >
          <label className="field">
            <span>الموظف</span>
            <select value={filterEmployee} onChange={(e) => setFilterEmployee(e.target.value)}>
              <option value="">— الكل —</option>
              {(employees.data ?? []).map((emp) => (
                <option key={emp.id} value={String(emp.id)}>
                  {emp.code} — {emp.full_name_ar}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>من تاريخ</span>
            <DateInput value={dateFrom} onChange={(v) => setDateFrom(v)} />
          </label>
          <label className="field">
            <span>إلى تاريخ</span>
            <DateInput value={dateTo} onChange={(v) => setDateTo(v)} />
          </label>
          <div className="form-actions">
            <button className="btn btn-primary" type="submit">تصفية</button>
          </div>
        </form>
        {records.loading ? (
          <Loading />
        ) : records.error ? (
          <ErrorBox message={records.error} />
        ) : (records.data ?? []).length === 0 ? (
          <p className="muted">لا توجد سجلات حضور مطابقة.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>التاريخ</th>
                  <th>الموظف</th>
                  <th>الحالة</th>
                  <th>ساعات العمل</th>
                  <th>إضافي</th>
                  <th>تأخير (دقيقة)</th>
                  <th>جمعة</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {(records.data ?? []).map((r) => (
                  <tr key={r.id}>
                    <td className="nowrap">{fmtDateDMY(r.work_date)}</td>
                    <td>{r.employee_name ?? r.employee}</td>
                    <td>{STATUS_LABELS[r.status] ?? r.status}</td>
                    <td>{r.worked_hours ?? 0}</td>
                    <td>{r.overtime_hours ?? 0}</td>
                    <td>{r.late_minutes ?? 0}</td>
                    <td>{r.friday_worked ? "نعم" : "لا"}</td>
                    <td>
                      {canEdit && (
                        <button
                          type="button"
                          className="btn btn-sm btn-outline-secondary"
                          onClick={() => {
                            setEditingId(r.id);
                            setEmployee(String(r.employee));
                            setWorkDate(r.work_date);
                            setStatus(r.status);
                            setWorkedHours(String(r.worked_hours ?? 0));
                            setOvertimeHours(String(r.overtime_hours ?? 0));
                            setFridayWorked(Boolean(r.friday_worked));
                            setLateMinutes(String(r.late_minutes ?? 0));
                            setNotes(r.notes ?? "");
                            window.scrollTo({ top: 0, behavior: "smooth" });
                          }}
                        >
                          تعديل
                        </button>
                      )}{" "}
                      {canDelete && (
                        <button type="button" className="btn btn-sm btn-outline-danger" onClick={() => void remove(r)}>
                          حذف
                        </button>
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
