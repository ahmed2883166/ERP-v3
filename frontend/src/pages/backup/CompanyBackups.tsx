import { useState } from "react";
import { apiDelete, apiDownload, apiGet, apiPost, apiUploadForm } from "../../api";
import { Card, ErrorBox, Loading, Notice, PageHeader, StatusBadge, useLoad } from "../../components/ui";
import { EmptyState } from "../../components/EmptyState";
import { useAuth } from "../../auth";
import { Button } from "../../components/Button";
import { RowActions } from "../../components/RowActions";
import { fmtDateTimeDMY } from "../../dates";

/** صف نسخة شركة كما يعيده /api/backup/company-backups/. */
type CompanyBackupRow = {
  id: number;
  filename: string;
  size_bytes: number;
  size_display: string;
  rows_count: number;
  files_count: number;
  status: "OK" | "FAILED";
  status_display: string;
  error: string;
  created_by_name: string;
  created_at: string;
  restored_at: string | null;
  download_url: string;
  /** كلمة سر فك الحزمة — تُعرض مرة واحدة عند الإنشاء ولا تُحفظ (بند ٢٦). */
  one_time_password?: string;
  password_notice?: string;
};

type RestoreReport = {
  company_id: number;
  company: string;
  tables: number;
  rows: number;
  files: number;
};

/**
 * نسخة احتياطية لشركة واحدة — مستقلة عن النسخة الكاملة.
 *
 * النسخة تحتوي بيانات الشركة الحالية وحدها (ومرفقاتها)، ولا تُنزّل أو
 * تُسترجع إلا بصلاحية إدارية على مستوى الشركة كلها. الاسترجاع الافتراضي
 * ينشئ شركة **جديدة** ولا يمس الشركة الحالية؛ وزر الاسترجاع لا يعمل قبل
 * أن يكتب المستخدم اسم الشركة حرفيًا — نقرة واحدة لا تُنشئ شركة.
 */
