import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  companyIdOf,
  hrApi,
  type Employee,
  type LeaveRequest,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";

// أنواع الإجازة في النظام: سنوية / مرضية / عارضة / بدون راتب.
const KIND_LABELS: Record<string, string> = {
  annual: "سنوية",
  sick: "مرضية",
  emergency: "عارضة",
  unpaid: "بدون راتب",
};

const STATUS_LABELS: Record<string, string> = {
  pending: "قيد المراجعة",
  approved: "معتمدة",
  rejected: "مرفوضة",
};

function today(): string {
  return todayISO();
}

export default function LeavePage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("hr:create");
  const canApprove = hasPerm("hr:approve");
  const canDelete = hasPerm("hr:delete");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/hr/leave/new"));
  const navigate = useNavigate();

  const [filterEmployee, setFilterEmployee] = useState("");
  const [filterStatus, setFilterStatus] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [acting, setActing] = useState<number | null>(null);

  const [employee, setEmployee] = useState("");
  const [kind, setKind] = useState("annual");
  const [startDate, setStartDate] = useState(today());
  const [endDate, setEndDate] = useState(today());
  const [days, setDays] = useState("1");
  const [reason, setReason] = useState("");

  const employees = useLoad<Employee[]>(
    () => hrApi.employees.list(companyId ?? 0),
    [companyId],
  );
  const requests = useLoad<LeaveRequest[]>(
    () =>
      hrApi.leaveRequests.list({
        employee: filterEmployee || undefined,
        status: filterStatus || undefined,
      }),
    [],
  );

  const refresh = async () => {
    requests.setData(
      await hrApi.leaveRequests.list({
        employee: filterEmployee || undefined,
        status: filterStatus || undefined,
      }),
    );
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    setSaving(true);
    try {
      await hrApi.leaveRequests.create({
        employee: Number(employee),
        kind,
        start_date: startDate,
        end_date: endDate,
        days: Number(days),
        reason: reason || "",
      });
      setReason("");
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/hr/leave");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ طلب الإجازة");
    } finally {
      setSaving(false);
    }
  };

  const act = async (id: number, action: "approve" | "reject") => {
    setActing(id);
    setFormError(null);
    try {
      if (action === "approve") await hrApi.leaveRequests.approve(id);
      else await hrApi.leaveRequests.reject(id);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    } finally {
      setActing(null);
    }
  };

  const remove = async (req: LeaveRequest) => {
    if (!window.confirm(`حذف طلب إجازة ${req.employee_name ?? req.employee}؟`)) return;
    try {
      await hrApi.leaveRequests.remove(req.id);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف الطلب");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "طلب إجازة جديد" : "الإجازات"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "طلبات إجازات الموظفين واعتمادها"}
      />

      {isNew && canCreate && (
        <Card title="بيانات الطلب">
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
              <span>نوع الإجازة *</span>
              <select value={kind} onChange={(e) => setKind(e.target.value)}>
                {Object.entries(KIND_LABELS).map(([v, l]) => (
                  <option key={v} value={v}>{l}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>من تاريخ *</span>
              <DateInput value={startDate} onChange={(v) => setStartDate(v)} required />
            </label>
            <label className="field">
              <span>إلى تاريخ *</span>
              <DateInput value={endDate} onChange={(v) => setEndDate(v)} required />
            </label>
            <label className="field">
              <span>عدد الأيام *</span>
              <input type="number" step="0.5" min="0.5" value={days} onChange={(e) => setDays(e.target.value)} required />
            </label>
            <label className="field">
              <span>السبب</span>
              <input value={reason} onChange={(e) => setReason(e.target.value)} />
            </label>
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "تقديم الطلب"}
              </button>
              <Link className="btn btn-outline-secondary" to="/hr/leave">رجوع للقائمة</Link>
            </div>
          </form>
          <ErrorBox message={formError} />
        </Card>
      )}

      {!isNew && (
        <>
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-primary" to="/hr/leave/new">+ جديد</Link>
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
            <span>الحالة</span>
            <select value={filterStatus} onChange={(e) => setFilterStatus(e.target.value)}>
              <option value="">— الكل —</option>
              {Object.entries(STATUS_LABELS).map(([v, l]) => (
                <option key={v} value={v}>{l}</option>
              ))}
            </select>
          </label>
          <div className="form-actions">
            <button className="btn btn-primary" type="submit">تصفية</button>
          </div>
        </form>
        {requests.loading ? (
          <Loading />
        ) : requests.error ? (
          <ErrorBox message={requests.error} />
        ) : (requests.data ?? []).length === 0 ? (
          <p className="muted">لا توجد طلبات إجازات.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الموظف</th>
                  <th>النوع</th>
                  <th>من</th>
                  <th>إلى</th>
                  <th>الأيام</th>
                  <th>السبب</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(requests.data ?? []).map((r) => (
                  <tr key={r.id}>
                    <td>{r.employee_name ?? r.employee}</td>
                    <td>{KIND_LABELS[r.kind] ?? r.kind}</td>
                    <td className="nowrap">{fmtDateDMY(r.start_date)}</td>
                    <td className="nowrap">{fmtDateDMY(r.end_date)}</td>
                    <td>{r.days}</td>
                    <td>{r.reason ?? "—"}</td>
                    <td>{STATUS_LABELS[r.status ?? ""] ?? r.status ?? "—"}</td>
                    <td>
                      {r.status === "pending" && canApprove && (
                        <>
                          <button
                            type="button"
                            className="btn btn-sm btn-primary"
                            disabled={acting === r.id}
                            onClick={() => {
                              if (!window.confirm(`اعتماد إجازة ${r.employee_name ?? "الموظف"}؟ تُخصم من رصيده ولا تُعدَّل بعد الاعتماد.`)) return;
                              void act(r.id, "approve");
                            }}
                          >
                            اعتماد
                          </button>{" "}
                          <button
                            type="button"
                            className="btn btn-sm btn-outline-danger"
                            disabled={acting === r.id}
                            onClick={() => {
                              if (!window.confirm(`رفض إجازة ${r.employee_name ?? "الموظف"}؟`)) return;
                              void act(r.id, "reject");
                            }}
                          >
                            رفض
                          </button>{" "}
                        </>
                      )}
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
