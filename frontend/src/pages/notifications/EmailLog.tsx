import { useState, type FormEvent } from "react";
import { apiGet, apiPost, companyIdOf } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { fmtDateTimeDMY } from "../../dates";
import { Button } from "../../components/Button";
import { TableEmpty } from "../../components/TableEmpty";

function asList<T>(data: T[] | { results?: T[] } | null): T[] {
  if (!data) return [];
  if (Array.isArray(data)) return data;
  return data.results ?? [];
}

interface EmailLogRow {
  id: number;
  to: string;
  subject: string;
  event: string;
  status: string;
  status_display: string;
  error: string;
  created_at: string;
}

export default function EmailLogPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const canManage = hasPerm("notifications:manage");

  const [to, setTo] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  const logs = useLoad<EmailLogRow[]>(
    () => apiGet<EmailLogRow[] | { results: EmailLogRow[] }>(`/notifications/logs/?company=${companyId}`).then(asList),
    [companyId],
  );

  if (!canManage && !hasPerm("notifications:view")) {
    return (
      <div>
        <PageHeader title="سجل البريد" />
        <ErrorBox message="هذه الصفحة للإدارة فقط." />
      </div>
    );
  }
  if (logs.loading) return <Loading label="جارٍ تحميل سجل البريد…" />;
  if (logs.error)
    return (
      <div>
        <PageHeader title="سجل البريد" />
        <ErrorBox message={logs.error} />
      </div>
    );

  const onSendTest = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    setNotice(null);
    if (!to.includes("@")) {
      setFormError("أدخل بريدًا إلكترونيًا صحيحًا.");
      return;
    }
    setSending(true);
    try {
      await apiPost("/notifications/logs/send-test/", { to: to.trim() });
      setNotice(`أُرسلت رسالة الاختبار إلى ${to.trim()} — راجع سجل البريد أدناه.`);
      const fresh = await apiGet<EmailLogRow[] | { results: EmailLogRow[] }>(
        `/notifications/logs/?company=${companyId}`,
      ).then(asList);
      logs.setData(fresh);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر الإرسال.");
    } finally {
      setSending(false);
    }
  };

  const rows = logs.data ?? [];
  return (
    <div>
      <PageHeader title="سجل البريد" subtitle="كل رسالة بريد أرسلها النظام — نجاحها أو فشلها — مع إرسال رسالة اختبار للتأكد من SMTP." />
      {formError && <ErrorBox message={formError} />}
      {notice && <div className="alert alert-success">{notice}</div>}

      {canManage && (
        <Card title="رسالة اختبار">
          <form onSubmit={onSendTest} className="form-grid">
            <label>
              البريد المستلم
              <input type="email" value={to} onChange={(e) => setTo(e.target.value)} dir="ltr" />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={sending}>
                {sending ? "جارٍ الإرسال…" : "إرسال رسالة اختبار"}
              </Button>
            </div>
          </form>
        </Card>
      )}

      <Card title={`الرسائل (${rows.length})`}>
        <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>إلى</th>
              <th>الموضوع</th>
              <th>الحدث</th>
              <th>الحالة</th>
              <th>الوقت</th>
            </tr>
          </thead>
          <tbody>
              {rows.length === 0 && (
                <tr>
                  <TableEmpty colSpan={5} text="لا توجد بيانات بعد." />
                </tr>
              )}
            {rows.map((r) => (
              <tr key={r.id}>
                <td dir="ltr">{r.to}</td>
                <td>{r.subject}</td>
                <td>{r.event || "—"}</td>
                <td>
                  {r.status_display}
                  {r.status === "FAILED" && r.error ? <div className="muted small">{r.error}</div> : null}
                </td>
                <td className="nowrap">{fmtDateTimeDMY(r.created_at)}</td>
              </tr>
            ))}
            {rows.length === 0 && (
              <tr>
                <td colSpan={5} className="muted">
                  لم تُرسَل أي رسالة بعد.
                </td>
              </tr>
            )}
          </tbody>
        </table>
        </div>
      </Card>
    </div>
  );
}
