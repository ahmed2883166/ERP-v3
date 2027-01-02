// كشف الإضافي وكشف الجمع: صف لكل موظف في كشوف البند «كشف منفصل» في الفترة.
//
// العمود المتغيّر بين الكشفين مدخل البند نفسه — نسبة الإضافة للإضافي،
// وعدد الأيام للجمع — والخادم هو من يسمّيه (/reports/separate-sheet/)، فلا
// تُكتب الأسماء مرتين في الواجهة والخادم.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportEmpty } from "../../components/ReportEmpty";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { fmtDateDMY } from "../../dates";
import { monthStart, today } from "../commercial";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";

interface Branch {
  id: number;
  name: string;
}

interface SheetRow {
  serial: number;
  employee_id: number;
  employee_name: string;
  basic_salary: string;
  input_value: string;
  amount: string;
  component_name: string;
  period_label: string;
}

interface SheetData {
  company: number;
  date_from: string;
  date_to: string;
  kind: string;
  kind_label: string;
  input_label: string;
  component_name: string;
  rows: SheetRow[];
  totals: { count: number; amount: string };
}

function SeparateSheetPage({ kind }: { kind: "overtime" | "allowance" }) {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  // الفرع الافتراضي من الترويسة لا فرع فارغ (فحص ساكن: شاشات الفرع).
  const [branch, setBranch] = useDefaultBranch();
  const [showPrint, setShowPrint] = useState(false);

  const branches = useLoad<Branch[]>(() => apiGet<Branch[]>(`/core/branches/?company=${companyId}`), [companyId]);

  const query =
    `company=${companyId}&kind=${kind}&date_from=${dateFrom}&date_to=${dateTo}` + (branch ? `&branch=${branch}` : "");
  const sheet = useLoad<SheetData>(() => apiGet<SheetData>(`/reports/separate-sheet/?${query}`), [query]);
  const data = sheet.data;
  const rows = data?.rows ?? [];
  const title = kind === "overtime" ? "كشف الإضافي" : "كشف الجمع";
  const inputLabel = data?.input_label ?? (kind === "overtime" ? "نسبة الإضافة" : "عدد الأيام");

  if (sheet.loading && !sheet.data) return <Loading />;

  return (
    <div>
      <PageHeader
        title={title}
        subtitle={`${title} من بنود «كشف منفصل»: الأساسي و${inputLabel} والمستحق لكل موظف، بالأقدمية.`}
      />
      <ErrorBox message={sheet.error ?? null} />

      <Card title="الفلاتر">
        <div className="form-grid">
          <label className="field">
            <span>من</span>
            <DateInput value={dateFrom} onChange={setDateFrom} />
          </label>
          <label className="field">
            <span>إلى</span>
            <DateInput value={dateTo} onChange={setDateTo} />
          </label>
          <label className="field">
            <span>الفرع</span>
            <select value={branch} onChange={(e) => setBranch(e.target.value)}>
              <option value="">كل الفروع</option>
              {(branches.data ?? []).map((row) => (
                <option key={row.id} value={row.id}>
                  {row.name}
                </option>
              ))}
            </select>
          </label>
        </div>
        <ReportToolbar
          path="/reports/separate-sheet/"
          query={query}
          disabled={!data}
          onPrint={() => setShowPrint(true)}
        />
      </Card>

      <Card title={`${title} — ${rows.length} موظف`}>
        {rows.length === 0 ? (
          <ReportEmpty
            from={data?.date_from ?? dateFrom}
            to={data?.date_to ?? dateTo}
            hint="الكشف يظهر بعد تطبيق بند مصروفه «كشف منفصل». جرّب توسيع الفترة."
          />
        ) : (
          <DataTable
            rows={rows}
            rowKey={(row) => `${row.employee_id}-${row.period_label}-${row.component_name}`}
            searchable
            searchPlaceholder="ابحث باسم الموظف"
            columns={[
              { key: "serial", header: "م", width: "3rem", align: "center", render: (row) => row.serial },
              { key: "name", header: "اسم الموظف", emphasis: "name", render: (row) => row.employee_name },
              { key: "basic", header: "الأساسي", numeric: true, render: (row) => fmtMoney(row.basic_salary) },
              { key: "input", header: inputLabel, numeric: true, render: (row) => row.input_value || "—" },
              { key: "amount", header: "المستحق", numeric: true, render: (row) => fmtMoney(row.amount) },
            ]}
            footer={
              <tr>
                <td colSpan={4}>الإجمالي ({data?.totals.count ?? 0} موظف)</td>
                <td className="num">{fmtMoney(data?.totals.amount ?? "0")}</td>
              </tr>
            }
          />
        )}
      </Card>

      {showPrint && data && (
        <ReportPrint
          docType={kind === "overtime" ? "overtime_sheet" : "allowance_sheet"}
          title={title}
          period={`${fmtDateDMY(data.date_from)} — ${fmtDateDMY(data.date_to)}`}
          sections={[
            {
              columns: ["م", "اسم الموظف", "الأساسي", inputLabel, "المستحق", "التوقيع"],
              rows: rows.map((row) => [
                String(row.serial),
                row.employee_name,
                fmtMoney(row.basic_salary),
                row.input_value || "",
                fmtMoney(row.amount),
                "",
              ]),
              totalRow: ["", `الإجمالي (${data.totals.count} موظف)`, "", "", fmtMoney(data.totals.amount), ""],
              numericFrom: 2,
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}

export function OvertimeSheetPage() {
  return <SeparateSheetPage kind="overtime" />;
}

export function AllowanceSheetPage() {
  return <SeparateSheetPage kind="allowance" />;
}
