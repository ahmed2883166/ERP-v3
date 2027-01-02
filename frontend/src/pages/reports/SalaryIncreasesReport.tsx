// تقرير العلاوات: الاسم · الأساسي · العلاوة · الأساسي الجديد.
// قرار أحمد (٢٨/١٢/٢٠٢٦): أربعة أعمدة بالترتيب ده، والفلترة سنة/فرع/نوع
// التعاقد — والكود سطر صغير تحت الاسم لا عمود مستقل. الأرقام من سطور
// قرارات الزيادة المطبَّقة (لقطة قبل/بعد)، فالسطر يبقى صحيحًا بعد أي زيادة
// لاحقة على بطاقة الموظف.
import { useMemo, useState } from "react";
import { apiGet, companyIdOf, fmtMoney, type Employee } from "../../api";
import { useAuth } from "../../auth";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";
import { Button } from "../../components/Button";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { EmptyState } from "../../components/EmptyState";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { hireDateOf, serialMap, sortByHireDate } from "../hr/employeeTable";

interface ReportRow {
  employee: number;
  code: string;
  name: string;
  branch: string;
  contract_type: string;
  decision: number;
  decision_title: string;
  effective_date: string;
  previous_salary: string;
  increase: string;
  new_salary: string;
}

interface ReportData {
  year: number | null;
  contract_type: string;
  count: number;
  rows: ReportRow[];
  totals: { previous: string; increase: string; new: string };
}

interface Branch {
  id: number;
  name: string;
}

const CONTRACT_LABELS: Record<string, string> = {
  permanent: "دائم",
  fixed: "محدد المدة",
  temporary: "مؤقت",
  part_time: "دوام جزئي",
};

const thisYear = new Date().getFullYear();
const YEARS = Array.from({ length: 8 }, (_, index) => thisYear - index);

