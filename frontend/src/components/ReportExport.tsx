// أزرار تصدير التقرير (Excel/CSV) — تنزّل نفس بيانات الشاشة بنفس الفلاتر
// من نفس مسار الخادم، فتُحترم الصلاحية ونطاق الفرع كما في العرض تمامًا.
import { useState } from "react";
import { apiDownload } from "../api";

export type ExportFormat = "xlsx" | "csv";

const FORMAT_LABELS: Record<ExportFormat, string> = {
  xlsx: "تصدير Excel",
  csv: "تصدير CSV",
};

function fileStamp(): string {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/** اسم ملف من مسار التقرير: /reports/income-statement/ ← income-statement */
function fileBase(path: string): string {
  const clean = path.split("?")[0].replace(/\/+$/, "");
  return clean.split("/").filter(Boolean).pop() || "report";
}

export function ReportExport({
  path,
  query,
  branch,
  disabled = false,
  formats = ["xlsx", "csv"],
}: {
  /** مسار التقرير نفسه المعروض على الشاشة (بلا ?export). */
  path: string;
  /** نفس فلاتر الشاشة المطبَّقة (بلا علامة ?). */
  query: string;
  branch?: string;
  disabled?: boolean;
  formats?: ExportFormat[];
}) {
  const [busy, setBusy] = useState<ExportFormat | null>(null);
  const [error, setError] = useState<string | null>(null);

  const run = async (format: ExportFormat) => {
    setError(null);
    setBusy(format);
    try {
      const params = query ? `${query}&export=${format}` : `export=${format}`;
      const url = `${path}?${params}`;
      const filename = `${fileBase(path)}-${fileStamp()}.${format}`;
      if (branch === undefined) await apiDownload(url, filename);
      else await apiDownload(url, filename, { branch });
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "تعذّر تصدير التقرير");
    } finally {
      setBusy(null);
    }
  };

  return (
    <>
      {formats.map((format) => (
        <button
          key={format}
          className="btn"
          type="button"
          disabled={disabled || busy !== null}
          onClick={() => run(format)}
        >
          {busy === format ? "جارٍ التصدير…" : FORMAT_LABELS[format]}
        </button>
      ))}
      {error && <span className="muted">{error}</span>}
    </>
  );
}
