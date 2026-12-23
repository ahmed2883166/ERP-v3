// زر طباعة مستند: يجلب ورقة المستند من الخادم ثم يفتح معاينة الطباعة.
//
// الورقة تُبنى في الخادم (printing/documents.py) لأن المبلغ بالحروف ونطاق
// الشركة/الفرع ورمز QR للفاتورة الإلكترونية كلها هناك — فلا تُعاد في كل
// شاشة نسخة ثانية من الترويسة أو من قاعدة التفقيط.
import { useEffect, useState } from "react";
import { apiGet, companyIdOf } from "../api";
import { useAuth } from "../auth";
import { ErrorBox } from "./ui";
import { PrintPreview, type PrintDocType, type PrintDocument } from "./PrintPreview";

interface PrintDocumentButtonProps {
  docType: PrintDocType;
  id: number;
  label?: string;
  /** يفتح المعاينة فورًا بلا ضغط الزر — لشاشة تفتح «طباعة» من قائمة صف. */
  open?: boolean;
  /** يُنادى عند إغلاق المعاينة، حتى تُصفَّر الحالة في الشاشة الأم. */
  onClose?: () => void;
}

export function PrintDocumentButton({ docType, id, label = "طباعة", open: openOnMount, onClose }: PrintDocumentButtonProps) {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [sheet, setSheet] = useState<PrintDocument | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const open = async () => {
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
  };

  useEffect(() => {
    if (openOnMount) void open();
    // الفتح التلقائي مرة واحدة لكل (نوع، معرّف): إعادة الفتح عند كل رسم
    // تفتح معاينة جديدة بعد إغلاقها.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openOnMount, docType, id]);

  return (
    <>
      <button type="button" className="btn btn-sm btn-outline-secondary" disabled={busy} onClick={() => void open()}>
        {busy ? "جارٍ التجهيز…" : label}
      </button>
      {error && <ErrorBox message={error} />}
      {sheet && (
        <PrintPreview
          docType={docType}
          document={sheet}
          title={sheet.title}
          onClose={() => {
            setSheet(null);
            onClose?.();
          }}
        />
      )}
    </>
  );
}
