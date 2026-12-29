// كشف حساب موحّد — شاشة واحدة بنوع الطرف.
//
// قبل كده كان فيه ٤ شاشات منفصلة لنفس الوظيفة (كشف حساب عميل/مورد ·
// مقاول باطن · مريض · الكشف السنوي للموظف). اتوحدوا (٢٧/١٢) في مسار واحد
// `/reports/statement` — وكل نوع بيعرض نفس الشاشة القديمة بمكوّنها ونفس
// الـAPI (مفيش حساب موازي ولا عمود ناقص). التابات بتظهر حسب صلاحية
// موديول كل نوع، فمستخدم مالوش صلاحية الطبي مايشوفش تاب المريض.
import { useState } from "react";
import { Card, PageHeader } from "../../components/ui";
import { usePermissions } from "../../permissions";
import { oneOfParam } from "../../deepLink";
import { PartnerStatementPage } from "./PartnerStatement";
import { SubcontractorStatementPage } from "./SubcontractorStatement";
import { PatientStatementPage } from "./PatientStatement";
import AnnualLedgerPage from "../hr/AnnualLedger";

type PartyType = "partner" | "subcontractor" | "patient" | "employee";

const PARTY_KEYS = ["partner", "subcontractor", "patient", "employee"] as const;

const PARTY_TABS: { key: PartyType; label: string; perm: string }[] = [
  { key: "partner", label: "عميل / مورد", perm: "partners:view" },
  { key: "subcontractor", label: "مقاول باطن", perm: "contracting:view" },
  { key: "patient", label: "مريض", perm: "medical:view" },
  { key: "employee", label: "موظف", perm: "hr:view" },
];

export function StatementPage() {
  const { hasPerm } = usePermissions();
  const visible = PARTY_TABS.filter((tab) => hasPerm(tab.perm));
  // `?party=` من الرابط: بنود القوائم القديمة (الكشف السنوي للموظف وغيره)
  // بقت كلها على المسار ده، فلازم الرابط يفتح نوعه الصح — وإلا مستخدم HR
  // يفتح البند ويلاقي كشف عميل.
  const linked = oneOfParam<PartyType>("party", PARTY_KEYS, visible[0]?.key ?? "partner");
  const [party, setParty] = useState<PartyType>(linked);
  const active = visible.some((tab) => tab.key === party) ? party : (visible[0]?.key ?? "partner");

  return (
    <div>
      <PageHeader
        title="كشف حساب"
        subtitle="اختر نوع الطرف — كل نوع بيعرض حركاته وأرصدته من نفس مصدره المعتاد"
      />
      <Card title="نوع الطرف">
        <div className="tabs" role="tablist" aria-label="نوع الطرف">
          {visible.map((tab) => (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={active === tab.key}
              className={`btn btn-sm ${active === tab.key ? "btn-primary" : "btn-outline-secondary"}`}
              onClick={() => setParty(tab.key)}
            >
              {tab.label}
            </button>
          ))}
        </div>
        {visible.length === 0 && (
          <p className="muted">مالكش صلاحية عرض كشوف الحساب في أي موديول.</p>
        )}
      </Card>
      <div data-party={active}>
        {active === "partner" && <PartnerStatementPage embedded />}
        {active === "subcontractor" && <SubcontractorStatementPage embedded />}
        {active === "patient" && <PatientStatementPage embedded />}
        {active === "employee" && <AnnualLedgerPage embedded />}
      </div>
    </div>
  );
}
