// استيراد كشف بنك CSV + اقتراحات مطابقة تلقائية.
// المعاينة لا تحفظ شيئًا؛ الاستيراد يحفظ بنود كشف فقط (لا قيود)؛
// المطابقة لا تتم إلا بتأكيد المستخدم، وبند الكشف الواحد قد يُوزَّع
// على عدة قيود دفترية. المنسّق يركّب هذا المكوّن في صفحة المطابقة.
import { useState } from "react";
import { apiGet, apiPost, apiUploadForm, fmtMoney } from "../../api";
import { DataTable, Card, ErrorBox } from "../../components/ui";
import { fmtDateDMY } from "../../dates";
import { Button } from "../../components/Button";

interface PreviewRow {
  row_number: number;
  line_date: string;
  description: string;
  amount: string;
  reference: string;
  duplicate: boolean;
}
interface Preview {
  rows: PreviewRow[];
  errors: { row_number: number; error: string }[];
  duplicate_rows: number;
  persisted: boolean;
}
interface Candidate {
  journal_entry: number;
  entry_number: string;
  entry_date: string;
  proposed_amount: string;
  date_distance_days: number;
  exact_amount: boolean;
}
interface Proposal {
  statement_line: number;
  line_date: string;
  description: string;
  reference: string;
  unmatched_amount: string;
  candidates: Candidate[];
  group_proposal: { journal_entry: number; entry_number: string; amount: string }[] | null;
}