export function SalaryIncreasesReportPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  // ترتيب كشف العلاوة بالأقدمية (طلب أحمد ٧:٥٦ م) — تاريخ التعيين من بطاقة الموظف.
  const employees = useLoad<Employee[]>(
    () => apiGet(`/hr/employees/?company=${companyId}`),
    [companyId],
  );
  const [year, setYear] = useState(String(thisYear));
  // الفرع يبدأ من الفرع النشط/فرع المستخدم — لا يبدأ فارغًا (حارس الفرع).
  const [branch, setBranch, defaultBranch] = useDefaultBranch();
  const [contractType, setContractType] = useState("");
  const [applied, setApplied] = useState({ year: String(thisYear), branch: defaultBranch, contractType: "" });
  const [showPrint, setShowPrint] = useState(false);

  const branches = useLoad<Branch[]>(
    () => apiGet<Branch[]>(`/core/branches/?company=${companyId ?? 0}`),
    [companyId],
  );
  const contractTypes = useLoad<{ contract_types: { code: string; label?: string; name_ar?: string }[] }>(
    () => apiGet(`/hr/salary-increase-decisions/contract-types/`),
    [companyId],
  );

  const query = useMemo(() => {
    const parts = [`company=${companyId ?? 0}`];
    if (applied.year) parts.push(`year=${applied.year}`);
    if (applied.branch) parts.push(`branch=${applied.branch}`);
    if (applied.contractType) parts.push(`contract_type=${applied.contractType}`);
    return parts.join("&");
  }, [companyId, applied]);

  const report = useLoad<ReportData>(
    () => apiGet<ReportData>(`/hr/salary-increase-decisions/report/?${query}`),
    [query],
  );
  const data = report.data;
  // الأقدم أولًا، والمسلسل على الترتيب الظاهر (طلب أحمد ٧:٥٦ م).
  const hireById = new Map<number, string>();
  (employees.data ?? []).forEach((emp) => hireById.set(emp.id, hireDateOf(emp)));
  const sortedRows = sortByHireDate(data?.rows ?? [], (row) => hireById.get(row.employee) ?? "");
  const serials = serialMap(sortedRows, (row) => row.employee);
  const options = contractTypes.data?.contract_types ?? [];

  return (
    <div>
      <PageHeader title="تقرير العلاوات" subtitle="من قرارات الزيادة المطبَّقة — الأساسي قبل وبعد، والعلاوة" />

      <Card title="الفلاتر">
        <div className="form-grid">
          <label className="field">
            <span>السنة</span>
            <select value={year} onChange={(e) => setYear(e.target.value)}>
              <option value="">كل السنوات</option>
              {YEARS.map((item) => (
                <option key={item} value={String(item)}>{item}</option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>الفرع</span>
            <select value={branch} onChange={(e) => setBranch(e.target.value)}>
              <option value="">كل الفروع</option>
              {(branches.data ?? []).map((item) => (
                <option key={item.id} value={String(item.id)}>{item.name}</option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>نوع التعاقد</span>
            <select value={contractType} onChange={(e) => setContractType(e.target.value)}>
              <option value="">كل الأنواع</option>
              {options.map((item) => (
                <option key={item.code} value={item.code}>
                  {item.label ?? item.name_ar ?? CONTRACT_LABELS[item.code] ?? item.code}
                </option>
              ))}
            </select>
          </label>
          <div className="form-actions">
            <Button
              variant="primary"
              type="button"
              onClick={() => setApplied({ year, branch, contractType })}
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>

      <Card title="النتيجة">
        <ReportToolbar
          path="/hr/salary-increase-decisions/report-export/"
          query={query}
          disabled={!data}
          onPrint={() => setShowPrint(true)}
        />
        {report.loading ? (
          <Loading />
        ) : report.error ? (
          <ErrorBox message={report.error} />
        ) : !data || data.count === 0 ? (
          <EmptyState title="لا علاوات مطبَّقة في النطاق ده." />
        ) : (
          <DataTable
            columns={[
              { key: "serial", header: "#", className: "nowrap", render: (row) => serials.get(row.employee) ?? "" },
              {
                key: "name",
                header: "اسم الموظف",
                emphasis: "name",
                render: (row) => row.name,
              },
              { key: "previous", header: "الأساسي", numeric: true, render: (row) => fmtMoney(row.previous_salary) },
              { key: "increase", header: "مبلغ العلاوة", numeric: true, render: (row) => fmtMoney(row.increase) },
              {
                key: "new",
                header: "الأساسي الجديد",
                numeric: true,
                emphasis: "total",
                render: (row) => fmtMoney(row.new_salary),
              },
            ]}
            rows={sortedRows}
            rowKey={(row) => `${row.decision}-${row.employee}`}
            searchable={false}
            footer={[
              "",
              `الإجمالي — ${data.count} موظف`,
              fmtMoney(data.totals.previous),
              fmtMoney(data.totals.increase),
              fmtMoney(data.totals.new),
            ]}
          />
        )}
      </Card>

      {showPrint && data && (
        <ReportPrint
          docType="salary_increases"
          title="تقرير العلاوات"
          period={data.year ? `سنة السريان ${data.year}` : "كل السنوات"}
          note="الأرقام من سطور قرارات الزيادة وقت تطبيقها — لا تتغيّر بعد زيادات لاحقة على بطاقة الموظف."
          sections={[
            {
              columns: ["م", "اسم الموظف", "الأساسي", "مبلغ العلاوة", "الأساسي الجديد", "التوقيع"],
              rows: sortedRows.map((row, index) => [
                String(index + 1),
                row.name,
                fmtMoney(row.previous_salary),
                fmtMoney(row.increase),
                fmtMoney(row.new_salary),
                "",
              ]),
              totalRow: [
                "",
                `الإجمالي — ${data.count} موظف`,
                fmtMoney(data.totals.previous),
                fmtMoney(data.totals.increase),
                fmtMoney(data.totals.new),
                "",
              ],
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
