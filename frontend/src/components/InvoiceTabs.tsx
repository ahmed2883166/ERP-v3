// شريط تابات شاشة الفاتورة (بيع/شراء) — تقسيم الشاشة زي أودو:
// «البنود» (مفتوح افتراضيًا) · «بيانات إضافية» · «القيود المحاسبية».
//
// الشكل: شريط هادي بلا صناديق ولا حدود — عناوين على الصفحة نفسها، والتاب
// المفتوح عليه خط قصير رفيع بلون البرنامج يتحرك بين التابات بدل ما يومض،
// وعنوانه أثقل قليلًا. الباقي رمادي، والهوفر يغمّق العنوان وحده.
//
// كل لوحة تفضل مركّبة ومخفية بالـCSS مش بالـunmount: اللي المستخدم يكتبه في
// تاب ما يضيعش لما يتنقل لغيره، وكل حقول الشاشة موجودة في الصفحة زي ما كانت
// (التابات تنظيم للعرض، مش حذف لحقول).
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";

export type InvoiceTabKey = "lines" | "extra" | "journal";

export const INVOICE_TABS: { key: InvoiceTabKey; label: string }[] = [
  { key: "lines", label: "البنود" },
  { key: "extra", label: "بيانات إضافية" },
  { key: "journal", label: "القيود المحاسبية" },
];

export function InvoiceTabs({
  active,
  onChange,
  idPrefix = "invoice",
}: {
  active: InvoiceTabKey;
  onChange: (tab: InvoiceTabKey) => void;
  /** بادئة معرّفات التابات: شاشتان (بيع/شراء) على نفس الصفحة ما يتعارضوش. */
  idPrefix?: string;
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
    <div className="invoice-tabs" ref={stripRef} role="tablist" aria-label="أقسام الفاتورة">
      {INVOICE_TABS.map((tab) => (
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

export function InvoiceTabPanel({
  tab,
  active,
  idPrefix = "invoice",
  children,
}: {
  tab: InvoiceTabKey;
  active: boolean;
  idPrefix?: string;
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