export function StatementImportPanel({
  reconciliationId,
  canEdit,
  onDone,
}: {
  reconciliationId: number;
  canEdit: boolean;
  onDone?: () => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [dateCol, setDateCol] = useState("التاريخ");
  const [descCol, setDescCol] = useState("البيان");
  const [amountCol, setAmountCol] = useState("المبلغ");
  const [debitCol, setDebitCol] = useState("");
  const [creditCol, setCreditCol] = useState("");
  const [refCol, setRefCol] = useState("المرجع");
  const [delimiter, setDelimiter] = useState(",");
  const [dateFormat, setDateFormat] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const base = `/reconciliation/reconciliations/${reconciliationId}`;

  const form = () => {
    const mapping: Record<string, string> = { date: dateCol, description: descCol, reference: refCol };
    if (debitCol || creditCol) {
      if (debitCol) mapping.debit = debitCol;
      if (creditCol) mapping.credit = creditCol;
    } else {
      mapping.amount = amountCol;
    }
    const fd = new FormData();
    if (file) fd.append("file", file);
    fd.append("mapping", JSON.stringify(mapping));
    fd.append("delimiter", delimiter);
    fd.append("date_format", dateFormat);
    return fd;
  };

  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر التنفيذ.");
    } finally {
      setBusy(false);
    }
  };

  const doPreview = () =>
    run(async () => {
      if (!file) throw new Error("اختر ملف CSV أولًا.");
      setPreview(await apiUploadForm<Preview>(`${base}/import-preview/`, form()));
    });

  const doImport = () =>
    run(async () => {
      if (!file) throw new Error("اختر ملف CSV أولًا.");
      const r = await apiUploadForm<{ imported: number; skipped_duplicates: number }>(
        `${base}/import-csv/`,
        form(),
      );
      setNote(`استُورد ${r.imported} بندًا، وتُخطّي ${r.skipped_duplicates} مكرر.`);
      setPreview(null);
      onDone?.();
    });

  const loadProposals = () =>
    run(async () => {
      const r = await apiGet<{ proposals: Proposal[] }>(`${base}/match-proposals/?window_days=10`);
      setProposals(r.proposals);
    });

  const confirmMatch = (line: number, allocations: { journal_entry: number; amount: string }[]) =>
    run(async () => {
      await apiPost(`${base}/confirm-match/`, { statement_line: line, allocations });
      setNote("أُكّدت المطابقة.");
      await loadProposals();
      onDone?.();
    });

  return (
    <Card title="استيراد كشف بنك CSV والمطابقة التلقائية">
      <div className="form-grid">
        <label className="field">
          <span>ملف الكشف (CSV)</span>
          <input type="file" accept=".csv,text/csv" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        </label>
        <label className="field"><span>عمود التاريخ</span><input value={dateCol} onChange={(e) => setDateCol(e.target.value)} /></label>
        <label className="field"><span>عمود البيان</span><input value={descCol} onChange={(e) => setDescCol(e.target.value)} /></label>
        <label className="field"><span>عمود المبلغ (موقَّع)</span><input value={amountCol} onChange={(e) => setAmountCol(e.target.value)} /></label>
        <label className="field"><span>أو عمود السحب (مدين)</span><input value={debitCol} onChange={(e) => setDebitCol(e.target.value)} /></label>
        <label className="field"><span>وعمود الإيداع (دائن)</span><input value={creditCol} onChange={(e) => setCreditCol(e.target.value)} /></label>
        <label className="field"><span>عمود المرجع</span><input value={refCol} onChange={(e) => setRefCol(e.target.value)} /></label>
        <label className="field"><span>الفاصل</span><input value={delimiter} onChange={(e) => setDelimiter(e.target.value)} /></label>
        <label className="field"><span>صيغة التاريخ (اختياري)</span><input value={dateFormat} onChange={(e) => setDateFormat(e.target.value)} placeholder="%d/%m/%Y" /></label>
        <div className="form-actions">
          <button className="btn" type="button" disabled={!canEdit || busy} onClick={doPreview}>معاينة (بلا حفظ)</button>
          <button className="btn btn-primary" type="button" disabled={!canEdit || busy} onClick={doImport}>استيراد</button>
          <button className="btn" type="button" disabled={busy} onClick={loadProposals}>اقتراحات المطابقة</button>
        </div>
      </div>
      {error && <ErrorBox message={error} />}
      {note && <div className="success-box">{note}</div>}
      {preview && (
        <>
          <p className="muted">
            {preview.rows.length} صفًا، منها {preview.duplicate_rows} مكرر (تاريخ+مبلغ+مرجع) سيُتخطّى،
            و{preview.errors.length} خطأ. المعاينة لم تحفظ شيئًا.
          </p>
          {preview.errors.map((e) => (
            <ErrorBox key={e.row_number} message={`صف ${e.row_number}: ${e.error}`} />
          ))}
          <DataTable
            tableClassName="table--mobile-cards"
            rows={preview.rows}
            rowKey={(_r, idx) => idx}
            columns={[
              {
                key: "c0",
                header: "التاريخ",
                render: (r) => fmtDateDMY(r.line_date),
              },
              {
                key: "c1",
                header: "البيان",
                render: (r) => r.description,
              },
              {
                key: "c2",
                header: "المبلغ",
                numeric: true,
                render: (r) => fmtMoney(r.amount),
              },
              {
                key: "c3",
                header: "المرجع",
                render: (r) => r.reference,
              },
              {
                key: "c4",
                header: "مكرر؟",
                render: (r) => r.duplicate ? "مكرر" : "—",
              },
            ]}
          />
        </>
      )}
      {proposals.map((p) => (
        <div key={p.statement_line}>
          <p>
            بند كشف {fmtDateDMY(p.line_date)} — {p.description} ({fmtMoney(p.unmatched_amount)})
            {p.reference ? ` — مرجع ${p.reference}` : ""}
          </p>
          {p.group_proposal && (
            <Button variant="primary" type="button" disabled={!canEdit || busy} onClick={() =>
                confirmMatch(p.statement_line, p.group_proposal!.map((g) => ({ journal_entry: g.journal_entry, amount: g.amount })))
              }
            >
              تأكيد المجموعة: {p.group_proposal.map((g) => `${g.entry_number} (${fmtMoney(g.amount)})`).join(" + ")}
            </Button>
          )}
          <DataTable
              tableClassName="table--mobile-cards"
              rowKey={(c) => c.journal_entry}
              emptyMessage="لا قيود مرشحة لهذا البند."
              columns={[
                {
                  key: "entry",
                  header: "القيد الدفتري",
                  text: true,
                  emphasis: "name",
                  render: (c) => c.entry_number,
                  secondary: (c) => (c.exact_amount ? "مبلغ مطابق" : null),
                },
                {
                  key: "date",
                  header: "تاريخه",
                  width: "7rem",
                  render: (c) => fmtDateDMY(c.entry_date),
                },
                {
                  key: "amount",
                  header: "المقترح",
                  align: "end",
                  width: "8rem",
                  render: (c) => fmtMoney(c.proposed_amount),
                },
                {
                  key: "distance",
                  header: "فرق الأيام",
                  align: "end",
                  width: "6.5rem",
                  render: (c) => c.date_distance_days,
                },
                {
                  key: "actions",
                  header: "إجراءات",
                  width: "6rem",
                  render: (c) => (
                    <button
                      className="btn btn-ghost"
                      type="button"
                      disabled={!canEdit || busy}
                      onClick={() =>
                        confirmMatch(p.statement_line, [
                          { journal_entry: c.journal_entry, amount: c.proposed_amount },
                        ])
                      }
                    >
                      تأكيد
                    </button>
                  ),
                },
              ]}
              rows={p.candidates}
            />
        </div>
      ))}
    </Card>
  );
}
