import { useState, type FormEvent } from "react";
import { apiDelete, apiGet, apiPost, fmtMoney, type Employee } from "../../api";
import { ErrorBox, Loading, useLoad,
  DataTable,
} from "../../components/ui";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { TableEmpty } from "../../components/TableEmpty";

// أفراد الأسرة + الأحداث التأمينية + المزايا — داخل ملف الموظف (فجوة HR 10).

interface FamilyMember {
  id: number;
  full_name: string;
  relationship: string;
  birth_date: string | null;
  is_dependent: boolean;
  national_id: string;
}

interface InsuranceEvent {
  id: number;
  action: string;
  event_date: string;
  insurance_wage_snapshot: string;
  notes: string;
}

interface Benefit {
  id: number;
  benefit_type: string;
  provider: string;
  monthly_cost: string;
  employee_share: string;
  is_active: boolean;
}

const RELATIONSHIPS: Record<string, string> = {
  spouse: "زوج/زوجة", son: "ابن", daughter: "ابنة", father: "أب", mother: "أم", other: "أخرى",
};
const INSURANCE_ACTIONS: Record<string, string> = {
  enroll: "اشتراك / تسجيل", wage_change: "تعديل أجر تأميني", suspend: "إيقاف مؤقت",
  resume: "استئناف", terminate: "إنهاء اشتراك",
};
const BENEFIT_TYPES: Record<string, string> = {
  medical: "تأمين طبي", life: "تأمين حياة", transport: "بدل نقل", meal: "بدل وجبات", other: "أخرى",
};

