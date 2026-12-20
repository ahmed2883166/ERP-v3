import { useRef, useState } from "react";
import {
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
  type AccountingPeriod,
  type ClosingPreview,
  type FiscalYear,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { fmtDateDMY } from "../dates";
import { plKindAr } from "../labels";
import {
  Card,
  DocumentStatusBadge,
  ErrorBox,
  Loading,
  PageHeader,
  useLoad,
} from "../components/ui";
import { DateInput } from "../components/DateInput";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";

/**
 * السنوات المالية وإقفال السنة:
 * - قائمة السنوات مع حالتها (مفتوحة/مقفلة).
 * - معاينة الإقفال قبل التأكيد: فحص ما قبل الإقفال يعرض كل الموانع
 *   (قيود مسودة، فواتير بانتظار الاعتماد، مستندات غير مرحّلة داخل
 *   السنة) — ولا يمكن تأكيد الإقفال ما دام مانع واحد قائمًا.
 * - بعد الإقفال تظهر نتيجة القيد (رقم قيد الإقفال)؛ وعكس قيد الإقفال
 *   يعيد فتح السنة.
 */
export default function FiscalYearsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyWide = hasPerm("core:branch_all");
  const canPreviewClose = hasPerm("accounting:view") && companyWide;
  const canClose = hasPerm("accounting:post") && companyWide;
  const canCreate = hasPerm("accounting:create") && companyWide;
  const companyId = companyIdOf(user);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [preview, setPreview] = useState<ClosingPreview | null>(null);
  // المعاينة المعروضة تخص أي سنة: الإقفال يتحقق منها قبل الإرسال، فلا
  // يُقفل سنة بمعاينة سنة أخرى.
  const [previewForId, setPreviewForId] = useState<number | null>(null);
  // تسلسل طلبات المعاينة: رد متأخر لسنة سابقة كان يطمس معاينة السنة المختارة.
  const previewSeq = useRef(0);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [creatingYear, setCreatingYear] = useState(false);
  const [createYearError, setCreateYearError] = useState<string | null>(null);
  const [createYearForm, setCreateYearForm] = useState({ name: "", start_date: "", end_date: "" });
  const [reloadKey, setReloadKey] = useState(0);

  // فترات الشهر: قفل الفترة يمنع أي ترحيل بتاريخ داخلها، فالتحكم فيه
  // من نفس شاشة السنوات المالية مع بيان الحالة لكل شهر.
  const [periodYear, setPeriodYear] = useState("");
  const [periodsKey, setPeriodsKey] = useState(0);
  const [periodBusy, setPeriodBusy] = useState(false);
  const [periodError, setPeriodError] = useState<string | null>(null);
  const [periodMsg, setPeriodMsg] = useState("");
  const periods = useLoad<AccountingPeriod[]>(
    () =>
      companyId
        ? apiGet<AccountingPeriod[]>(`/core/periods/?company=${companyId}${periodYear ? `&fiscal_year=${periodYear}` : ""}`)
        : Promise.resolve([]),
    [companyId, periodYear, periodsKey],
  );

  const togglePeriod = async (period: AccountingPeriod, action: "close" | "reopen") => {
    if (!canClose) return;
    if (action === "close") {
      const ok = window.confirm(
        `قفل الفترة «${period.name}»؟ بعد القفل يُرفض أي ترحيل أو عكس بتاريخ داخلها حتى تُفتح من جديد.`,
      );
      if (!ok) return;
    }
    setPeriodError(null);
    setPeriodMsg("");
    setPeriodBusy(true);
    try {
      await apiPost(`/core/periods/${period.id}/${action}/?company=${companyId}`, {});
      setPeriodMsg(action === "close" ? `تم قفل الفترة ${period.name}.` : `تم فتح الفترة ${period.name}.`);
      setPeriodsKey((k) => k + 1);
    } catch (err) {
      setPeriodError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء على الفترة");
    } finally {
      setPeriodBusy(false);
    }
  };

  const years = useLoad<FiscalYear[]>(
    () => apiGet<FiscalYear[]>(`/core/fiscal-years/?company=${companyId}`),
    [companyId, reloadKey],
  );

  const selected = (years.data ?? []).find((y) => y.id === selectedId) ?? null;

  const createFiscalYear = async () => {
    const name = createYearForm.name.trim();
    const { start_date, end_date } = createYearForm;
    setCreateYearError(null);
    setActionError(null);
    setActionMsg(null);
    if (!companyId) return;
    if (!name) {
      setCreateYearError("اكتب اسم السنة المالية.");
      return;
    }
    if (!start_date || !end_date) return;
    if (end_date < start_date) {
      setCreateYearError("تاريخ النهاية يجب أن يكون في تاريخ البداية أو بعده.");
      return;
    }
    const overlap = (years.data ?? []).find((year) => start_date <= year.end_date && end_date >= year.start_date);
    if (overlap) {
      setCreateYearError(`الفترة تتداخل مع السنة المالية «${overlap.name}» (${fmtDateDMY(overlap.start_date)} – ${fmtDateDMY(overlap.end_date)}).`);
      return;
    }
    setCreatingYear(true);
    try {
      const created = await apiPost<FiscalYear>(`/core/fiscal-years/?company=${companyId}`, {
        name,
        start_date,
        end_date,
      });
      setActionMsg(`تم إنشاء السنة المالية ${created.name}، وتم إنشاء فتراتها الشهرية تلقائيًا.`);
      setCreateYearForm({ name: "", start_date: "", end_date: "" });
      setSelectedId(null);
      setPreview(null);
      setReloadKey((k) => k + 1);
      setPeriodYear(String(created.id));
      setPeriodsKey((k) => k + 1);
    } catch (e) {
      setCreateYearError(e instanceof Error ? e.message : "تعذّر إنشاء السنة المالية.");
    } finally {
      setCreatingYear(false);
    }
  };

  const loadPreview = async (id: number) => {
    if (!canPreviewClose) return;
    const seq = ++previewSeq.current;
    setSelectedId(id);
    setPreview(null);
    setPreviewForId(null);
    setPreviewError(null);
    setActionError(null);
    setActionMsg(null);
    setPreviewLoading(true);
    try {
      const data = await apiGet<ClosingPreview>(
        `/core/fiscal-years/${id}/preview_close/?company=${companyId}`,
      );
      // رد لسنة لم تعد مختارة: يُهمل ولا يطمس المعاينة الحالية.
      if (previewSeq.current !== seq) return;
      setPreview(data);
      setPreviewForId(id);
    } catch (e) {
      if (previewSeq.current !== seq) return;
      setPreviewError(e instanceof Error ? e.message : "تعذّر تحميل المعاينة.");
    } finally {
      if (previewSeq.current === seq) setPreviewLoading(false);
    }
  };

  const doClose = async () => {
    // المعاينة لازم تكون لنفس السنة المختارة: معاينة سنة أخرى قد تكون
    // «قابلة للإقفال» فتمرّر إقفال سنة لم تُفحص.
    if (!canClose || !selected || !preview?.can_close || previewForId !== selected.id) return;
    setBusy(true);
    setActionError(null);
    setActionMsg(null);
    try {
      const data = await apiPost<FiscalYear & { closing_entry_number?: string }>(
        `/core/fiscal-years/${selected.id}/close/?company=${companyId}`,
        {},
      );
      setActionMsg(
        `تم إقفال السنة ${selected.name} بنجاح — قيد الإقفال رقم ${data.closing_entry_number ?? "—"}.`,
      );
      setPreview(null);
      setPreviewForId(null);
      setReloadKey((k) => k + 1);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "تعذّر الإقفال.");
      await loadPreview(selected.id);
    } finally {
      setBusy(false);
    }
  };

  const doReopen = async (year: FiscalYear) => {
    if (!canClose) return;
    if (!window.confirm(`إعادة فتح السنة ${year.name}؟ سيُعكس قيد الإقفال وتعود السنة مفتوحة للتعديل.`)) return;
    setBusy(true);
    setActionError(null);
    setActionMsg(null);
    try {
      await apiPost(
        `/core/fiscal-years/${year.id}/reopen/?company=${companyId}`,
        {},
      );
      setActionMsg(`تمت إعادة فتح السنة ${year.name} (عُكس قيد الإقفال).`);
      setPreview(null);
      setReloadKey((k) => k + 1);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "تعذّرت إعادة الفتح.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <PageHeader
        title="السنوات المالية"
        subtitle="إدارة السنوات المالية وإقفال السنة — مع فحص ما قبل الإقفال"
      />
      <div className="error-box" style={{ marginBottom: "1rem", borderInlineStart: "4px solid var(--warning)" }}>
        <strong>تنبيه الفترات المقفلة:</strong> السنة أو الفترة المقفلة لا تقبل
        أي ترحيل بتاريخ داخلها — النظام يرفض القيد برسالة تسمّي السنة/الفترة
        المقفلة. لإعادة الفتح استخدم زر «إعادة فتح» (صلاحية الإدارة) بعد
        التأكد أن إعادة الفتح مقصودة.
      </div>
      <ErrorBox message={actionError} />
      {actionMsg && <p style={{ color: "var(--success)" }}>{actionMsg}</p>}
      {canCreate && companyId && (
        <Card title="إنشاء سنة مالية جديدة">
          <form
            onSubmit={(event) => {
              event.preventDefault();
              void createFiscalYear();
            }}
          >
            <div className="form-grid">
              <label className="field">
                <span>اسم السنة المالية</span>
                <input
                  type="text"
                  value={createYearForm.name}
                  required
                  maxLength={32}
                  onChange={(event) => {
                    setCreateYearError(null);
                    setCreateYearForm((form) => ({ ...form, name: event.target.value }));
                  }}
                />
              </label>
              <label className="field">
                <span>تاريخ البداية</span>
                {/* DateInput لا <input type="date">: المتصفح يرسم الخانة
                    الخام بصيغة لغته (mm/dd/yyyy) داخل واجهة عربية. */}
                <DateInput
                  value={createYearForm.start_date}
                  required
                  onChange={(iso) => {
                    setCreateYearError(null);
                    setCreateYearForm((form) => ({ ...form, start_date: iso }));
                  }}
                />
              </label>
              <label className="field">
                <span>تاريخ النهاية</span>
                <DateInput
                  value={createYearForm.end_date}
                  required
                  onChange={(iso) => {
                    setCreateYearError(null);
                    setCreateYearForm((form) => ({ ...form, end_date: iso }));
                  }}
                />
              </label>
            </div>
            <p className="muted">لا يمكن أن تتداخل السنة مع سنة أخرى. الفترات الشهرية تُنشأ تلقائيًا عند الحفظ.</p>
            <ErrorBox message={createYearError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={creatingYear || busy}>
                {creatingYear ? "جارٍ إنشاء السنة…" : "إنشاء السنة المالية"}
              </Button>
            </div>
          </form>
        </Card>
      )}
      <Card>
        {years.loading ? (
          <Loading />
        ) : years.error ? (
          <ErrorBox message={years.error} />
        ) : (years.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد سنوات مالية بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>السنة</th>
                  <th>من</th>
                  <th>إلى</th>
                  <th>الحالة</th>
                  <th>قيد الإقفال</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(years.data ?? []).map((y) => (
                  <tr key={y.id}>
                    <td>{y.name}</td>
                    <td className="nowrap">{fmtDateDMY(y.start_date)}</td>
                    <td className="nowrap">{fmtDateDMY(y.end_date)}</td>
                    <td>
                      <DocumentStatusBadge status={y.is_closed ? "CLOSED" : "OPEN"} />
                    </td>
                    <td>{y.closing_entry_number ?? "—"}</td>
                    <td className="row-actions">
                      {canPreviewClose && (
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => void loadPreview(y.id)}
                        >
                          معاينة الإقفال
                        </Button>
                      )}
                      {y.is_closed && canClose && (
                        <Button variant="outline-danger" size="sm" type="button" disabled={busy} onClick={() => void doReopen(y)}
                        >
                          إعادة فتح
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

      <Card title="فترات الشهر (قفل الترحيل)">
        <div className="form-grid" style={{ marginBottom: "0.75rem" }}>
          <label className="field">
            <span>السنة المالية</span>
            <select value={periodYear} onChange={(e) => setPeriodYear(e.target.value)}>
              <option value="">— كل السنوات —</option>
              {(years.data ?? []).map((y) => (
                <option key={y.id} value={String(y.id)}>
                  {y.name}
                </option>
              ))}
            </select>
          </label>
        </div>
        <ErrorBox message={periodError} />
        {periodMsg && <p style={{ color: "var(--success)" }}>{periodMsg}</p>}
        {periods.loading ? (
          <Loading />
        ) : periods.error ? (
          <ErrorBox message={periods.error} />
        ) : (periods.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد فترات." />
        ) : (
          <div className="table-wrap">
            <table className="table table--compact">
              <thead>
                <tr>
                  <th>الفترة</th>
                  <th>من</th>
                  <th>إلى</th>
                  <th>الحالة</th>
                  <th>إجراء</th>
                </tr>
              </thead>
              <tbody>
                {(periods.data ?? []).map((p) => (
                  <tr key={p.id}>
                    <td>{p.name}</td>
                    <td className="nowrap">{fmtDateDMY(p.start_date)}</td>
                    <td className="nowrap">{fmtDateDMY(p.end_date)}</td>
                    <td>
                      <DocumentStatusBadge status={p.is_closed ? "CLOSED" : "OPEN"} />
                    </td>
                    <td className="row-actions">
                      {canClose && (
                        <button type="button"
                          className={
                            p.is_closed
                              ? "btn btn-sm btn-outline-danger"
                              : "btn btn-sm btn-outline-secondary"
                          }
                          disabled={periodBusy}
                          onClick={() => void togglePeriod(p, p.is_closed ? "reopen" : "close")}
                        >
                          {p.is_closed ? "إعادة فتح" : "قفل الفترة"}
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {selected && (
        <Card title={`معاينة إقفال السنة ${selected.name}`}>
          {previewLoading ? (
            <Loading />
          ) : previewError ? (
            <ErrorBox message={previewError} />
          ) : preview ? (
            <>
              {preview.blockers.length > 0 && (
                <div className="error-box" style={{ marginBottom: "1rem" }}>
                  <strong>
                    لا يمكن الإقفال — توجد {preview.blockers.length} مشكلة يجب معالجتها أولًا:
                  </strong>
                  {preview.blockers.map((b) => (
                    <div key={b.kind} style={{ marginTop: "0.5rem" }}>
                      <strong>
                        {b.title} ({b.count}):
                      </strong>
                      <ul style={{ margin: "0.25rem 0 0", paddingInlineStart: "1.2rem" }}>
                        {b.items.map((it, i) => (
                          <li key={`${b.kind}-${i}`}>
                            {it.label} — {fmtDateDMY(it.date)}
                            {it.detail ? ` — ${it.detail}` : ""}
                          </li>
                        ))}
                      </ul>
                    </div>
                  ))}
                </div>
              )}

              {preview.rows.length === 0 ? (
                <EmptyState title="لا توجد أرصدة إيرادات أو مصروفات في هذه السنة — الإقفال سيغلق السنة دون قيد." />
              ) : (
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>الحساب</th>
                        <th>الاسم</th>
                        <th>النوع</th>
                        <th>الرصيد</th>
                        <th>جهة الإقفال</th>
                      </tr>
                    </thead>
                    <tbody>
                      {preview.rows.map((r) => (
                        <tr key={r.code}>
                          <td>{r.code}</td>
                          <td>{r.name}</td>
                          <td>{plKindAr(r.kind)}</td>
                          <td className="num">{fmtMoney(r.balance)}</td>
                          <td>{r.kind?.toUpperCase() === "REVENUE" ? "مدين" : "دائن"}</td>
                        </tr>
                      ))}
                      <tr>
                        <td colSpan={3}>
                          <strong>صافي ربح (خسارة) السنة → حساب «أرباح مرحلة» (3200)</strong>
                        </td>
                        <td>
                          <strong>{fmtMoney(preview.net_profit)}</strong>
                        </td>
                        <td>—</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              )}

              <div className="form-actions">
                {canClose ? (
                  <Button variant="primary" type="button" disabled={busy || !preview.can_close} onClick={() => void doClose()}
                    title={
                      preview.can_close
                        ? undefined
                        : "يوجد مانع — عالج المشاكل أعلاه أولًا"
                    }
                  >
                    {busy ? "جارٍ الإقفال…" : "تأكيد الإقفال"}
                  </Button>
                ) : (
                  <p className="muted">الإقفال يتطلب صلاحية الإدارة (accounting:post).</p>
                )}
              </div>
            </>
          ) : null}
        </Card>
      )}
    </div>
  );
}
