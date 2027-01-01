import { useState } from "react";
import { Link } from "react-router-dom";
import { apiPost } from "../../api";
import { usePermissions } from "../../permissions";
import { Button } from "../../components/Button";
import { Card, ErrorBox, PageHeader } from "../../components/ui";
import { DateInput } from "../../components/DateInput";

/** فواتير الاشتراكات المستحقة: شاشة مستقلة (مش تاب جوه العقد) — تولّد دورات الفوترة كمسودات. */
function today(): string {
  const d = new Date();
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  return d.toISOString().slice(0, 10);
}

export function ServiceDuesPage() {
  const { hasPerm } = usePermissions();
  const canPost = hasPerm("services:post");
  const [dueDate, setDueDate] = useState(today());
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const generateDue = async () => {
    setError(null);
    setMessage(null);
    setBusy(true);
    try {
      const result = await apiPost<{
        created: unknown[];
        existing: number;
        errors: { contract_title: string; error: string }[];
      }>("/services/contracts/generate-due-invoices/", { as_of: dueDate });
      setMessage(
        `تم توليد ${result.created.length} فاتورة مسودة جديدة، و${result.existing} دورة موجودة من قبل` +
          (result.errors.length
            ? `، مع ${result.errors.length} خطأ: ${result.errors.map((e) => `${e.contract_title}: ${e.error}`).join(" | ")}`
            : "."),
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر توليد الفواتير المستحقة");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <PageHeader
        title="فواتير الاشتراكات المستحقة"
        subtitle="توليد دورات فوترة عقود الاشتراك كمسودات للمراجعة — لا تُرحّل تلقائيًا"
      />
      <div style={{ marginBottom: "0.75rem" }}>
        <Link className="btn btn-outline-secondary" to="/services/contracts">
          ← عقود الخدمة
        </Link>
      </div>
      <ErrorBox message={error} />
      {message && <div className="alert alert-success">{message}</div>}
      {canPost ? (
        <Card title="توليد الفواتير المستحقة">
          <div className="d-flex flex-wrap gap-2 align-items-end">
            <label className="field">
              <span>حتى تاريخ</span>
              <DateInput value={dueDate} onChange={(v) => setDueDate(v)} />
            </label>
            <Button variant="primary" type="button" disabled={busy} onClick={() => void generateDue()}>
              {busy ? "جارٍ التوليد…" : "توليد الفواتير المستحقة"}
            </Button>
            <span className="muted">تتولد كمسودات فقط، وتكرار التوليد لنفس الفترة لا يكرر الفاتورة.</span>
          </div>
        </Card>
      ) : (
        <Card title="توليد الفواتير المستحقة">
          <p className="muted" style={{ margin: 0 }}>
            التوليد متاح لمن لديه صلاحية الترحيل في موديول الخدمات.
          </p>
        </Card>
      )}
    </div>
  );
}
