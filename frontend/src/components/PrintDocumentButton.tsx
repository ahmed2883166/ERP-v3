// زر طباعة مستند: يجلب ورقة المستند من الخادم ثم يفتح معاينة الطباعة.
//
// الورقة تُبنى في الخادم (printing/documents.py) لأن المبلغ بالحروف ونطاق
// الشركة/الفرع ورمز QR للفاتورة الإلكترونية كلها هناك — فلا تُعاد في كل
// شاشة نسخة ثانية من الترويسة أو من قاعدة التفقيط.
import { useCallback, useEffect, useState } from "react";
import { apiGet, companyIdOf } from "../api";
import { useAuth } from "../auth";
import { ErrorBox } from "./ui";
import { PrintPreview, type PrintDocType, type PrintDocument } from "./PrintPreview";

interface PrintDocumentButtonProps {
  docType: PrintDocType;
  id: number;
  label?: string;
  /**
   * وضع مُدار: الصفحة تفتح المعاينة بنفسها (للأزرار داخل قوائم الصفوف).
   * قائمة إجراءات الصف تُفكَّك عند أي نقرة، فزر بداخلها يفقد المعاينة
   * التي فتحها؛ هنا تُرفع الحالة إلى الصفحة وتبقى المعاينة معروضة.
   */
  open?: boolean;
  onClose?: () => void;
}

export function PrintDocumentButton({ docType, id, label = "طباعة", open, onClose }: PrintDocumentButtonProps) {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [sheet, setSheet] = useState<PrintDocument | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const controlled = open !== undefined;

  const load = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      const query = companyId ? `?company=${companyId}` : "";
      setSheet(await apiGet<PrintDocument>(`/printing/documents/${docType}/${id}/${query}`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تجهيز ورقة المستند");
    } finally {
      setBusy(false);
    }
  }, [companyId, docType, id]);

  // الوضع المُدار: الورقة تُجلب مرة عند فتح المعاينة، وتُنسى عند إغلاقها
  // حتى لا تظهر ورقة مستند آخر عند الفتح التالي.
  useEffect(() => {
    if (!controlled || !open) return;
    setSheet(null);
    void load();
  }, [controlled, open, load]);

  const close = () => {
    setSheet(null);
    onClose?.();
  };

  if (controlled) {
    return (
      <>
        {error && <ErrorBox message={error} />}
        {open && sheet && (
          <PrintPreview docType={docType} document={sheet} title={sheet.title} onClose={close} />
        )}
      </>
    );
  }

  return (
    <>
      <button type="button" className="btn btn-sm btn-outline-secondary" disabled={busy} onClick={() => void load()}>
        {busy ? "جارٍ التجهيز…" : label}
      </button>
      {error && <ErrorBox message={error} />}
      {sheet && <PrintPreview docType={docType} document={sheet} title={sheet.title} onClose={close} />}
    </>
  );
}
