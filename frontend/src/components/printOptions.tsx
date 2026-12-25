// خيارات ورقة الطباعة: مستوى التفصيل، الأعمدة، السطور الصفرية، التوقيعات.
// تُحفظ لكل مستخدم ولكل نوع مستند في المتصفح (localStorage) فتكون
// افتراضًا في المرة القادمة، ويغيّرها المستخدم في أي طبعة بلا أن يغيّر
// افتراضه — ثم يقرر «احفظ كافتراضي» أو يتركها لهذه المرة.
import { useCallback, useEffect, useState } from "react";

export type PrintDetail = "totals" | "lines" | "lines_codes";
export type PrintColumns = "debit_credit" | "balance";

export interface PrintOptions {
  /** إجماليات المجموعات فقط / بنود / بنود + أكواد الحسابات. */
  detail: PrintDetail;
  /** مدين + دائن + رصيد / رصيد فقط. */
  columns: PrintColumns;
  /** إظهار الحسابات التي رصيدها صفر (مخفية افتراضيًا). */
  showZeros: boolean;
  /** توقيعا المحاسب والمدير أسفل الورقة. */
  signatures: boolean;
}

export const DEFAULT_PRINT_OPTIONS: PrintOptions = {
  detail: "lines_codes",
  columns: "debit_credit",
  showZeros: false,
  signatures: true,
};

const keyFor = (docType: string, userId?: number | string) => `print-options:${userId ?? "anon"}:${docType}`;

function readOptions(docType: string, userId?: number | string): PrintOptions {
  try {
    const raw = window.localStorage.getItem(keyFor(docType, userId));
    if (!raw) return DEFAULT_PRINT_OPTIONS;
    const saved = JSON.parse(raw) as Partial<PrintOptions>;
    return { ...DEFAULT_PRINT_OPTIONS, ...saved };
  } catch {
    return DEFAULT_PRINT_OPTIONS;
  }
}

/** خيارات محفوظة لكل مستخدم/نوع مستند + حفظ الافتراضي عند الطلب. */
export function usePrintOptions(docType: string, userId?: number | string) {
  const [options, setOptions] = useState<PrintOptions>(() => readOptions(docType, userId));
  // تغيير النوع/المستخدم يعيد قراءة الافتراضي المحفوظ.
  useEffect(() => {
    setOptions(readOptions(docType, userId));
  }, [docType, userId]);
  const saveDefault = useCallback(() => {
    try {
      window.localStorage.setItem(keyFor(docType, userId), JSON.stringify(options));
    } catch {
      // تخزين المتصفح قد يكون معطّلًا: الاختيار يظل ساريًا لهذه الطبعة.
    }
  }, [docType, options, userId]);
  return { options, setOptions, saveDefault };
}

/** الخيارات التي تؤثر فعلًا في التقرير المعروض — تُخفى البقية فلا يظهر
 *  للمستخدم مفتاح لا يغيّر شيئًا في شاشته ولا في ورقته. */
export interface PrintControls {
  detail?: boolean;
  columns?: boolean;
  zeros?: boolean;
  signatures?: boolean;
}

const ALL_CONTROLS: Required<PrintControls> = {
  detail: true,
  columns: true,
  zeros: true,
  signatures: true,
};

/**
 * شريط خيارات التقرير — يعيش على شاشة التقرير نفسها فوق النتيجة، فيرى
 * المستخدم أثر كل اختيار فورًا، ويطبع زر «طباعة» ما يراه بلا نافذة إعدادات.
 */
export function PrintOptionsBar({
  options,
  onChange,
  onSaveDefault,
  controls = ALL_CONTROLS,
}: {
  options: PrintOptions;
  onChange: (next: PrintOptions) => void;
  onSaveDefault: () => void;
  controls?: PrintControls;
}) {
  const show = { ...ALL_CONTROLS, ...controls };
  if (!show.detail && !show.columns && !show.zeros && !show.signatures) return null;
  return (
    <div className="print-options" role="group" aria-label="خيارات التقرير">
      {show.detail && (
        <label className="field">
          <span>مستوى التفصيل</span>
          <select
            value={options.detail}
            onChange={(e) => onChange({ ...options, detail: e.target.value as PrintDetail })}
          >
            <option value="totals">إجماليات المجموعات</option>
            <option value="lines">بنود</option>
            <option value="lines_codes">بنود + أكواد الحسابات</option>
          </select>
        </label>
      )}
      {show.columns && (
        <label className="field">
          <span>الأعمدة</span>
          <select
            value={options.columns}
            onChange={(e) => onChange({ ...options, columns: e.target.value as PrintColumns })}
          >
            <option value="debit_credit">مدين + دائن + رصيد</option>
            <option value="balance">رصيد فقط</option>
          </select>
        </label>
      )}
      {show.zeros && (
        <label className="field checkbox-field">
          <input
            type="checkbox"
            checked={options.showZeros}
            onChange={(e) => onChange({ ...options, showZeros: e.target.checked })}
          />
          <span>إظهار الحسابات الصفرية</span>
        </label>
      )}
      {show.signatures && (
        <label className="field checkbox-field">
          <input
            type="checkbox"
            checked={options.signatures}
            onChange={(e) => onChange({ ...options, signatures: e.target.checked })}
          />
          <span>التوقيعات</span>
        </label>
      )}
      <button type="button" className="btn btn-sm btn-outline-secondary" onClick={onSaveDefault}>
        احفظ كافتراضي
      </button>
    </div>
  );
}
