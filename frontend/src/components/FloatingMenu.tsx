// قائمة إجراءات صف تطفو فوق الجدول بدل ما تنقص عند حدوده.
// القائمة القديمة كانت position:absolute داخل .table-wrap، فأي صف قريب من
// آخر الجدول كانت قائمته تُقصّ ويختفي جزء من إجراءاته. الحل: رسمها في portal
// على body بموضع ثابت محسوب من موضع زر الإجراءات، مع فتحها لأعلى لو مفيش
// مساحة تحتها — وبلا أي تغيير في overflow الجداول نفسه.
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { createPortal } from "react-dom";

const GAP = 4;
const EDGE = 8;

export function FloatingMenu({
  anchor,
  onClose,
  children,
}: {
  /** زر الإجراءات الذي تُحسب القائمة من موضعه. */
  anchor: HTMLElement | null;
  onClose: () => void;
  children: ReactNode;
}) {
  const menuRef = useRef<HTMLDivElement>(null);
  const [style, setStyle] = useState<CSSProperties>({ visibility: "hidden" });

  useLayoutEffect(() => {
    const menu = menuRef.current;
    if (!anchor || !menu) return;
    const button = anchor.getBoundingClientRect();
    const box = menu.getBoundingClientRect();
    const viewportHeight = window.innerHeight;
    const viewportWidth = window.innerWidth;
    let top = button.bottom + GAP;
    if (top + box.height > viewportHeight - EDGE) {
      // مفيش مساحة تحت الزر: تفتح لفوق، وإن برضه مش كفاية تُثبَّت على الحافة.
      top = Math.max(EDGE, button.top - box.height - GAP);
    }
    // محاذاة لحافة الزر في اتجاه الكتابة (RTL: حافة اليمين).
    let left = button.right - box.width;
    if (left < EDGE) left = EDGE;
    if (left + box.width > viewportWidth - EDGE) left = viewportWidth - box.width - EDGE;
    setStyle({ top, left, visibility: "visible" });
  }, [anchor]);

  useEffect(() => {
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as Node | null;
      if (!target) return;
      if (menuRef.current?.contains(target) || anchor?.contains(target)) return;
      onClose();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    const onScroll = () => onClose();
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    // تمرير أي حاوية (الجدول نفسه) يحرّك الزر، فتُغلق القائمة بدل أن تطفو بعيدًا عنه.
    document.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", onScroll);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", onScroll);
    };
  }, [anchor, onClose]);

  return createPortal(
    <div ref={menuRef} className="row-menu row-menu-floating" style={style} role="menu">
      {children}
    </div>,
    document.body,
  );
}
