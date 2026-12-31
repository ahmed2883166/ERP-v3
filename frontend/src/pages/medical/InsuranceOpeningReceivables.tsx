// ذمم التأمين الافتتاحية (البند ١٢): رصيد افتتاحي مستحق على كل شركة تأمين
// بتاريخ الافتتاح، يتخصم منه مع كل مطالبة/فاتورة تتغطى، ويظهر في أعمار الذمم
// تحت شركات التأمين — مش إيراد ولا تسوية تلقائية (قرار أحمد ٢٩/١٢).
// الشاشة تعرض الوثائق + أعمار الذمم مجمّعة لكل شركة من المتبقي الفعلي.
import { useMemo, useState, type FormEvent } from "react";
import { apiDelete, apiGet, apiPost, fmtMoney } from "../../api";
import { usePermissions } from "../../permissions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { Button } from "../../components/Button";
import { DateInput } from "../../components/DateInput";
import { JournalEntryCard } from "../../components/JournalEntryCard";
import { fmtDateDMY } from "../../dates";
import { useMedicalLookups, today } from "./shared";

interface OpeningReceivable {
  id: number;
  branch: number;
  patient: number;
  patient_name: string;
  insurance_company: string;
  policy_number: string;
  amount: string;
  collected_amount: string;
  remaining_amount: string;
  as_of_date: string;
  status: string;
  status_display: string;
  journal_entry: number | null;
  notes: string;
}

const STATUS_AR: Record<string, string> = {
  POSTED: "مرحّل",
  PARTIALLY_COLLECTED: "محصّل جزئيًا",
  SETTLED: "مسوّاة بالكامل",
  REVERSED: "معكوس",
};

/** أعمار الذمة: من تاريخ الرصيد حتى اليوم. */
function bucketOf(asOfDate: string): "d0_30" | "d31_60" | "d61_90" | "d90_plus" {
  const start = new Date(`${asOfDate}T00:00:00`).getTime();
  const days = Math.floor((Date.now() - start) / 86_400_000);
  if (days <= 30) return "d0_30";
  if (days <= 60) return "d31_60";
  if (days <= 90) return "d61_90";
  return "d90_plus";
}

