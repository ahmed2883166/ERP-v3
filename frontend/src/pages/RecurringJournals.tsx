// القيود المتكررة (ه١): قوالب تولّد قيدًا في مواعيدها — مسودة يراجعها
// المحاسب ويُرحّلها، إلا ما اختار له «ترحيل تلقائي».
import { useState } from "react";
import { apiGet, apiPost, companyIdOf } from "../api";
import { Button } from "../components/Button";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { DateInput } from "../components/DateInput";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";

type TemplateLine = { id?: number; account: number; account_code?: string; side: "debit" | "credit"; amount: string; note?: string };
type Template = {
  id: number;
  name: string;
  description: string;
  frequency: "weekly" | "monthly";
  start_date: string;
  end_date: string | null;
  day_of_month: number | null;
  auto_post: boolean;
  is_active: boolean;
  last_generated_on: string | null;
  lines: TemplateLine[];
};
type Account = { id: number; code: string; name_ar: string };

type DraftLine = { account: string; side: "debit" | "credit"; amount: string };

export default function RecurringJournalsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user) ?? 0;
  const canEdit = hasPerm("accounting:edit");
  const canPost = hasPerm("accounting:post");

  const templates = useLoad<Template[]>(
    () => apiGet<Template[]>(`/accounting/recurring-journals/?company=${companyId}`),
    [companyId],
  );
  const accounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    [companyId],
  );

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [frequency, setFrequency] = useState<"monthly" | "weekly">("monthly");
  const [startDate, setStartDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [endDate, setEndDate] = useState("");
  const [dayOfMonth, setDayOfMonth] = useState("1");
  const [autoPost, setAutoPost] = useState(false);
  const [lines, setLines] = useState<DraftLine[]>([
    { account: "", side: "debit", amount: "" },
    { account: "", side: "credit", amount: "" },
  ]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);

  const rows = templates.data ?? [];

  const reload = async () => {
    templates.setData(await apiGet<Template[]>(`/accounting/recurring-journals/?company=${companyId}`));
  };

  const save = async () => {
    setError(null);
    setFlash(null);
    setBusy(true);
    try {
      await apiPost("/accounting/recurring-journals/", {
        company: companyId,
        name,
        description,
        frequency,
        start_date: startDate,
        end_date: endDate || null,
        day_of_month: frequency === "monthly" ? Number(dayOfMonth) : null,
        auto_post: autoPost,
        lines: lines
          .filter((line) => line.account && line.amount)
          .map((line) => ({ account: Number(line.account), side: line.side, amount: line.amount })),
      });
      setName("");
      setDescription("");
      setLines([
        { account: "", side: "debit", amount: "" },
        { account: "", side: "credit", amount: "" },
      ]);
      await reload();
      setFlash("تم حفظ القالب.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر الحفظ");
    } finally {
      setBusy(false);
    }
  };

  const generate = async (template: Template) => {
    setError(null);
    setFlash(null);
    setBusy(true);
    try {
      const result = await apiPost<{ created: unknown[]; skipped: { reason: string }[] }>(
        `/accounting/recurring-journals/${template.id}/generate/?company=${companyId}`,
        {},
      );
      setFlash(
        result.skipped.length
          ? `لم يُولَّد شيء: ${result.skipped[0].reason}`
          : `أُنشئ ${result.created.length} قيدًا — راجعها في القيود اليومية ثم رحّلها.`,
      );
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر التوليد");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <PageHeader title="القيود المتكررة" subtitle="قالب قيد يتكرر شهريًا أو أسبوعيًا — يُولَّد مسودة يراجعها المحاسب" />
      <ErrorBox message={error} />
      {flash && <div className="alert alert-success">{flash}</div>}

      <Card title="القوالب">
        {templates.loading && rows.length === 0 ? (
          <Loading />
        ) : rows.length === 0 ? (
          <p className="muted">لا قوالب بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table table--compact">
              <thead>
                <tr>
                  <th>القالب</th>
                  <th>الدورية</th>
                  <th>البداية</th>
                  <th>آخر توليد</th>
                  <th>الترحيل</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {rows.map((template) => (
                  <tr key={template.id}>
                    <td>{template.name}</td>
                    <td>{template.frequency === "monthly" ? `شهري — يوم ${template.day_of_month ?? "—"}` : "أسبوعي"}</td>
                    <td>{template.start_date}</td>
                    <td>{template.last_generated_on || "—"}</td>
                    <td>{template.auto_post ? "تلقائي" : "مسودة"}</td>
                    <td>
                      {canPost && (
                        <Button variant="outline-secondary" size="sm" type="button" disabled={busy} onClick={() => void generate(template)}>
                          توليد المستحق
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {canEdit && (
        <Card title="قالب جديد">
          <form
            className="form-grid"
            onSubmit={(event) => {
              event.preventDefault();
              void save();
            }}
          >
            <label className="field">
              <span>الاسم *</span>
              <input value={name} onChange={(e) => setName(e.target.value)} required />
            </label>
            <label className="field">
              <span>بيان القيد</span>
              <input value={description} onChange={(e) => setDescription(e.target.value)} />
            </label>
            <label className="field">
              <span>الدورية</span>
              <select value={frequency} onChange={(e) => setFrequency(e.target.value as "monthly" | "weekly")}>
                <option value="monthly">شهري</option>
                <option value="weekly">أسبوعي</option>
              </select>
            </label>
            <label className="field">
              <span>تاريخ البداية</span>
              <DateInput value={startDate} onChange={setStartDate} required withPicker />
            </label>
            <label className="field">
              <span>تاريخ النهاية</span>
              <DateInput value={endDate} onChange={setEndDate} withPicker />
            </label>
            {frequency === "monthly" && (
              <label className="field">
                <span>يوم الشهر</span>
                <input value={dayOfMonth} onChange={(e) => setDayOfMonth(e.target.value)} inputMode="numeric" />
              </label>
            )}
            <label className="field" style={{ flexDirection: "row", alignItems: "center", gap: "0.4rem" }}>
              <input type="checkbox" checked={autoPost} onChange={(e) => setAutoPost(e.target.checked)} />
              <span>ترحيل تلقائي (بدون مراجعة)</span>
            </label>
          </form>

          <div className="table-wrap" style={{ marginTop: "0.75rem" }}>
            <table className="table table--compact">
              <thead>
                <tr>
                  <th>الحساب</th>
                  <th>الاتجاه</th>
                  <th>المبلغ</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {lines.map((line, index) => (
                  <tr key={index}>
                    <td>
                      <select
                        value={line.account}
                        onChange={(e) => {
                          const next = [...lines];
                          next[index] = { ...line, account: e.target.value };
                          setLines(next);
                        }}
                      >
                        <option value="">— اختر —</option>
                        {(accounts.data ?? []).map((account) => (
                          <option key={account.id} value={account.id}>
                            {account.code} — {account.name_ar}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <select
                        value={line.side}
                        onChange={(e) => {
                          const next = [...lines];
                          next[index] = { ...line, side: e.target.value as "debit" | "credit" };
                          setLines(next);
                        }}
                      >
                        <option value="debit">مدين</option>
                        <option value="credit">دائن</option>
                      </select>
                    </td>
                    <td>
                      <input
                        value={line.amount}
                        inputMode="decimal"
                        onChange={(e) => {
                          const next = [...lines];
                          next[index] = { ...line, amount: e.target.value };
                          setLines(next);
                        }}
                      />
                    </td>
                    <td>
                      <Button
                        variant="outline-danger"
                        size="sm"
                        type="button"
                        onClick={() => setLines(lines.filter((_, i) => i !== index))}
                      >
                        حذف
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div style={{ display: "flex", gap: "0.5rem", marginTop: "0.5rem" }}>
            <Button
              variant="outline-secondary"
              size="sm"
              type="button"
              onClick={() => setLines([...lines, { account: "", side: "debit", amount: "" }])}
            >
              + سطر
            </Button>
            <Button size="sm" type="button" disabled={busy} onClick={() => void save()}>
              حفظ القالب
            </Button>
          </div>
        </Card>
      )}
    </div>
  );
}