export default function EmployeeFamilyBenefits({ employee, canCreate, canDelete }: { employee: Employee; canCreate: boolean; canDelete: boolean }) {
  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const family = useLoad<FamilyMember[]>(() => apiGet(`/hr/employee-family-members/?employee=${employee.id}`), [employee.id, reloadKey]);
  const events = useLoad<InsuranceEvent[]>(() => apiGet(`/hr/employee-insurance-events/?employee=${employee.id}`), [employee.id, reloadKey]);
  const benefits = useLoad<Benefit[]>(() => apiGet(`/hr/employee-benefits/?employee=${employee.id}`), [employee.id, reloadKey]);

  const [famName, setFamName] = useState("");
  const [famRel, setFamRel] = useState("spouse");
  const [famBirth, setFamBirth] = useState("");
  const [famDependent, setFamDependent] = useState(false);
  const [famNationalId, setFamNationalId] = useState("");
  const [insAction, setInsAction] = useState("enroll");
  const [insDate, setInsDate] = useState(todayISO());
  const [insWage, setInsWage] = useState("");
  const [benType, setBenType] = useState("medical");
  const [benProvider, setBenProvider] = useState("");
  const [benCost, setBenCost] = useState("");
  const [benShare, setBenShare] = useState("0");

  const run = async (fn: () => Promise<unknown>) => {
    setError(null);
    setBusy(true);
    try {
      await fn();
      setReloadKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر الحفظ");
    } finally {
      setBusy(false);
    }
  };

  const submitFamily = (e: FormEvent) => {
    e.preventDefault();
    if (!canCreate) return;
    void run(async () => {
      await apiPost("/hr/employee-family-members/", {
        employee: employee.id, full_name: famName, relationship: famRel,
        birth_date: famBirth || null, is_dependent: famDependent, national_id: famNationalId,
      });
      setFamName(""); setFamBirth(""); setFamNationalId(""); setFamDependent(false);
    });
  };

  const submitInsurance = (e: FormEvent) => {
    e.preventDefault();
    if (!canCreate) return;
    void run(async () => {
      await apiPost("/hr/employee-insurance-events/", {
        employee: employee.id, action: insAction, event_date: insDate,
        insurance_wage_snapshot: insWage === "" ? null : Number(insWage),
      });
    });
  };

  const submitBenefit = (e: FormEvent) => {
    e.preventDefault();
    if (!canCreate) return;
    void run(async () => {
      await apiPost("/hr/employee-benefits/", {
        employee: employee.id, benefit_type: benType, provider: benProvider,
        monthly_cost: Number(benCost), employee_share: Number(benShare),
      });
      setBenProvider(""); setBenCost(""); setBenShare("0");
    });
  };

  return (
    <>
      <ErrorBox message={error} />
      <h3 className="card-subtitle">أفراد الأسرة</h3>
      {family.loading ? <Loading /> : (
        <div className="table-wrap"><table className="table">
          <thead><tr><th>الاسم</th><th>الصلة</th><th>الميلاد</th><th>معال</th><th>الرقم القومي (مشفّر)</th>{canDelete && <th></th>}</tr></thead>
          <tbody>
              {(family.data ?? []).length === 0 && (
                <TableEmpty colSpan={6} text="لا توجد بيانات بعد." />
              )}
            {(family.data ?? []).map((m) => (
              <tr key={m.id}>
                <td>{m.full_name}</td><td>{RELATIONSHIPS[m.relationship] ?? m.relationship}</td>
                <td className="nowrap">{fmtDateDMY(m.birth_date)}</td><td>{m.is_dependent ? "نعم" : "لا"}</td><td>{m.national_id || "—"}</td>
                {canDelete && <td><button type="button" className="btn btn-sm" disabled={busy} onClick={() => { if (window.confirm("حذف فرد الأسرة؟ لا يمكن التراجع.")) void run(() => apiDelete(`/hr/employee-family-members/${m.id}/`)); }}>حذف</button></td>}
              </tr>
            ))}
          </tbody>
        </table></div>
      )}
      {canCreate && (
        <form className="form-grid" onSubmit={submitFamily}>
          <label className="field"><span>الاسم *</span><input value={famName} onChange={(e) => setFamName(e.target.value)} required /></label>
          <label className="field"><span>الصلة</span>
            <select value={famRel} onChange={(e) => setFamRel(e.target.value)}>
              {Object.entries(RELATIONSHIPS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select></label>
          <label className="field"><span>تاريخ الميلاد</span><DateInput value={famBirth} onChange={(v) => setFamBirth(v)} /></label>
          <label className="field"><span>الرقم القومي</span><input value={famNationalId} onChange={(e) => setFamNationalId(e.target.value)} /></label>
          <label className="field"><span>معال</span><input type="checkbox" checked={famDependent} onChange={(e) => setFamDependent(e.target.checked)} /></label>
          <div className="form-actions"><button className="btn btn-primary" type="submit" disabled={busy}>إضافة فرد أسرة</button></div>
        </form>
      )}

      <h3 className="card-subtitle">الأحداث التأمينية</h3>
      {events.loading ? <Loading /> : (
        <DataTable
          columns={[
            {
              key: "c1",
              header: "التاريخ",
              numeric: true,
              className: "nowrap",
              render: (ev) => fmtDateDMY(ev.event_date),
            },
            {
              key: "c2",
              header: "الإجراء",
              render: (ev) => INSURANCE_ACTIONS[ev.action] ?? ev.action,
            },
            {
              key: "c3",
              header: "الأجر التأميني وقت الحدث",
              numeric: true,
              render: (ev) => fmtMoney(ev.insurance_wage_snapshot),
            },
          ]}
          rows={events.data ?? []}
          rowKey={(ev) => ev.id}
          emptyMessage="لا توجد بيانات بعد."
/>
      )}
      {canCreate && (
        <form className="form-grid" onSubmit={submitInsurance}>
          <label className="field"><span>الإجراء</span>
            <select value={insAction} onChange={(e) => setInsAction(e.target.value)}>
              {Object.entries(INSURANCE_ACTIONS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select></label>
          <label className="field"><span>التاريخ *</span><DateInput value={insDate} onChange={(v) => setInsDate(v)} required /></label>
          <label className="field"><span>الأجر التأميني (فارغ = الحالي)</span><input type="number" step="0.01" min="0" value={insWage} onChange={(e) => setInsWage(e.target.value)} /></label>
          <div className="form-actions"><button className="btn btn-primary" type="submit" disabled={busy}>تسجيل حدث تأميني</button></div>
        </form>
      )}

      <h3 className="card-subtitle">المزايا</h3>
      {benefits.loading ? <Loading /> : (
        <div className="table-wrap"><table className="table">
          <thead><tr><th>النوع</th><th>المقدّم</th><th className="num">التكلفة الشهرية</th><th className="num">حصة الموظف</th><th>نشطة</th>{canDelete && <th></th>}</tr></thead>
          <tbody>
              {(benefits.data ?? []).length === 0 && (
                <TableEmpty colSpan={6} text="لا توجد بيانات بعد." />
              )}
            {(benefits.data ?? []).map((b) => (
              <tr key={b.id}>
                <td>{BENEFIT_TYPES[b.benefit_type] ?? b.benefit_type}</td><td>{b.provider || "—"}</td>
                <td className="num">{fmtMoney(b.monthly_cost)}</td><td className="num">{fmtMoney(b.employee_share)}</td><td>{b.is_active ? "نعم" : "لا"}</td>
                {canDelete && <td><button type="button" className="btn btn-sm" disabled={busy} onClick={() => { if (window.confirm("حذف المزية؟ لا يمكن التراجع، والمزايا تدخل في حساب المرتب.")) void run(() => apiDelete(`/hr/employee-benefits/${b.id}/`)); }}>حذف</button></td>}
              </tr>
            ))}
          </tbody>
        </table></div>
      )}
      {canCreate && (
        <form className="form-grid" onSubmit={submitBenefit}>
          <label className="field"><span>النوع</span>
            <select value={benType} onChange={(e) => setBenType(e.target.value)}>
              {Object.entries(BENEFIT_TYPES).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select></label>
          <label className="field"><span>الشركة / المقدّم</span><input value={benProvider} onChange={(e) => setBenProvider(e.target.value)} /></label>
          <label className="field"><span>التكلفة الشهرية *</span><input type="number" step="0.01" min="0" value={benCost} onChange={(e) => setBenCost(e.target.value)} required /></label>
          <label className="field"><span>حصة الموظف</span><input type="number" step="0.01" min="0" value={benShare} onChange={(e) => setBenShare(e.target.value)} /></label>
          <div className="form-actions"><button className="btn btn-primary" type="submit" disabled={busy}>إضافة ميزة</button></div>
        </form>
      )}
    </>
  );
}
