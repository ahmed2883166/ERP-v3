// مرفقات على مستند (الحزمة ب): رفع (≤10MB: pdf/jpg/png/xlsx/docx) +
// قائمة + تنزيل + حذف — التنزيل عبر API مقيّد بنطاق الشركة.
import { useRef, useState } from "react";
import {
  apiDelete,
  apiDownload,
  apiGet,
  apiUploadForm,
  companyIdOf,
  type Attachment,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, DataTable, ErrorBox, Loading, useLoad } from "../components/ui";

import { fmtDateDMY } from "../dates";

const ACCEPTED = ".pdf,.jpg,.jpeg,.png,.xlsx,.xls,.docx,.doc";

export function AttachmentsCard({
  model,
  objectId,
  title = "المرفقات",
}: {
  /** "retail.salesinvoice" | "purchasing.purchaseinvoice" | "retail.salesorder" |
   *  "purchasing.purchaseorder" | "cheques.cheque" | "hr.employee" | "assets.asset" |
   *  "services.servicecontract" | "services.serviceorder" */
  model: string;
  objectId: number;
  title?: string;
}) {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  // الخادم يشترط attachments:create للرفع وattachments:delete للحذف — كانت
  // الواجهة تعرض الزرين للجميع فيصل الطلب إلى 403 بلا سبب ظاهر.
  const canUpload = hasPerm("attachments:create");
  const canDelete = hasPerm("attachments:delete");
  const companyId = companyIdOf(user);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const url = `/attachments/files/?company=${companyId}&model=${encodeURIComponent(model)}&object_id=${objectId}`;
  const list = useLoad<Attachment[]>(() => apiGet<Attachment[]>(url), [
    companyId,
    model,
    objectId,
  ], url);
  const reload = async () => {
    list.setData(await apiGet<Attachment[]>(url));
  };

  const upload = async (file: File) => {
    if (file.size > 10 * 1024 * 1024) {
      setError("حجم الملف يتجاوز 10 ميجابايت.");
      return;
    }
    setError(null);
    setUploading(true);
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("model", model);
      form.append("object_id", String(objectId));
      await apiUploadForm<Attachment>("/attachments/files/", form);
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر رفع الملف");
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const download = async (a: Attachment) => {
    try {
      await apiDownload(`/attachments/files/${a.id}/download/`, a.original_name);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تنزيل الملف");
    }
  };

  const remove = async (a: Attachment) => {
    if (!window.confirm(`حذف المرفق «${a.original_name}»؟`)) return;
    try {
      await apiDelete(`/attachments/files/${a.id}/`);
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حذف المرفق");
    }
  };

  return (
    <Card title={title}>
      <ErrorBox message={error} />
      {list.loading ? (
        <Loading />
      ) : list.error ? (
        <ErrorBox message={list.error} />
      ) : (list.data ?? []).length === 0 ? (
        <p className="muted">لا توجد مرفقات على هذا المستند.</p>
      ) : (
        <DataTable<Attachment>
          columns={[
            { key: "original_name", header: "الملف", emphasis: "name", render: (attachment) => attachment.original_name },
            { key: "size", header: "الحجم", numeric: true, render: (attachment) => attachment.size != null ? `${(attachment.size / 1024).toFixed(1)} KB` : "—" },
            { key: "uploaded_by_name", header: "رفعه", render: (attachment) => attachment.uploaded_by_name ?? "—" },
            { key: "created_at", header: "التاريخ", date: true, render: (attachment) => fmtDateDMY(attachment.created_at) },
            {
              key: "actions",
              header: "إجراءات",
              render: (attachment) => (
                <>
                  <button type="button" className="btn btn-sm" onClick={() => download(attachment)}>
                    تنزيل
                  </button>{" "}
                  {canDelete && (
                    <button type="button" className="btn btn-sm btn-danger" onClick={() => remove(attachment)}>
                      حذف
                    </button>
                  )}
                </>
              ),
            },
          ]}
          rows={list.data ?? []}
          rowKey={(attachment) => attachment.id}
          tableClassName="table--mobile-cards"
        />
      )}
      {canUpload ? (
        <>
          <div style={{ marginTop: "0.5rem", display: "flex", gap: "0.5rem", alignItems: "center" }}>
            <input
              ref={fileRef}
              type="file"
              accept={ACCEPTED}
              disabled={uploading}
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) void upload(f);
              }}
            />
            {uploading && <span className="muted small">جارٍ الرفع…</span>}
          </div>
          <p className="muted small">الأنواع المسموحة: pdf / jpg / png / xlsx / docx — حتى 10 ميجابايت.</p>
        </>
      ) : (
        <p className="muted small">رفع المرفقات يحتاج صلاحية الإنشاء في المرفقات — يمكنك تنزيل المرفقات الموجودة.</p>
      )}
    </Card>
  );
}
