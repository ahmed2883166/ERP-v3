import { useState, type FormEvent } from "react";
import { fmtMoney, medicalApi, type MedicalPackage, type PatientPackage } from "../../api";
import { usePermissions } from "../../permissions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { Button } from "../../components/Button";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { fmtDateDMY } from "../../dates";
import { PACKAGE_STATUS_AR, StatusPill, useMedicalLookups, today } from "./shared";
import { DateInput } from "../../components/DateInput";

/** باقات المرضى: البيع والرصيد المتبقي لكل مريض وعكس البيع. */
export default function PatientPackagesPage() {
  // القيد المفتوح: معرّفه وعنوانه — الباقة لها قيد بيع وقيد تسوية، والتمييز
  // مطلوب وإلا فتح المستخدم قيدًا وهو يظن أنه الآخر.
  const [journalFor, setJournalFor] = useState<{ id: number; title: string } | null>(null);

  const { hasPerm } = usePermissions();
  const canSell = hasPerm("medical:create");
  const canReverse = hasPerm("medical:reverse");
  // التسوية تُرحّل قيودًا: نفس صلاحية الترحيل الطبي.
  const canSettleExpired = hasPerm("medical:post");
  const { companyId, patients, branches, treasury } = useMedicalLookups();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [patientId, setPatientId] = useState("");
  const [packageId, setPackageId] = useState("");
  const [branchId, setBranchId] = useState("");
  const [treasuryId, setTreasuryId] = useState("");
  const [purchaseDate, setPurchaseDate] = useState(today());
  // نتيجة آخر تسوية جماعية — صفر يعني «مفيش باقة منتهية بمتبقٍّ» وده خبر مقصود.
  const [settled, setSettled] = useState<number | null>(null);

  const packages = useLoad<MedicalPackage[]>(
    () => medicalApi.packages.list(companyId ?? 0, { activeOnly: true }),
    [companyId],
  );
  const sales = useLoad<PatientPackage[]>(
    () => medicalApi.patientPackages.list(companyId ?? 0),
    [companyId],
  );

  const refresh = async () => {
    sales.setData(await medicalApi.patientPackages.list(companyId ?? 0));
  };

  const sell = async (e: FormEvent) => {
    e.preventDefault();
    if (!canSell) return;
    setError(null);
    setBusy(true);
    try {
      await medicalApi.patientPackages.sell({
        branch: Number(branchId || branches.data?.[0]?.id || 0),
        patient: Number(patientId),
        package: Number(packageId),
        treasury_account: Number(treasuryId || treasury.data?.[0]?.id || 0),
        purchase_date: purchaseDate,
      });
      setPatientId("");
      setPackageId("");
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر بيع الباقة");
    } finally {
      setBusy(false);
    }
  };

  // الباقة المنتهية بمتبقٍّ كانت تبقى التزامًا على 2145 للأبد: لا استهلاك
  // بعد الانتهاء، ولا عكس لبيع فيه استهلاك، ولا مسار للتخلص من المتبقي.
  // الزر يشغّل نفس خدمة أمر الإدارة (سياسة الشركة: اعتراف إيراد على 4315).
  const settleExpired = async () => {
    if (!canSettleExpired) return;
    const ok = window.confirm(
      "تسوية كل الباقات المنتهية التي بقي لها رصيد؟\n" +
        "الأثر: يُعترف بالمتبقي إيرادًا على حساب «إيرادات باقات منتهية» (4315) " +
        "ويُصفَّر الالتزام (2145)، وتصير الباقة «منتهية» فلا تُستهلك ولا تُسوّى مرة ثانية.\n" +
        "لا يخرج نقد من الخزينة، والشركات على سياسة «بلا قيد» لا يُسوّى لها شيء.",
    );
    if (!ok) return;
    setError(null);
    setSettled(null);
    setBusy(true);
    try {
      const result = await medicalApi.patientPackages.settleExpired();
      setSettled(result.settled);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّرت تسوية الباقات المنتهية");
    } finally {
      setBusy(false);
    }
  };

  const reverse = async (row: PatientPackage) => {
    const reason = window.prompt(`سبب عكس باقة ${row.number}؟`) ?? "";
    if (!reason.trim()) return;
    setError(null);
    try {
      await medicalApi.patientPackages.reverse(row.id, reason);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر عكس الباقة");
    }
  };

  return (
    <div>
      <PageHeader
        title="باقات المرضى"
        subtitle="الباقة المدفوعة مقدمًا: تُستهلك زيارة بزيارة، والباقي بالزيارات وقيمته يظهر للمريض"
      />
      {error && <ErrorBox message={error} />}
      {canSell && (
        <Card title="بيع باقة لمريض">
          <form className="form-grid" onSubmit={sell}>
            <label className="field">
              <span>المريض *</span>
              <select value={patientId} onChange={(e) => setPatientId(e.target.value)} required>
                <option value="">— اختر —</option>
                {(patients.data ?? []).map((p) => (
                  <option key={p.id} value={p.id}>{p.name}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>الباقة *</span>
              <select value={packageId} onChange={(e) => setPackageId(e.target.value)} required>
                <option value="">— اختر —</option>
                {(packages.data ?? []).map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name} — {p.visits_included} زيارة / {fmtMoney(p.price)}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>الفرع *</span>
              <select value={branchId} onChange={(e) => setBranchId(e.target.value)}>
                {(branches.data ?? []).map((b) => (
                  <option key={b.id} value={b.id}>{b.name}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>الخزينة *</span>
              <select value={treasuryId} onChange={(e) => setTreasuryId(e.target.value)}>
                {(treasury.data ?? []).map((t) => (
                  <option key={t.id} value={t.id}>{t.name}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>تاريخ الشراء</span>
              <DateInput value={purchaseDate} onChange={setPurchaseDate} />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={busy}>
                {busy ? "جارٍ الحفظ…" : "بيع الباقة"}
              </Button>
            </div>
          </form>
        </Card>
      )}
      {sales.loading && <Loading />}
      {sales.error && <ErrorBox message={sales.error} />}
      <Card title="الباقات المشتراة">
        {canSettleExpired && (
          <div className="row-actions no-print" style={{ marginBottom: "0.75rem" }}>
            <Button variant="outline-secondary" type="button" disabled={busy} onClick={() => void settleExpired()}>
              {busy ? "جارٍ التسوية…" : "تسوية الباقات المنتهية"}
            </Button>
            <span className="muted small">
              تُسوّى كل باقة انتهت صلاحيتها وبقي لها رصيد، حسب سياسة الشركة.
            </span>
          </div>
        )}
        {settled !== null && (
          <p className="muted small">
            {settled === 0
              ? "لا توجد باقات منتهية بمتبقٍّ تستحق التسوية الآن."
              : `سُوّيت ${settled} باقة منتهية — المتبقي أُثبت إيرادًا وصُفِّر الالتزام.`}
          </p>
        )}
        <DataTable
          rows={sales.data ?? []}
          rowKey={(row) => row.id}
          tableClassName="table--mobile-cards"
          emptyMessage="لا توجد باقات مشتراة بعد."
          columns={[
            // الاسم مرن وباقي الأعمدة بأعراض صريحة: بلا ذلك ضغط
            // table-layout:fixed عمودي المريض والباقة إلى ١٧px على ١٢٨٠،
            // واسم الباقة صار سطرًا ثانويًا تحت اسم المريض.
            {
              key: "patient",
              header: "المريض",
              emphasis: "name",
              render: (row) => row.patient_name ?? "—",
              secondary: (row) => `${row.number} — ${row.package_name ?? ""}`,
            },
            {
              key: "purchase",
              header: "الشراء",
              date: true,
              width: "6.5rem",
              render: (row) => fmtDateDMY(row.purchase_date),
            },
            {
              key: "remaining",
              header: "الباقي",
              numeric: true,
              emphasis: "total",
              width: "7.5rem",
              render: (row) => (
                // عزل الاتجاه: «9 من 10» كانت تُعرض مقلوبة («10 من 9»)
                // لأن الأرقام في سياق RTL تُقرأ من اليسار.
                <span dir="rtl" style={{ whiteSpace: "nowrap" }}>
                  {row.remaining_visits} من {row.visits_included}
                </span>
              ),
            },
            {
              key: "remaining_value",
              header: "قيمة الباقي",
              numeric: true,
              width: "8rem",
              render: (row) => fmtMoney(row.remaining_value),
            },
            {
              key: "status",
              header: "الحالة",
              width: "8rem",
              render: (row) => (
                <>
                  <StatusPill status={row.status} labels={PACKAGE_STATUS_AR} />
                  {row.journal_entry ? (
                    <div>
                      <JournalInlineLink
                        number={row.journal_number}
                        onClick={() =>
                          setJournalFor({ id: Number(row.journal_entry), title: "قيد بيع الباقة" })
                        }
                      />
                    </div>
                  ) : null}
                  {row.expiry_journal_entry ? (
                    <div>
                      <JournalInlineLink
                        number={row.expiry_journal_number}
                        onClick={() =>
                          setJournalFor({ id: Number(row.expiry_journal_entry), title: "قيد تسوية الباقة" })
                        }
                      />
                    </div>
                  ) : null}
                </>
              ),
            },
            {
              key: "actions",
              header: "إجراءات",
              width: "6rem",
              render: (row) =>
                canReverse && row.status !== "REVERSED" ? (
                  <Button plain type="button" onClick={() => reverse(row)}>
                    عكس
                  </Button>
                ) : null,
            },
          ]}
        />
        {journalFor && (
        <JournalEntryCard entryId={journalFor.id} title={journalFor.title} onClose={() => setJournalFor(null)} />
      )}
    </Card>
    </div>
  );
}
