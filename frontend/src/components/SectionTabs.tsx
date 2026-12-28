// شريط تابات لشاشة تجمع عدة أقسام (زي «إعدادات المرتبات»).
//
// نفس شكل تابات الفاتورة بالحرف (InvoiceTabs): شريط هادي بلا صناديق ولا
// حدود، عناوين على الصفحة نفسها، والتاب المفتوح عليه خط قصير رفيع بلون
// البرنامج يتحرك بين التابات، وعنوانه أثقل قليلًا. يستخدم كلاسات
// `invoice-tab*` نفسها فالمظهر والسلوك واحد ومفيش نسخة ثانية من التنسيق.
//
// الفرق الوحيد عن InvoiceTabs أن مفاتيح التابات نصية عامة (خمسة أقسام أو
// أكثر) لا ثلاثة مفاتيح فاتورة ثابتة.
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";

export function SectionTabs<K extends string>({
  tabs,
  active,
  onChange,
  idPrefix,
  ariaLabel,
}: {
  tabs: readonly { key: K; label: string }[];
  active: K;
  onChange: (tab: K) => void;
  /** بادئة معرّفات التابات — شاشتان على نفس الصفحة ما يتعارضوش. */
  idPrefix: string;
  ariaLabel: string;
}) {
  const stripRef = useRef<HTMLDivElement | null>(null);
  // موضع الخط المتحرك: يُقاس من زر التاب المفتوح نفسه (عرض نصه لا أكثر).
  const [marker, setMarker] = useState<{ left: number; width: number } | null>(null);

  const measure = () => {
    const strip = stripRef.current;
    if (!strip) return;
    const current = strip.querySelector<HTMLButtonElement>('[aria-selected="true"]');
    if (!current) return;
    setMarker({ left: current.offsetLeft, width: current.offsetWidth });
  };

  // القياس بعد الرسم مباشرة: قبلها الخط مخفي، فلا يقفز من مكان لمكان.
  useLayoutEffect(measure, [active]);

  useEffect(() => {
    const strip = stripRef.current;
    if (!strip) return;
    const remeasure = () => measure();
    window.addEventListener("resize", remeasure);
    const observer =
      typeof ResizeObserver === "undefined" ? null : new ResizeObserver(remeasure);
    observer?.observe(strip);
    // الخط العربي قد يتحمّل بعد أول رسم فيتغيّر عرض النص قليلًا.
    const fonts = typeof document === "undefined" ? undefined : document.fonts;
    fonts?.ready.then(remeasure).catch(() => undefined);
    return () => {
      window.removeEventListener("resize", remeasure);
      observer?.disconnect();
    };
  }, []);

  // على شاشة ضيقة الشريط بيتزحلق أفقيًا: التاب المفتوح يفضل ظاهر في مكانه.
  useEffect(() => {
    const strip = stripRef.current;
    const current = strip?.querySelector<HTMLButtonElement>('[aria-selected="true"]');
    current?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [active]);

  return (
    <div className="invoice-tabs" ref={stripRef} role="tablist" aria-label={ariaLabel}>
      {tabs.map((tab) => (
        <button
          key={tab.key}
          type="button"
          role="tab"
          id={`${idPrefix}-tab-${tab.key}`}
          aria-selected={active === tab.key}
          aria-controls={`${idPrefix}-panel-${tab.key}`}
          className={`invoice-tab${active === tab.key ? " is-active" : ""}`}
          onClick={() => onChange(tab.key)}
        >
          {tab.label}
        </button>
      ))}
      <span
        className="invoice-tab-marker"
        aria-hidden="true"
        style={marker ? { left: marker.left, width: marker.width, opacity: 1 } : undefined}
      />
    </div>
  );
}

export function SectionTabPanel({
  tab,
  active,
  idPrefix,
  children,
}: {
  tab: string;
  active: boolean;
  idPrefix: string;
  children: ReactNode;
}) {
  return (
    <div
      role="tabpanel"
      id={`${idPrefix}-panel-${tab}`}
      aria-labelledby={`${idPrefix}-tab-${tab}`}
      className={`invoice-tab-panel${active ? " is-active" : ""}`}
    >
      {children}
    </div>
  );
}
