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
import {
  Card,
  CreateLink,
  ErrorBox,
  Loading,
  PageHeader,
  StatusBadge,
  useLoad,
  type BadgeTone,
} from "../../components/ui";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { ListFilters } from "../../components/ListFilters";
import { RowActions } from "../../components/RowActions";
import { TableEmpty } from "../../components/TableEmpty";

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

/** شيبس فلتر الحالة — نفس تسميات الجدول حتى لا يختلف المصطلح. */
const STATUS_OPTIONS = [
  { value: "pending", label: "قيد المراجعة" },
  { value: "approved", label: "معتمدة" },
  { value: "rejected", label: "مرفوضة" },
];

/** لون شارة كل حالة: كهرماني للانتظار، أخضر للاعتماد، أحمر للرفض. */
const STATUS_TONE: Record<string, BadgeTone> = {
  pending: "amber",
  approved: "green",
  rejected: "red",
};

/** أيام الإجازة: نصف يوم يظهر 0.5 بلا كسور زائدة (معيار §4). */
function fmtDays(value: number | null | undefined): string {
  if (value == null || Number.isNaN(Number(value))) return "0";
  return Number(value).toLocaleString("en-US", { maximumFractionDigits: 2 });
}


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
  const [search, setSearch] = useState("");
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
    [filterEmployee, filterStatus],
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

  // بحث بالاسم/السبب على العميل — الحالة والموظف يفلترهما الخادم.
  const rows = (requests.data ?? []).filter((r) => {
    const needle = search.trim();
    if (!needle) return true;
    return (r.employee_name ?? "").includes(needle) || (r.reason ?? "").includes(needle);
  });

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
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "تقديم الطلب"}
              </Button>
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
          <CreateLink className="btn btn-primary" to="/hr/leave/new">+ جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث باسم الموظف أو السبب…"
          statusOptions={STATUS_OPTIONS}
          status={filterStatus}
          onStatusChange={setFilterStatus}
          count={rows.length}
          onClear={() => {
            setSearch("");
            setFilterStatus("");
            setFilterEmployee("");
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
        {requests.loading ? (
          <Loading />
        ) : requests.error ? (
          <ErrorBox message={requests.error} />
        ) : (requests.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد طلبات إجازات بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الموظف</th>
                  <th>النوع</th>
                  <th>من</th>
                  <th>إلى</th>
                  <th className="num">الأيام</th>
                  <th>السبب</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {rows.length === 0 && <TableEmpty colSpan={8} text="لا توجد طلبات مطابقة للفلاتر." />}
                {rows.map((r) => (
                  <tr key={r.id}>
                    <td>{r.employee_name ?? r.employee}</td>
                    <td>{KIND_LABELS[r.kind] ?? r.kind}</td>
                    <td className="nowrap">{fmtDateDMY(r.start_date)}</td>
                    <td className="nowrap">{fmtDateDMY(r.end_date)}</td>
                    <td className="num">{fmtDays(r.days)}</td>
                    <td>{r.reason ?? "—"}</td>
                    <td>
                      <StatusBadge tone={STATUS_TONE[r.status ?? ""] ?? "grey"} dot>
                        {STATUS_LABELS[r.status ?? ""] ?? r.status ?? "—"}
                      </StatusBadge>
                    </td>
                    <td className="row-actions">
                      {(canApprove || canDelete) && (
                        <RowActions
                          primary={
                            r.status === "pending" && canApprove ? (
                              <Button
                                variant="outline-primary"
                                size="sm"
                                type="button"
                                disabled={acting === r.id}
                                onClick={() => {
                                  if (!window.confirm(`اعتماد إجازة ${r.employee_name ?? "الموظف"}؟ تُخصم من رصيده ولا تُعدَّل بعد الاعتماد.`)) return;
                                  void act(r.id, "approve");
                                }}
                              >
                                اعتماد
                              </Button>
                            ) : undefined
                          }
                        >
                          {r.status === "pending" && canApprove && (
                            <Button
                              variant="outline-danger"
                              size="sm"
                              type="button"
                              disabled={acting === r.id}
                              onClick={() => {
                                if (!window.confirm(`رفض إجازة ${r.employee_name ?? "الموظف"}؟`)) return;
                                void act(r.id, "reject");
                              }}
                            >
                              رفض
                            </Button>
                          )}
                          {canDelete && (
                            <Button variant="outline-danger" size="sm" type="button" onClick={() => void remove(r)}>
                              حذف
                            </Button>
                          )}
                        </RowActions>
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
