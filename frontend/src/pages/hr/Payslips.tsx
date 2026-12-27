// قسائم الرواتب والتحويل البنكي — اختيار الدورة، معاينة القسائم، وتنزيل الملفات.
//
// القسيمة تُعرض صفحة طباعة من الخادم (نفس بيانات الشاشة) وتُطبع/تُحفظ PDF
// من نافذة طباعة المتصفح — لا محرك PDF خادمي ثانٍ (printing/models.py).
// ملف التحويل البنكي (Excel/CSV) لا يُنزّل إلا من دورة معتمدة على الأقل.
// كل جدول هنا عبر DataTable الموحد (components/ui.tsx) وكل مبلغ عبر fmtMoney.
import { useEffect, useState } from "react";
import {
  apiDownload,
  apiGet,
  apiBlobUrl,
  companyIdOf,
  fmtMoney,
  type BankTransferPreview,
  type PayrollCycle,
  type Payslip,
  type PayslipsPayload,
} from "../../api";
import { useAuth } from "../../auth";
import { fmtDateDMY } from "../../dates";
import { usePermissions } from "../../permissions";
import {
  Card,
  DataTable,
  ErrorBox,
  Loading,
  PageHeader,
  StatusBadge,
  useLoad,
  type BadgeTone,
  type DataTableColumn,
} from "../../components/ui";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { labelOfStatus } from "../../labels";

const STATUS_LABELS: Record<string, string> = {
  draft: "مسودة",
  calculated: "تم الاحتساب",
  review: "تحت المراجعة",
  approved: "معتمدة",
  posted: "مرحّلة",
  paid: "تم الصرف",
};

const BANK_READY = new Set(["approved", "posted", "paid"]);

/** لون شارة حالة الدورة — نفس تدرّج شاشة دورات المرتبات. */
const STATUS_TONE: Record<string, BadgeTone> = {
  draft: "grey",
  calculated: "blue",
  review: "amber",
  approved: "green",
  posted: "blue",
  paid: "green",
};

/** عدد صحيح بأرقام لاتينية وبفاصل آلاف — معيار البرنامج §4 (بلا كسور). */
function fmtCount(value: number | null | undefined): string {
  if (value == null || Number.isNaN(value)) return "0";
  return Number(value).toLocaleString("en-US");
}