export default function InsuranceOpeningReceivablesPage() {
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("medical:create");
  const canDelete = hasPerm("medical:delete");
  const { companyId, patients, branches } = useMedicalLookups();

  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [patientId, setPatientId] = useState("");
  const [insuranceCompany, setInsuranceCompany] = useState("");
  const [policyNumber, setPolicyNumber] = useState("");
  const [amount, setAmount] = useState("");
  const [asOfDate, setAsOfDate] = useState(today());
  const [branchId, setBranchId] = useState("");
  const [notes, setNotes] = useState("");
  const [openEntry, setOpenEntry] = useState<number | null>(null);

  const rows = useLoad<OpeningReceivable[]>(
    () => apiGet<OpeningReceivable[]>(`/medical/insurance-opening-receivables/?company=${companyId}`),
    [companyId],
  );

  const data = rows.data ?? [];

  // أعمار الذمم لكل شركة تأمين من المتبقي الفعلي — لا تسوية ولا إيراد.
  const aging = useMemo(() => {
    const map = new Map<
      string,
      { company: string; total: number; collected: number; remaining: number; d0_30: number; d31_60: number; d61_90: number; d90_plus: number }
    >();
    for (const row of data) {
      const key = row.insurance_company || "— بلا شركة —";
      const entry =
        map.get(key) ??
        { company: key, total: 0, collected: 0, remaining: 0, d0_30: 0, d31_60: 0, d61_90: 0, d90_plus: 0 };
      const remaining = Number(row.remaining_amount ?? 0);
      entry.total += Number(row.amount ?? 0);
      entry.collected += Number(row.collected_amount ?? 0);
      entry.remaining += remaining;
      if (row.status !== "SETTLED" && row.status !== "REVERSED") {
        entry[bucketOf(row.as_of_date)] += remaining;
      }
      map.set(key, entry);
    }
    return Array.from(map.values()).sort((a, b) => b.remaining - a.remaining);
  }, [data]);

  const totals = aging.reduce(
    (acc, row) => ({
      total: acc.total + row.total,
      collected: acc.collected + row.collected,
      remaining: acc.remaining + row.remaining,
    }),
    { total: 0, collected: 0, remaining: 0 },
  );

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await apiPost("/medical/insurance-opening-receivables/", {
        company: companyId,
        branch: Number(branchId || branches.data?.[0]?.id || 0),
        patient: Number(patientId),
        insurance_company: insuranceCompany,
        policy_number: policyNumber,
        amount: Number(amount || 0),
        as_of_date: asOfDate,
        notes,
      });
      setAmount("");
      setPolicyNumber("");
      setNotes("");
      rows.reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تسجيل الذمة الافتتاحية");
    } finally {
      setBusy(false);
    }
  };

  const remove = async (id: number) => {
    if (!window.confirm("حذف الذمة الافتتاحية؟ القيد المرحّل لا يُحذف — يُعكس أولًا.")) return;
    setError(null);
    try {
      await apiDelete(`/medical/insurance-opening-receivables/${id}/`);
      rows.reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حذف الذمة");
    }
  };

  return (
    <div>
      <PageHeader
        title="ذمم التأمين الافتتاحية"
        subtitle="رصيد افتتاحي مستحق على كل شركة تأمين — يُخصم مع كل مطالبة/فاتورة تتغطى، ويظهر في أعمار الذمم، ولا يُسجَّل إيرادًا ولا يُسوَّى تلقائيًا"
      />
      {error && <ErrorBox message={error} />}

      {canCreate && (
        <Card title="تسجيل ذمة افتتاحية">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>المريض *</span>
              <select value={patientId} onChange={(e) => setPatientId(e.target.value)} required>
                <option value="">— اختر المريض —</option>
                {(patients.data ?? []).map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>شركة التأمين *</span>
              <input value={insuranceCompany} onChange={(e) => setInsuranceCompany(e.target.value)} required />
            </label>
            <label className="field">
              <span>رقم الوثيقة</span>
              <input value={policyNumber} onChange={(e) => setPolicyNumber(e.target.value)} />
            </label>
            <label className="field">
              <span>المبلغ *</span>
              <input
                type="number"
                min="0"
                step="0.01"
                inputMode="decimal"
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span>تاريخ الرصيد *</span>
              <DateInput value={asOfDate} onChange={setAsOfDate} required ariaLabel="تاريخ الرصيد" />
            </label>
            <label className="field">
              <span>الفرع</span>
              <select value={branchId} onChange={(e) => setBranchId(e.target.value)}>
                <option value="">— الفرع الافتراضي —</option>
                {(branches.data ?? []).map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>ملاحظات</span>
              <input value={notes} onChange={(e) => setNotes(e.target.value)} />
            </label>
            <div style={{ display: "flex", alignItems: "end" }}>
              <Button type="submit" disabled={busy}>
                تسجيل الذمة
              </Button>
            </div>
          </form>
        </Card>
      )}

      <Card title="أعمار ذمم شركات التأمين">
        {rows.loading ? (
          <Loading />
        ) : aging.length === 0 ? (
          <p className="muted">لا ذمم تأمين افتتاحية مسجّلة.</p>
        ) : (
          <DataTable
            columns={[
              { key: "company", header: "شركة التأمين", text: true, render: (r) => r.company },
              { key: "total", header: "الرصيد الافتتاحي", numeric: true, render: (r) => fmtMoney(r.total) },
              { key: "collected", header: "المحصّل", numeric: true, render: (r) => fmtMoney(r.collected) },
              { key: "remaining", header: "المتبقي", numeric: true, render: (r) => <strong>{fmtMoney(r.remaining)}</strong> },
              { key: "d0_30", header: "٠–٣٠ يوم", numeric: true, render: (r) => fmtMoney(r.d0_30) },
              { key: "d31_60", header: "٣١–٦٠", numeric: true, render: (r) => fmtMoney(r.d31_60) },
              { key: "d61_90", header: "٦١–٩٠", numeric: true, render: (r) => fmtMoney(r.d61_90) },
              { key: "d90_plus", header: "أكثر من ٩٠", numeric: true, render: (r) => fmtMoney(r.d90_plus) },
            ]}
            rows={aging}
            rowKey={(r) => r.company}
            searchable={false}
          />
        )}
      </Card>

      <p className="small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem", margin: "0.35rem 0 1rem" }}>
        <span>إجمالي الأعمار:</span>
        <span>الرصيد الافتتاحي <strong>{fmtMoney(totals.total)}</strong></span>
        <span>المحصّل <strong>{fmtMoney(totals.collected)}</strong></span>
        <span>المتبقي <strong>{fmtMoney(totals.remaining)}</strong></span>
      </p>

      <Card title="الوثائق">
        {rows.loading ? (
          <Loading />
        ) : data.length === 0 ? (
          <p className="muted">لا وثائق بعد.</p>
        ) : (
          <DataTable
            columns={[
              { key: "date", header: "تاريخ الرصيد", date: true, render: (r) => fmtDateDMY(r.as_of_date) },
              { key: "patient", header: "المريض", text: true, render: (r) => r.patient_name },
              {
                key: "company",
                header: "شركة التأمين",
                text: true,
                render: (r) => (
                  <>
                    {r.insurance_company}
                    {r.policy_number ? <div className="muted small">وثيقة {r.policy_number}</div> : null}
                  </>
                ),
              },
              { key: "amount", header: "المبلغ", numeric: true, render: (r) => fmtMoney(r.amount) },
              { key: "remaining", header: "المتبقي", numeric: true, render: (r) => fmtMoney(r.remaining_amount) },
              { key: "status", header: "الحالة", render: (r) => r.status_display || STATUS_AR[r.status] || r.status },
              {
                key: "entry",
                header: "القيد",
                render: (r) =>
                  r.journal_entry ? (
                    <Button variant="outline-secondary" size="sm" type="button" onClick={() => setOpenEntry(r.journal_entry)}>
                      فتح
                    </Button>
                  ) : (
                    <span className="muted">—</span>
                  ),
              },
              ...(canDelete
                ? [
                    {
                      key: "actions",
                      header: "",
                      render: (r: OpeningReceivable) => (
                        <Button variant="outline-danger" size="sm" type="button" onClick={() => remove(r.id)}>
                          حذف
                        </Button>
                      ),
                    },
                  ]
                : []),
            ]}
            rows={data}
            rowKey={(r) => r.id}
            wrapClassName="table-wrap--scroll"
          />
        )}
      </Card>

      {openEntry !== null && (
        <Card title="قيد الذمة الافتتاحية">
          <JournalEntryCard entryId={openEntry} onClose={() => setOpenEntry(null)} />
        </Card>
      )}
    </div>
  );
}
