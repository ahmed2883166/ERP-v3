// الطباعة المباشرة: زر «طباعة» في شاشة التقرير يطبع الورقة التي يراها
// المستخدم — بلا نافذة معاينة وبلا نافذة إعدادات تحجب الطباعة.
//
// الورقة تُبنى من نفس بيانات الشاشة (نفس الفترة/الفرع/البنود/خيارات العرض)،
// وتُرسم خارج الشاشة عند الضغط على الزر، ثم تُطبع وحدها لأن CSS الطباعة
// (index.css) لا يطبع إلا `.print-area`.
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { usePaperRule, type PrintPaper } from "./PrintPreview";

/** حالة الطباعة المباشرة: start يركّب الورقة، stop يزيلها بعد انتهاء الطباعة. */
export function useReportPrint() {
  const [printing, setPrinting] = useState(false);
  const start = useCallback(() => setPrinting(true), []);
  const stop = useCallback(() => setPrinting(false), []);
  return { printing, start, stop };
}

/**
 * حاوية الورقة الجاهزة للطباعة المباشرة.
 *
 * تركب الورقة خارج الشاشة (فلا تُرى ولا تزاحم التخطيط)، وتنتظر تحميل الخطوط
 * ورسم الصفحات حتى يكتمل قياس الورقة وترقيمها — الطباعة قبل القياس تُخرج
 * صفحة واحدة بلا ترقيم — ثم تفتح نافذة الطباعة، وتزيل الورقة بعد إغلاقها.
 */
export function ReportPrintHost({
  paper = "a4",
  onDone,
  children,
}: {
  paper?: PrintPaper;
  /** يُنادى بعد إغلاق نافذة الطباعة فتزال الورقة من الصفحة. */
  onDone: () => void;
  children: ReactNode;
}) {
  usePaperRule(paper);
  const onDoneRef = useRef(onDone);
  onDoneRef.current = onDone;
  const [opened, setOpened] = useState(false);

  useEffect(() => {
    if (opened) return;
    let cancelled = false;
    const timers: number[] = [];
    const fire = () => {
      if (cancelled) return;
      setOpened(true);
      window.print();
    };
    const fonts = (document as Document & { fonts?: FontFaceSet }).fonts;
    if (fonts?.ready) {
      fonts.ready.then(() => timers.push(window.setTimeout(fire, 80))).catch(() => timers.push(window.setTimeout(fire, 80)));
    } else {
      timers.push(window.setTimeout(fire, 80));
    }
    return () => {
      cancelled = true;
      timers.forEach((timer) => window.clearTimeout(timer));
    };
  }, [opened]);

  useEffect(() => {
    if (!opened) return;
    let finished = false;
    const finish = () => {
      if (finished) return;
      finished = true;
      onDoneRef.current();
    };
    window.addEventListener("afterprint", finish, { once: true });
    // شبّاك احتياطي: متصفح لا يطلق afterprint لا يترك الورقة معلّقة في الصفحة.
    const fallback = window.setTimeout(finish, 60_000);
    return () => {
      window.clearTimeout(fallback);
      window.removeEventListener("afterprint", finish);
    };
  }, [opened]);

  return (
    <div className="report-print-host" aria-hidden="true">
      <div className={`print-area print-classic print-bare paper-${paper}`} dir="rtl">
        {children}
      </div>
    </div>
  );
}