export default function PayslipsPage() {
  const { user } = useAuth();
  const { hasPerm, loading: permLoading } = usePermissions();
  // بيانات الرواتب صلاحية مستقلة: hr:view_payroll لا hr:view (بند ١٠١).
  const canView = hasPerm("hr:view_payroll");
  const companyId = companyIdOf(user);

  const [cycleId, setCycleId] = useState<number | null>(null);
  // فلتر القسم: الطباعة على نفس الفلتر الظاهر على الشاشة (طلب أحمد).
  const [departmentId, setDepartmentId] = useState("");
  // فلتر الموظف: تحويل/قسيمة لموظف واحد (طلب أحمد: شهر أو قسم أو موظف).
  const [employeeId, setEmployeeId] = useState("");
  const departments = useLoad<{ id: number; name_ar: string }[]>(
    () => apiGet(`/hr/departments/?company=${companyId ?? 0}`),
    [companyId],
  );
  const [previewOpen, setPreviewOpen] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const cycles = useLoad<PayrollCycle[]>(
    () => apiGet<PayrollCycle[]>(`/hr/payroll-cycles/?company=${companyId ?? 0}`),
    [companyId],
  );

  useEffect(() => {
    if (cycleId !== null) return;
    const list = cycles.data ?? [];
    const first = list.find((c) => c.status !== "draft") ?? list[0];
    if (first) setCycleId(first.id);
  }, [cycles.data, cycleId]);

  const payslips = useLoad<PayslipsPayload | null>(
    () =>
      cycleId
        ? apiGet<PayslipsPayload>(
            `/hr/payroll-cycles/${cycleId}/payslips/${departmentId ? `?department=${departmentId}` : ""}`,
          )
        : Promise.resolve(null),
    [cycleId, departmentId],
  );

  const bank = useLoad<BankTransferPreview | null>(
    () =>
      cycleId
        ? apiGet<BankTransferPreview>(
            `/hr/payroll-cycles/${cycleId}/bank-file/?file=json${departmentId ? `&department=${departmentId}` : ""}${employeeId ? `&employee=${employeeId}` : ""}`,
          )
        : Promise.resolve(null),
    // الفلترين في التبعيات: بدونهم المعاينة تفضل على نتيجة الفلتر القديم.
    [cycleId, departmentId, employeeId],
  );

  const selected = (cycles.data ?? []).find((c) => c.id === cycleId) ?? null;
  const bankReady = selected ? BANK_READY.has(selected.status) : false;
  // صفحة الطباعة/المعاينة تُجلب بترويسة المصادقة ثم تُعرض من blob: فتحها
  // كرابط أو داخل iframe لا يحمل Authorization فيرد الخادم 401.
  const [printUrl, setPrintUrl] = useState("");
  useEffect(() => {
    if (!cycleId) {
      setPrintUrl("");
      return;
    }
    let alive = true;
    const params = new URLSearchParams();
    if (departmentId) params.set("department", departmentId);
    if (employeeId) params.set("employee", employeeId);
    const query = params.toString() ? `?${params.toString()}` : "";
    apiBlobUrl(`/hr/payroll-cycles/${cycleId}/payslips/print/${query}`)
      .then((url) => {
        if (alive) setPrintUrl(url);
      })
      .catch((err) => {
        if (alive) setError(err instanceof Error ? err.message : "تعذّر تحميل صفحة الطباعة");
      });
    return () => {
      alive = false;
    };
  }, [cycleId, departmentId, employeeId]);

  const openPayslip = async (employeeId: number) => {
    setError(null);
    try {
      const url = await apiBlobUrl(`/hr/payroll-cycles/${cycleId}/payslips/print/?employee=${employeeId}`);
      window.open(url, "_blank", "noopener");
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر عرض القسيمة");
    }
  };
  const currency = payslips.data?.company.currency ?? bank.data?.currency ?? "";

  // رابط كشف المرتبات المجمّع — نفس فلتر الدورة/القسم/الموظف الظاهر.
  const registerUrl = cycleId
    ? `/api/hr/payroll-cycles/${cycleId}/payslips/register/${departmentId ? `?department=${departmentId}` : ""}`
    : null;

  const downloadBankFile = async (file: "xlsx" | "csv") => {
    if (!cycleId) return;
    setBusy(file);
    setError(null);
    try {
      await apiDownload(
        // نفس فلتر القسم والموظف لازم يمشي على التنزيل كالمعاينة، وإلا نزّل
        // ملف فيه ناس تانية غير اللي على الشاشة.
        `/hr/payroll-cycles/${cycleId}/bank-file/?file=${file}${departmentId ? `&department=${departmentId}` : ""}${employeeId ? `&employee=${employeeId}` : ""}`,
        `bank-transfer-${cycleId}.${file}`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تنزيل الملف");
    } finally {
      setBusy(null);
    }
  };

  // قبل وصول الصلاحيات: تحميل، لا رفض كاذب.
  if (permLoading) return <Loading label="جارٍ التحقق من الصلاحيات…" />;
  if (!canView) {
    return (
      <>
        <PageHeader title="قسائم الرواتب والتحويل البنكي" />
        <ErrorBox message="ليس لديك صلاحية عرض بيانات الرواتب (hr:view)." />
      </>
    );
  }

  const payslipColumns: DataTableColumn<Payslip>[] = [
    { key: "code", header: "كود الموظف", render: (p) => p.employee.code },
    { key: "name", header: "اسم الموظف", text: true, render: (p) => <div style={{ maxWidth: "18rem" }}>{p.employee.name}</div> },
    { key: "job", header: "الوظيفة", text: true, render: (p) => p.employee.job || "—" },
    { key: "branch", header: "الفرع", text: true, render: (p) => p.employee.branch || "—" },
    {
      key: "net",
      header: "صافي المستحق",
      numeric: true,
      render: (p) => fmtMoney(p.net_value),
    },
    {
      key: "loan",
      header: "رصيد السلف",
      numeric: true,
      render: (p) => (p.has_loan ? fmtMoney(p.loan_remaining_value) : "—"),
    },
    {
      key: "payslip",
      header: "القسيمة",
      render: (p) => (
        <Button variant="outline-secondary" size="sm" type="button" title="عرض قسيمة الموظف" onClick={() =>
            void openPayslip(p.employee.id)
          }
        >
          عرض
        </Button>
      ),
    },
  ];

  const bankColumns: DataTableColumn<BankTransferPreview["rows"][number]>[] = [
    { key: "code", header: "كود الموظف", render: (row) => row.employee_code },
    { key: "name", header: "اسم الموظف", text: true, render: (row) => row.employee_name },
    { key: "bank", header: "البنك", text: true, render: (row) => row.bank_name || "—" },
    { key: "ref", header: "رقم الحساب / IBAN", text: true, render: (row) => row.reference },
    { key: "type", header: "نوع المرجع", render: (row) => row.reference_type },
    {
      key: "amount",
      header: `المبلغ (${currency})`,
      numeric: true,
      render: (row) => fmtMoney(row.amount_value),
    },
  ];

  const problemColumns: DataTableColumn<BankTransferPreview["problems"][number]>[] = [
    { key: "code", header: "كود الموظف", render: (row) => row.employee_code },
    { key: "name", header: "اسم الموظف", text: true, render: (row) => row.employee_name },
    { key: "reason", header: "السبب", text: true, render: (row) => row.reason },
  ];

  const bankTotal = (bank.data?.rows ?? []).reduce((sum, row) => sum + Number(row.amount_value || 0), 0);

  return (
    <>
      <PageHeader
        title="قسائم الرواتب والتحويل البنكي"
        subtitle="قسيمة راتب لكل موظف في الدورة، وملف تحويل بنكي Excel/CSV مع فحص الآيبان."
      />

      <Card title="اختيار الدورة">
        {cycles.loading ? (
          <Loading />
        ) : cycles.error ? (
          <ErrorBox message={cycles.error} />
        ) : (cycles.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد دورات مرتبات بعد — أنشئ دورة واحسبها من صفحة دورات المرتبات." />
        ) : (
          <div className="form-grid">
            <label>
              دورة المرتبات
              <select
                value={cycleId ?? ""}
                onChange={(e) => {
                  setCycleId(Number(e.target.value) || null);
                  setPreviewOpen(false);
                }}
              >
                {(cycles.data ?? []).map((c) => (
                  <option key={c.id} value={c.id}>
                    {fmtDateDMY(c.period_start)} — {fmtDateDMY(c.period_end)} (
                    {c.status_display ?? labelOfStatus(STATUS_LABELS, c.status)})
                  </option>
                ))}
              </select>
            </label>
            <label>
              القسم (فلتر الطباعة)
              <select
                value={departmentId}
                onChange={(e) => {
                  setDepartmentId(e.target.value);
                  setPreviewOpen(false);
                }}
              >
                <option value="">كل الأقسام</option>
                {(departments.data ?? []).map((d) => (
                  <option key={d.id} value={String(d.id)}>
                    {d.name_ar}
                  </option>
                ))}
              </select>
            </label>
            <label>
              الموظف (فلتر الطباعة)
              <select
                value={employeeId}
                onChange={(e) => {
                  setEmployeeId(e.target.value);
                  setPreviewOpen(false);
                }}
              >
                <option value="">كل الموظفين</option>
                {(payslips.data?.payslips ?? []).map((slip) => (
                  <option key={slip.employee.code} value={String(slip.employee.id ?? "")}>
                    {slip.employee.name} ({slip.employee.code})
                  </option>
                ))}
              </select>
            </label>
            {selected && (
              <div className="muted" style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
                <StatusBadge tone={STATUS_TONE[selected.status] ?? "grey"} dot>
                  {selected.status_display ?? labelOfStatus(STATUS_LABELS, selected.status)}
                </StatusBadge>
                <span>تاريخ الصرف: {fmtDateDMY(selected.payment_date)}</span>
              </div>
            )}
          </div>
        )}
        <ErrorBox message={error} />
      </Card>

      {cycleId && (
        <Card>
          {payslips.loading ? (
            <Loading />
          ) : payslips.error ? (
            <ErrorBox message={payslips.error} />
          ) : (
            <>
              <div className="form-actions">
                <Button variant="primary" type="button" onClick={() => setPreviewOpen(true)}>
                  معاينة القسائم
                </Button>
                <Button variant="outline-secondary" type="button" onClick={() => { if (printUrl) window.open(printUrl, "_blank", "noopener"); }}
                  title="من نافذة الطباعة اختر «حفظ كملف PDF»"
                >
                  طباعة / حفظ PDF
                </Button>
                {/* كشف مجمّع: كل الموظفين سطورًا في جدول واحد — القسيمة الفردية
                    تبقى كما هي (قرار أحمد ٢٧/١٢). نفس الدورة ونفس الفلتر. */}
                <Button variant="outline-secondary" type="button"
                  onClick={() => { if (registerUrl) window.open(registerUrl, "_blank", "noopener"); }}
                  title="كشف واحد بكل الموظفين للطباعة والتوقيع"
                >
                  كشف المرتبات المجمّع
                </Button>
              </div>
              <p className="muted small">
                عدد القسائم: {payslips.data?.payslips.length ?? 0} — العملة: {currency || "—"} — كل قسيمة في صفحة مستقلة
                عند الطباعة.
              </p>

              {previewOpen && (
                <div style={{ marginTop: 12 }}>
                  <div className="form-actions">
                    <Button variant="outline-secondary" size="sm" type="button" onClick={() => setPreviewOpen(false)}
                    >
                      إغلاق المعاينة ✕
                    </Button>
                  </div>
                  <iframe
                    title="معاينة قسائم الرواتب"
                    src={printUrl}
                    style={{
                      width: "100%",
                      height: "70vh",
                      border: "1px solid #d0d5dd",
                      borderRadius: 8,
                      background: "#fff",
                    }}
                  />
                </div>
              )}

              <DataTable
                columns={payslipColumns}
                rows={payslips.data?.payslips ?? []}
                rowKey={(p) => p.employee.id}
                emptyMessage="لا توجد نتائج احتساب في هذه الدورة — احسب الدورة أولًا."
                tableClassName="table--mobile-cards"
              />
            </>
          )}
        </Card>
      )}

      {cycleId && (
        <Card title="ملف التحويل البنكي">
          {bank.loading ? (
            <Loading />
          ) : bank.error ? (
            <ErrorBox message={bank.error} />
          ) : (
            <>
              <div className="form-actions">
                <Button variant="primary" type="button" disabled={!bankReady || busy !== null} onClick={() => void downloadBankFile("xlsx")}
                  title={bankReady ? "" : "يُنزّل بعد اعتماد الدورة"}
                >
                  {busy === "xlsx" ? "جارٍ التنزيل…" : "تنزيل Excel"}
                </Button>
                <Button variant="outline-secondary" type="button" disabled={!bankReady || busy !== null} onClick={() => void downloadBankFile("csv")}
                  title={bankReady ? "" : "يُنزّل بعد اعتماد الدورة"}
                >
                  {busy === "csv" ? "جارٍ التنزيل…" : "تنزيل CSV"}
                </Button>
              </div>
              {!bankReady && (
                <p className="muted small">
                  ملف التحويل البنكي يُنزّل من دورة معتمدة على الأقل — اعتمد الدورة أولًا حتى لا يخرج ملف بأموال لم
                  تُعتمد. المعاينة أدناه متاحة الآن.
                </p>
              )}
              <div className="kpi-row">
                <div className="kpi">
                  <span>عدد التحويلات</span>
                  <strong>{fmtCount(bank.data?.count ?? 0)}</strong>
                </div>
                <div className="kpi">
                  <span>إجمالي التحويلات</span>
                  <strong>{fmtMoney(bankTotal)}</strong>
                  <small>{currency}</small>
                </div>
                <div className="kpi kpi--accent">
                  <span>مستبعدون من الملف</span>
                  <strong>{fmtCount((bank.data?.problems ?? []).length)}</strong>
                </div>
              </div>

              <DataTable
                columns={bankColumns}
                rows={bank.data?.rows ?? []}
                rowKey={(row) => row.employee_code}
                emptyMessage="لا توجد تحويلات في هذه الدورة."
                footer={
                  <tr>
                    <td>الإجمالي</td>
                    <td colSpan={4}>{fmtCount(bank.data?.count ?? 0)} تحويل</td>
                    <td className="num">{fmtMoney(bankTotal)}</td>
                  </tr>
                }
                tableClassName="table--mobile-cards"
              />

              {(bank.data?.problems ?? []).length > 0 && (
                <>
                  <h3 className="section-title" style={{ margin: "1.1rem 0 0.6rem" }}>
                    مستبعدون من الملف (بالسبب)
                  </h3>
                  <DataTable
                    columns={problemColumns}
                    rows={bank.data?.problems ?? []}
                    rowKey={(row) => `${row.employee_code}-${row.reason}`}
                    tableClassName="table--mobile-cards"
                  />
                </>
              )}
            </>
          )}
        </Card>
      )}
    </>
  );
}
