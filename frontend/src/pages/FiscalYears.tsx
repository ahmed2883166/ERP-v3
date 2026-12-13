import { useState } from "react";
import {
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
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
  const canClose = hasPerm("accounting:post");
  const companyId = companyIdOf(user);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [preview, setPreview] = useState<ClosingPreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);

  const years = useLoad<FiscalYear[]>(
    () => apiGet<FiscalYear[]>(`/core/fiscal-years/?company=${companyId}`),
    [companyId, reloadKey],
  );

  const selected = (years.data ?? []).find((y) => y.id === selectedId) ?? null;

  const loadPreview = async (id: number) => {
    setSelectedId(id);
    setPreview(null);
    setPreviewError(null);
    setActionError(null);
    setActionMsg(null);
    setPreviewLoading(true);
    try {
      const data = await apiGet<ClosingPreview>(
        `/core/fiscal-years/${id}/preview_close/?company=${companyId}`,
      );
      setPreview(data);
    } catch (e) {
      setPreviewError(e instanceof Error ? e.message : "تعذّر تحميل المعاينة.");
    } finally {
      setPreviewLoading(false);
    }
  };

  const doClose = async () => {
    if (!selected || !preview?.can_close) return;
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
      setReloadKey((k) => k + 1);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "تعذّر الإقفال.");
      await loadPreview(selected.id);
    } finally {
      setBusy(false);
    }
  };

  const doReopen = async (year: FiscalYear) => {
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
      <Card>
        {years.loading ? (
          <Loading />
        ) : years.error ? (
          <ErrorBox message={years.error} />
        ) : (years.data ?? []).length === 0 ? (
          <p className="muted">لا توجد سنوات مالية بعد.</p>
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
                      <button
                        className="btn btn-sm btn-outline-secondary"
                        onClick={() => void loadPreview(y.id)}
                      >
                        معاينة الإقفال
                      </button>
                      {y.is_closed && canClose && (
                        <button
                          className="btn btn-sm btn-outline-danger"
                          disabled={busy}
                          onClick={() => void doReopen(y)}
                        >
                          إعادة فتح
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
                <p className="muted">
                  لا توجد أرصدة إيرادات أو مصروفات في هذه السنة — الإقفال سيغلق السنة دون قيد.
                </p>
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
                          <td>{fmtMoney(r.balance)}</td>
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
                  <button
                    className="btn btn-primary"
                    disabled={busy || !preview.can_close}
                    onClick={() => void doClose()}
                    title={
                      preview.can_close
                        ? undefined
                        : "يوجد مانع — عالج المشاكل أعلاه أولًا"
                    }
                  >
                    {busy ? "جارٍ الإقفال…" : "تأكيد الإقفال"}
                  </button>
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