export default function CompanyBackups() {
  const { user } = useAuth();
  const list = useLoad(() => apiGet<{ results: CompanyBackupRow[] }>("/backup/company-backups/"), []);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [restoring, setRestoring] = useState<CompanyBackupRow | null>(null);
  const [confirmText, setConfirmText] = useState("");
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadConfirm, setUploadConfirm] = useState("");

  const rows = list.data?.results ?? [];
  // اسم الشركة الحالية: التأكيد كتابةً لا نقرة — نقرة واحدة لا تُنشئ شركة.
  const expected =
    (typeof user?.company === "object" && user.company ? (user.company.name ?? "") : "") || "اسم الشركة";

  async function backupNow() {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const record = await apiPost<CompanyBackupRow>("/backup/company-backups/", {});
      await apiDownload(`/backup/company-backups/${record.id}/download/`, record.filename);
      // كلمة السر تُعرض مرة واحدة: إهمالها هنا كان يميت النسخة (بند ٢٦).
      setNotice(
        record.one_time_password
          ? `تم إنشاء النسخة وتنزيلها: ${record.filename} (${record.size_display}). ` +
              `كلمة سر فك الحزمة (تُعرض الآن مرة واحدة، احفظها بقناة منفصلة عن الملف): ${record.one_time_password}`
          : `تم إنشاء النسخة وتنزيلها: ${record.filename} (${record.size_display})`,
      );
      list.retry();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "فشل إنشاء النسخة");
    } finally {
      setBusy(false);
    }
  }

  async function download(row: CompanyBackupRow) {
    setError(null);
    try {
      await apiDownload(`/backup/company-backups/${row.id}/download/`, row.filename);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "فشل تنزيل الملف");
    }
  }

  async function deleteRow(row: CompanyBackupRow) {
    if (!window.confirm(`حذف النسخة «${row.filename}» نهائيًا من الخادم؟`)) return;
    setBusy(true);
    setError(null);
    try {
      await apiDelete(`/backup/company-backups/${row.id}/`);
      setNotice(`حُذفت النسخة: ${row.filename}`);
      list.retry();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "فشل حذف النسخة");
    } finally {
      setBusy(false);
    }
  }

  async function confirmRestore() {
    if (!restoring || confirmText.trim() !== expected) {
      setError("اكتب اسم الشركة كما هو للتأكيد.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const report = await apiPost<RestoreReport>(`/backup/company-backups/${restoring.id}/restore/`, {
        target: "new",
      });
      setNotice(`تم الاسترجاع إلى شركة جديدة: ${report.company} — ${report.rows} صفًا في ${report.tables} جدولًا.`);
      setRestoring(null);
      setConfirmText("");
      list.retry();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "فشل الاسترجاع");
    } finally {
      setBusy(false);
    }
  }

  async function uploadRestore() {
    if (!uploadFile) {
      setError("اختر ملف نسخة أولًا.");
      return;
    }
    if (uploadConfirm.trim() !== expected) {
      setError("اكتب اسم الشركة كما هو للتأكيد.");
      return;
    }
    setBusy(true);
    setError(null);
    const form = new FormData();
    form.append("file", uploadFile);
    form.append("target", "new");
    try {
      const report = await apiUploadForm<RestoreReport>("/backup/company-backups/upload-restore/", form);
      setNotice(`تم استرجاع الملف إلى شركة جديدة: ${report.company} — ${report.rows} صفًا.`);
      setUploadFile(null);
      setUploadConfirm("");
      list.retry();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "فشل استرجاع الملف");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader
        title="نسخة احتياطية للشركة"
        subtitle="نسخة مستقلة تحتوي بيانات شركتك وحدها — تُسترجع إلى شركة جديدة دون المساس بالشركة الحالية."
      />
      {error && <ErrorBox message={error} />}
      {notice && (
        <div className="alert alert-success" role="status">
          {notice}
        </div>
      )}

      <Card title="نسخة جديدة">
        <p className="muted">
          تشمل بيانات الشركة ومرفقاتها وإعداداتها، بلا أي كلمات مرور أو توكنات. الملف يُحفظ على الخادم
          ويُنزّل إلى جهازك.
        </p>
        <Button onClick={backupNow} disabled={busy}>
          {busy ? "جارٍ التنفيذ…" : "نسخة احتياطية الآن"}
        </Button>
      </Card>

      <Card title="النسخ السابقة">
        {list.loading && <Loading />}
        {!list.loading && rows.length === 0 && (
          <EmptyState
            title="لا توجد نسخ محفوظة بعد."
            description="اضغط «نسخة احتياطية الآن» لتكوين أول نسخة لهذه الشركة."
          />
        )}
        {rows.length > 0 && (
          <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>الملف</th>
                <th>التاريخ</th>
                <th className="num">الحجم</th>
                <th className="num">الصفوف</th>
                <th className="num">المرفقات</th>
                <th>أنشأها</th>
                <th>الحالة</th>
                <th className="row-actions">إجراءات</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id}>
                  <td className="text-nowrap" dir="ltr">
                    {row.filename}
                  </td>
                  <td>{fmtDateTimeDMY(row.created_at)}</td>
                  <td className="num">{row.size_display}</td>
                  <td className="num">{row.rows_count.toLocaleString("en-US")}</td>
                  <td className="num">{row.files_count.toLocaleString("en-US")}</td>
                  <td>{row.created_by_name || "—"}</td>
                  <td>
                    {row.status === "OK" ? (
                      <StatusBadge tone="green">{row.status_display}</StatusBadge>
                    ) : (
                      <span title={row.error}>
                        <StatusBadge tone="red">{row.status_display}</StatusBadge>
                      </span>
                    )}
                  </td>
                  <td className="row-actions">
                    {/* ثلاثة إجراءات في الصف = إجراءان ظاهران + «حذف» داخل زر «…»
                        (معيار الجداول §8). الأزرار الثلاثة كانت ظاهرة كلها فينضغط
                        العمود عند 1400px فآخرها يُقصّ. */}
                    <RowActions
                      primary={
                        <>
                          <Button variant="outline-primary" size="sm" type="button" onClick={() => download(row)} disabled={busy || row.status !== "OK"}>
                            تنزيل
                          </Button>
                          <Button
                            variant="outline-secondary"
                            size="sm"
                            type="button"
                            onClick={() => {
                              setRestoring(row);
                              setConfirmText("");
                              setError(null);
                              setNotice(null);
                            }}
                            disabled={busy || row.status !== "OK"}
                          >
                            استرجاع
                          </Button>
                        </>
                      }
                    >
                      <Button variant="outline-danger" size="sm" type="button" onClick={() => deleteRow(row)} disabled={busy}>
                        حذف
                      </Button>
                    </RowActions>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        )}
      </Card>

      {restoring && (
        <Card title="تأكيد الاسترجاع">
          <Notice tone="warning">
            سيُنشأ <strong>شركة جديدة</strong> من النسخة «{restoring.filename}». الشركة الحالية وبياناتها
            لا تتغير. كلمات المرور لا تُنقل، فيضبط المستخدمون المسترجعون كلمات مرورهم.
          </Notice>
          <label className="field">
            <span>
              اكتب <strong>{expected}</strong> للتأكيد
            </span>
            <input
              className="input"
              value={confirmText}
              onChange={(event) => setConfirmText(event.target.value)}
              placeholder={expected}
            />
          </label>
          <div className="row-actions">
            <Button onClick={confirmRestore} disabled={busy || confirmText.trim() !== expected}>
              {busy ? "جارٍ الاسترجاع…" : "استرجاع إلى شركة جديدة"}
            </Button>{" "}
            <Button
              variant="secondary"
              onClick={() => {
                setRestoring(null);
                setConfirmText("");
              }}
              disabled={busy}
            >
              إلغاء
            </Button>
          </div>
        </Card>
      )}

      {user?.is_superuser && (
      <Card title="استرجاع ملف من جهازك">
        <p className="muted">ملف نسخة شركة (ZIP) سبق تنزيله. الاسترجاع دائمًا إلى شركة جديدة.</p>
        <input
          type="file"
          accept=".zip"
          onChange={(event) => setUploadFile(event.target.files?.[0] ?? null)}
          disabled={busy}
        />
        <label className="field">
          <span>
            اكتب <strong>{expected}</strong> للتأكيد
          </span>
          <input
            className="input"
            value={uploadConfirm}
            onChange={(event) => setUploadConfirm(event.target.value)}
            placeholder={expected}
          />
        </label>
        <Button onClick={uploadRestore} disabled={busy || !uploadFile || uploadConfirm.trim() !== expected}>
          {busy ? "جارٍ الاسترجاع…" : "استرجاع الملف"}
        </Button>
      </Card>
      )}
    </>
  );
}
