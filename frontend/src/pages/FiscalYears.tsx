import { useRef, useState } from "react";
import {
  apiDelete,
  apiGet,
  apiPatch,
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
import { DataTable,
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
import { RowActions } from "../components/RowActions";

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
  // تعديل حدود سنة أو حذف سنة فاضية: صلاحيتا المحاسبة نفسيهما المستخدمتان
  // في الخادم (accounting:edit / accounting:delete)، والخادم هو الحارس.
  const canEdit = hasPerm("accounting:edit") && companyWide;
  const canDelete = hasPerm("accounting:delete") && companyWide;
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
  const reopenDialog = useRef<HTMLDialogElement>(null);
  const [reopenYear, setReopenYear] = useState<FiscalYear | null>(null);
  const [reopenReason, setReopenReason] = useState("");
  const [reopenError, setReopenError] = useState<string | null>(null);

  const [creatingYear, setCreatingYear] = useState(false);
  const [createYearError, setCreateYearError] = useState<string | null>(null);
  const [createYearForm, setCreateYearForm] = useState({ name: "", start_date: "", end_date: "" });
  const [reloadKey, setReloadKey] = useState(0);
  // تعديل سنة قائمة: الخادم يرفض التعديل لو فيه قيود مرحّلة خارج الحدود
  // الجديدة أو فترة مقفلة، ويعيد بناء الفترات على المدى الجديد.
  const [editId, setEditId] = useState<number | null>(null);
  const [editForm, setEditForm] = useState({ name: "", start_date: "", end_date: "" });
  const [editError, setEditError] = useState<string | null>(null);
  const [editBusy, setEditBusy] = useState(false);
  const [deletingId, setDeletingId] = useState<number | null>(null);
  // إجازات-٦: تجاوزات صريحة مسجَّلة في API (أشهر بلا مرتبات على
  // النظام، مخصص إجازات غير مرحَّل، بوالص/تأمين نقل مفتوح) — كانت
  // موجودة خادميًا وغائبة عن الشاشة، فالمانع طريق مسدود من الواجهة.
  const [confirmedMonths, setConfirmedMonths] = useState<string[]>([]);
  const [confirmLeaveProvision, setConfirmLeaveProvision] = useState(false);
  const [confirmWaybills, setConfirmWaybills] = useState(false);
  const [confirmInsuranceDraft, setConfirmInsuranceDraft] = useState(false);
  // تأكيد صريح: إقفال سنة وحساب بنك بلا مطابقة كشف متاحة (يُسجَّل في التدقيق).
  const [confirmBankRecon, setConfirmBankRecon] = useState(false);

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

  const startEdit = (year: FiscalYear) => {
    setEditId(year.id);
    setEditError(null);
    setEditForm({ name: year.name, start_date: year.start_date, end_date: year.end_date });
    setActionError(null);
    setActionMsg(null);
  };

  const saveEdit = async () => {
    if (!canEdit || editId === null || !companyId) return;
    const name = editForm.name.trim();
    const { start_date, end_date } = editForm;
    setEditError(null);
    if (!name) {
      setEditError("اكتب اسم السنة المالية.");
      return;
    }
    if (!start_date || !end_date) {
      setEditError("اكتب تاريخي البداية والنهاية.");
      return;
    }
    if (end_date < start_date) {
      setEditError("تاريخ النهاية يجب أن يكون في تاريخ البداية أو بعده.");
      return;
    }
    const overlap = (years.data ?? []).find(
      (year) => year.id !== editId && start_date <= year.end_date && end_date >= year.start_date,
    );
    if (overlap) {
      setEditError(
        `الفترة تتداخل مع السنة المالية «${overlap.name}» (${fmtDateDMY(overlap.start_date)} – ${fmtDateDMY(overlap.end_date)}).`,
      );
      return;
    }
    setEditBusy(true);
    try {
      await apiPatch(`/core/fiscal-years/${editId}/?company=${companyId}`, { name, start_date, end_date });
      setActionMsg(`تم تعديل السنة ${name}، وأُعيد بناء فتراتها الشهرية على المدى الجديد.`);
      setEditId(null);
      setReloadKey((k) => k + 1);
      setPeriodsKey((k) => k + 1);
    } catch (e) {
      setEditError(e instanceof Error ? e.message : "تعذّر تعديل السنة المالية.");
    } finally {
      setEditBusy(false);
    }
  };

  const deleteYear = async (year: FiscalYear) => {
    if (!canDelete || !companyId) return;
    const ok = window.confirm(
      `حذف السنة المالية ${year.name}؟ مسموح لسنة بلا قيود مرحّلة وبلا فترات مقفلة فقط، ولا رجعة في الحذف.`,
    );
    if (!ok) return;
    setDeletingId(year.id);
    setActionError(null);
    setActionMsg(null);
    try {
      await apiDelete(`/core/fiscal-years/${year.id}/?company=${companyId}`);
      setActionMsg(`تم حذف السنة ${year.name}.`);
      if (editId === year.id) setEditId(null);
      setReloadKey((k) => k + 1);
      setPeriodsKey((k) => k + 1);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "تعذّر حذف السنة المالية.");
    } finally {
      setDeletingId(null);
    }
  };

  const loadPreview = async (
    id: number,
    overrides?: {
      months?: string[];
      leaveProvision?: boolean;
      waybills?: boolean;
      insuranceDraft?: boolean;
      bankRecon?: boolean;
    },
  ) => {
    if (!canPreviewClose) return;
    const seq = ++previewSeq.current;
    setSelectedId(id);
    setPreviewError(null);
    setActionError(null);
    setActionMsg(null);
    setPreviewLoading(true);
    const months = overrides?.months ?? confirmedMonths;
    const leaveProvision = overrides?.leaveProvision ?? confirmLeaveProvision;
    const waybills = overrides?.waybills ?? confirmWaybills;
    const insuranceDraft = overrides?.insuranceDraft ?? confirmInsuranceDraft;
    const bankRecon = overrides?.bankRecon ?? confirmBankRecon;
    const params = new URLSearchParams({ company: String(companyId) });
    months.forEach((month) => params.append("confirm_no_payroll_months", month));
    if (leaveProvision) params.set("confirm_leave_provision_unposted", "1");
    if (waybills) params.set("confirm_logistics_waybills_open", "1");
    if (insuranceDraft) params.set("confirm_logistics_insurance_draft", "1");
    if (bankRecon) params.set("confirm_bank_reconciliation_unreconciled", "1");
    try {
      const data = await apiGet<ClosingPreview>(
        `/core/fiscal-years/${id}/preview_close/?${params.toString()}`,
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
        {
          confirm_no_payroll_months: confirmedMonths,
          confirm_leave_provision_unposted: confirmLeaveProvision,
          confirm_logistics_waybills_open: confirmWaybills,
          confirm_logistics_insurance_draft: confirmInsuranceDraft,
          confirm_bank_reconciliation_unreconciled: confirmBankRecon,
        },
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

  const startReopen = (year: FiscalYear) => {
    if (!canClose || busy) return;
    setReopenYear(year);
    setReopenReason("");
    setReopenError(null);
    reopenDialog.current?.showModal();
  };

  const doReopen = async () => {
    const reason = reopenReason.trim();
    if (!canClose || !reopenYear || busy || !reason) return;
    setBusy(true);
    setActionError(null);
    setActionMsg(null);
    setReopenError(null);
    try {
      await apiPost(
        `/core/fiscal-years/${reopenYear.id}/reopen/?company=${companyId}`,
        { reason },
      );
      reopenDialog.current?.close();
      setActionMsg(`تمت إعادة فتح السنة ${reopenYear.name} (عُكس قيد الإقفال).`);
      setPreview(null);
      setReloadKey((k) => k + 1);
    } catch (e) {
      setReopenError(e instanceof Error ? e.message : "تعذّرت إعادة الفتح.");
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
      <dialog
        ref={reopenDialog}
        aria-labelledby="fy-reopen-title"
        className="fiscal-year-reopen-dialog"
        onCancel={(event) => { if (busy) event.preventDefault(); }}
      >
        <form onSubmit={(event) => { event.preventDefault(); void doReopen(); }}>
          <h2 id="fy-reopen-title">إعادة فتح السنة {reopenYear?.name}</h2>
          <p>سيُعكس قيد الإقفال وتعود السنة مفتوحة للتعديل.</p>
          <label htmlFor="fy-reopen-reason">سبب إعادة فتح السنة</label>
          <textarea
            id="fy-reopen-reason"
            className="form-control"
            rows={3}
            required
            disabled={busy}
            value={reopenReason}
            onChange={(event) => setReopenReason(event.target.value)}
          />
          <ErrorBox message={reopenError} />
          <div className="erp-modal-actions">
            <Button variant="outline-secondary" type="button" disabled={busy} onClick={() => reopenDialog.current?.close()}>إلغاء</Button>
            <Button variant="outline-danger" type="submit" disabled={busy || !reopenReason.trim()}>
              {busy ? "جارٍ إعادة الفتح…" : "تأكيد إعادة الفتح"}
            </Button>
          </div>
        </form>
      </dialog>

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
      {editId !== null && canEdit && (
        <Card title="تعديل سنة مالية">
          <form
            onSubmit={(event) => {
              event.preventDefault();
              void saveEdit();
            }}
          >
            <div className="form-grid">
              <label className="field">
                <span>اسم السنة المالية</span>
                <input
                  type="text"
                  value={editForm.name}
                  required
                  maxLength={32}
                  onChange={(event) => {
                    setEditError(null);
                    setEditForm((form) => ({ ...form, name: event.target.value }));
                  }}
                />
              </label>
              <label className="field">
                <span>تاريخ البداية</span>
                <DateInput
                  value={editForm.start_date}
                  required
                  onChange={(iso) => {
                    setEditError(null);
                    setEditForm((form) => ({ ...form, start_date: iso }));
                  }}
                />
              </label>
              <label className="field">
                <span>تاريخ النهاية</span>
                <DateInput
                  value={editForm.end_date}
                  required
                  onChange={(iso) => {
                    setEditError(null);
                    setEditForm((form) => ({ ...form, end_date: iso }));
                  }}
                />
              </label>
            </div>
            <p className="muted">
              تُعاد فترات السنة على المدى الجديد. التعديل مرفوض لو فيه قيود مرحّلة تخرج عن الحدود الجديدة أو فترة
              مقفلة.
            </p>
            <ErrorBox message={editError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={editBusy}>
                {editBusy ? "جارٍ الحفظ…" : "حفظ التعديل"}
              </Button>
              <Button
                variant="outline-secondary"
                type="button"
                disabled={editBusy}
                onClick={() => {
                  setEditId(null);
                  setEditError(null);
                }}
              >
                إلغاء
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
          <DataTable
            columns={[
              { key: "name", header: "السنة", text: true, render: (y) => y.name },
              { key: "start_date", header: "من", date: true, render: (y) => fmtDateDMY(y.start_date) },
              { key: "end_date", header: "إلى", date: true, render: (y) => fmtDateDMY(y.end_date) },
              {
                key: "status",
                header: "الحالة",
                width: "8rem",
                render: (y) => <DocumentStatusBadge status={y.is_closed ? "CLOSED" : "OPEN"} />,
              },
              {
                key: "closing_entry_number",
                header: "قيد الإقفال",
                className: "nowrap",
                width: "9rem",
                render: (y) => y.closing_entry_number ?? "—",
              },
              {
                key: "actions",
                header: "إجراءات",
                width: "9rem",
                // إجراءات الصف: الأساسي ظاهر، والباقي في «…». صف بلا أي
                // إجراء متاح لصلاحيات المستخدم يعرض «—» بدل خانة فاضية.
                render: (y) => {
                  const canReopenRow = y.is_closed && canClose;
                  const canEditRow = canEdit && !y.is_closed;
                  if (!canPreviewClose && !canReopenRow && !canEditRow && !canDelete) return "—";
                  return (
                    <RowActions
                      primary={
                        canPreviewClose ? (
                          <Button
                            variant="outline-secondary"
                            size="sm"
                            type="button"
                            onClick={() => {
                              setConfirmedMonths([]);
                              setConfirmLeaveProvision(false);
                              setConfirmWaybills(false);
                              setConfirmInsuranceDraft(false);
                              setPreview(null);
                              setPreviewForId(null);
                              void loadPreview(y.id, {
                                months: [],
                                leaveProvision: false,
                                waybills: false,
                                insuranceDraft: false,
                              });
                            }}
                          >
                            معاينة الإقفال
                          </Button>
                        ) : null
                      }
                    >
                      {canReopenRow && (
                        <Button
                          variant="outline-danger"
                          size="sm"
                          type="button"
                          disabled={busy}
                          onClick={() => startReopen(y)}
                        >
                          إعادة فتح
                        </Button>
                      )}
                      {canEditRow && (
                        <Button
                          variant="outline-secondary"
                          size="sm"
                          type="button"
                          disabled={busy || editBusy}
                          onClick={() => startEdit(y)}
                        >
                          تعديل
                        </Button>
                      )}
                      {canDelete && (
                        <Button
                          variant="outline-danger"
                          size="sm"
                          type="button"
                          disabled={deletingId === y.id || busy}
                          onClick={() => void deleteYear(y)}
                        >
                          {deletingId === y.id ? "جارٍ الحذف…" : "حذف"}
                        </Button>
                      )}
                    </RowActions>
                  );
                },
              },
            ]}
            rows={years.data ?? []}
            rowKey={(y) => y.id}
            tableClassName="table--mobile-cards"
          />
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
          <DataTable
            columns={[
              { key: "name", header: "الفترة", text: true, render: (p) => p.name },
              { key: "start_date", header: "من", date: true, render: (p) => fmtDateDMY(p.start_date) },
              { key: "end_date", header: "إلى", date: true, render: (p) => fmtDateDMY(p.end_date) },
              {
                key: "status",
                header: "الحالة",
                width: "8rem",
                render: (p) => <DocumentStatusBadge status={p.is_closed ? "CLOSED" : "OPEN"} />,
              },
              {
                key: "actions",
                header: "إجراء",
                width: "8rem",
                render: (p) =>
                  canClose ? (
                    <Button
                      variant={p.is_closed ? "outline-danger" : "outline-secondary"}
                      size="sm"
                      type="button"
                      disabled={periodBusy}
                      onClick={() => void togglePeriod(p, p.is_closed ? "reopen" : "close")}
                    >
                      {p.is_closed ? "إعادة فتح" : "قفل الفترة"}
                    </Button>
                  ) : (
                    "—"
                  ),
              },
            ]}
            rows={periods.data ?? []}
            rowKey={(p) => p.id}
            tableClassName="table--mobile-cards"
          />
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
                      {b.path ? (
                        <>
                          {" "}
                          <a href={b.path}>فتح الشاشة</a>
                        </>
                      ) : null}
                      {b.hint ? <div className="muted">{b.hint}</div> : null}
                      <ul style={{ margin: "0.25rem 0 0", paddingInlineStart: "1.2rem" }}>
                        {b.items.map((it, i) => (
                          <li key={`${b.kind}-${i}`}>
                            {it.label} — {fmtDateDMY(it.date)}
                            {it.detail ? ` — ${it.detail}` : ""}
                            {b.kind === "payroll_months_missing" ? (
                              <label style={{ marginInlineStart: "0.5rem" }}>
                                <input
                                  type="checkbox"
                                  checked={confirmedMonths.includes(it.label)}
                                  onChange={(event) => {
                                    const months = event.target.checked
                                      ? [...confirmedMonths, it.label]
                                      : confirmedMonths.filter((month) => month !== it.label);
                                    setConfirmedMonths(months);
                                    if (selected) void loadPreview(selected.id, { months });
                                  }}
                                />{" "}
                                مرتبات الشهر ده مش على النظام — أكّد التجاوز
                              </label>
                            ) : null}
                          </li>
                        ))}
                      </ul>
                      {b.kind === "bank_reconciliation" ? (
                        <label>
                          <input
                            type="checkbox"
                            checked={confirmBankRecon}
                            onChange={(event) => {
                              setConfirmBankRecon(event.target.checked);
                              if (selected) void loadPreview(selected.id, { bankRecon: event.target.checked });
                            }}
                          />{" "}
                          أكّد الإقفال رغم غياب مطابقة كشف البنك لشهر نهاية السنة (يُسجَّل في التدقيق)
                        </label>
                      ) : null}
                      {b.kind === "leave_provision_due" ? (
                        <label>
                          <input
                            type="checkbox"
                            checked={confirmLeaveProvision}
                            onChange={(event) => {
                              setConfirmLeaveProvision(event.target.checked);
                              if (selected) void loadPreview(selected.id, { leaveProvision: event.target.checked });
                            }}
                          />{" "}
                          أكّد الإقفال رغم مخصص الإجازات غير المرحَّل (يُسجَّل في التدقيق)
                        </label>
                      ) : null}
                      {b.kind === "logistics_waybills_open" ? (
                        <label>
                          <input
                            type="checkbox"
                            checked={confirmWaybills}
                            onChange={(event) => {
                              setConfirmWaybills(event.target.checked);
                              if (selected) void loadPreview(selected.id, { waybills: event.target.checked });
                            }}
                          />{" "}
                          أكّد الإقفال رغم البوالص المفتوحة (يُسجَّل في التدقيق)
                        </label>
                      ) : null}
                      {b.kind === "logistics_insurance_draft" ? (
                        <label>
                          <input
                            type="checkbox"
                            checked={confirmInsuranceDraft}
                            onChange={(event) => {
                              setConfirmInsuranceDraft(event.target.checked);
                              if (selected) void loadPreview(selected.id, { insuranceDraft: event.target.checked });
                            }}
                          />{" "}
                          أكّد الإقفال رغم مسودات صرف التأمين (يُسجَّل في التدقيق)
                        </label>
                      ) : null}
                    </div>
                  ))}
                </div>
              )}

              {(preview.notices ?? []).length > 0 && (
                <div className="alert alert-warning" style={{ marginBottom: "1rem" }}>
                  <strong>تنبيهات لا تمنع الإقفال:</strong>
                  {(preview.notices ?? []).map((n) => (
                    <div key={n.kind} style={{ marginTop: "0.5rem" }}>
                      <strong>
                        {n.title} ({n.count}):
                      </strong>
                      <ul style={{ margin: "0.25rem 0 0", paddingInlineStart: "1.2rem" }}>
                        {n.items.map((it, i) => (
                          <li key={`${n.kind}-${i}`}>
                            {it.label} — {fmtDateDMY(it.date)}
                            {it.detail ? ` — ${it.detail}` : ""}
                          </li>
                        ))}
                      </ul>
                      {n.hint && <div className="muted">{n.hint}</div>}
                    </div>
                  ))}
                </div>
              )}

              {preview.rows.length === 0 ? (
                <EmptyState title="لا توجد أرصدة إيرادات أو مصروفات في هذه السنة — الإقفال سيغلق السنة دون قيد." />
              ) : (
                <DataTable
                  tableClassName="table--mobile-cards"
                  searchable={false}
                  rowKey={(r) => r.code}
                  columns={[
                    { key: "code", header: "الحساب", width: "7rem", className: "nowrap", render: (r) => r.code },
                    { key: "name", header: "الاسم", text: true, render: (r) => r.name },
                    { key: "kind", header: "النوع", width: "7rem", render: (r) => plKindAr(r.kind) },
                    {
                      key: "balance",
                      header: "الرصيد",
                      align: "end",
                      width: "9rem",
                      numeric: true,
                      render: (r) => fmtMoney(r.balance),
                    },
                    {
                      key: "side",
                      header: "جهة الإقفال",
                      width: "6rem",
                      render: (r) => (r.kind?.toUpperCase() === "REVENUE" ? "مدين" : "دائن"),
                    },
                  ]}
                  rows={preview.rows}
                  footer={[
                    <strong key="net-label">الصافي</strong>,
                    <strong key="net-text">صافي ربح (خسارة) السنة → حساب «أرباح مرحلة» (3200)</strong>,
                    null,
                    <strong key="net-value">{fmtMoney(preview.net_profit)}</strong>,
                    "—",
                  ]}
                />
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
