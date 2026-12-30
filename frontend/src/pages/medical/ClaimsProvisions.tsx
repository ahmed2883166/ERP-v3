import { useState, type FormEvent } from "react";
import { fmtMoney, medicalApi, type ClaimsProvision } from "../../api";
import { usePermissions } from "../../permissions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { Button } from "../../components/Button";
import { fmtDateDMY } from "../../dates";
import { useMedicalLookups, today } from "./shared";
import { DateInput } from "../../components/DateInput";

/** مخصص مطالبات التأمين (2150): تقدير يقابل ذمم التأمين المفتوحة (1120). */
export default function ClaimsProvisionsPage() {
  const { hasPerm } = usePermissions();
  const canPost = hasPerm("medical:post");
  const { companyId } = useMedicalLookups();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [asOfDate, setAsOfDate] = useState(today());
  const [pct, setPct] = useState("10");
  const [notes, setNotes] = useState("");

  const rows = useLoad<ClaimsProvision[]>(
    () => medicalApi.claimsProvisions.list(companyId ?? 0),
    [companyId],
  );

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canPost) return;
    setError(null);
    setBusy(true);
    try {
      await medicalApi.claimsProvisions.create({
        as_of_date: asOfDate,
        pct: Number(pct || 0),
        notes: notes || "",
      });
      rows.setData(await medicalApi.claimsProvisions.list(companyId ?? 0));
      setNotes("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر ترحيل المخصص");
    } finally {
      setBusy(false);
    }
  };

  const latest = (rows.data ?? [])[0];

  return (
    <div>
      <PageHeader
        title="مخصص مطالبات التأمين"
        subtitle="تقدير المطالبات المشكوك في تحصيلها: مدين مصروف المخصص / دائن 2150 — والفرق وحده يُرحَّل عند إعادة التقدير"
      />
      {error && <ErrorBox message={error} />}
      {canPost && (
        <Card title="تقدير المخصص">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>بتاريخ *</span>
              <DateInput value={asOfDate} onChange={setAsOfDate} required />
            </label>
            <label className="field">
              <span>النسبة % *</span>
              <input type="number" step="0.01" min="0" max="100" value={pct} onChange={(e) => setPct(e.target.value)} required />
            </label>
            <label className="field">
              <span>ملاحظات</span>
              <input value={notes} onChange={(e) => setNotes(e.target.value)} />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={busy}>
                {busy ? "جارٍ الترحيل…" : "ترحيل المخصص"}
              </Button>
            </div>
          </form>
        </Card>
      )}
      {rows.loading && <Loading />}
      {rows.error && <ErrorBox message={rows.error} />}
      <Card
        title={
          latest
            ? `التقديرات — آخر مخصص مستهدف ${fmtMoney(latest.target_amount)}`
            : "التقديرات"
        }
      >
        <DataTable
          rows={rows.data ?? []}
          rowKey={(row) => row.id}
          tableClassName="table--mobile-cards"
          emptyMessage="لا توجد تقديرات بعد."
          columns={[
            { key: "date", header: "بتاريخ", date: true, render: (row) => fmtDateDMY(row.as_of_date) },
            { key: "basis", header: "ذمم التأمين المفتوحة", numeric: true, render: (row) => fmtMoney(row.basis_amount) },
            { key: "pct", header: "النسبة", numeric: true, render: (row) => `${row.pct}%` },
            { key: "target", header: "المخصص المستهدف", numeric: true, emphasis: "total", render: (row) => fmtMoney(row.target_amount) },
            { key: "posted", header: "الفرق المرحّل", numeric: true, render: (row) => fmtMoney(row.posted_amount) },
            { key: "notes", header: "ملاحظات", text: true, render: (row) => row.notes || "—" },
          ]}
        />
      </Card>
    </div>
  );
}
