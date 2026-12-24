import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

/** إجراءات الصف: الأساسي ظاهر افتراضيًا، ويمكن جمع كل الأزرار في «…» عند ضيق مساحة الصف. */
export function RowActions({
  primary,
  children,
  compact = false,
  menuOnly = false,
  mobileActions,
}: {
  primary?: ReactNode;
  children?: ReactNode;
  /** On compact list layouts, move primary actions into the ellipsis menu. */
  compact?: boolean;
  /** Put all actions behind the ellipsis when the row cannot fit them. */
  menuOnly?: boolean;
  /** Extra actions shown only inside the compact mobile menu. */
  mobileActions?: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const more = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent) => {
      const target = event.target as Node | null;
      if (box.current?.contains(target)) return;
      // القائمة بتترسم في portal بره الصندوق: ضغطة على بند جوّاها لازم
      // توصل للبند، مش تقفل القائمة قبل mouseup فيضيع الضغط.
      if (target instanceof Element && target.closest(".row-actions-pop")) return;
      setOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  // في وضع «كل الإجراءات في ⋯» القائمة لازم تفتح حتى لو مفيش children
  // (بعض الشاشات بتبعت primary + mobileActions بس).
  const hasMenu =
    Boolean(children) ||
    (compact && Boolean(primary || mobileActions)) ||
    (menuOnly && Boolean(primary || mobileActions));

  return (
    <div className={`row-actions-menu${compact ? " row-actions-menu--compact" : ""}${menuOnly ? " row-actions-menu--only" : ""}`} ref={box}>
      {compact ? <div className="row-actions-primary">{primary}</div> : primary}
      {hasMenu ? (
        <>
          <button
            className="btn btn-ghost btn-sm row-actions-more"
            type="button"
            aria-haspopup="menu"
            aria-expanded={open}
            title="إجراءات أخرى"
            ref={more}
            onClick={() => {
              const rect = more.current?.getBoundingClientRect();
              setPos(rect ? { top: rect.bottom + 4, left: rect.left } : null);
              setOpen((value) => !value);
            }}
          >
            …
          </button>
          {open && pos
            ? createPortal(
                <div
                  className={`row-actions-pop${compact ? " row-actions-pop--compact" : ""}${menuOnly ? " row-actions-pop--only" : ""}`}
                  role="menu"
                  style={{ position: "fixed", top: pos.top, left: pos.left, right: "auto" }}
                  onClick={() => setOpen(false)}
                >
                  {/* بند واحد لكل إجراء: لو فيه children منعرضهم هم بس. الشاشة
                      اللي بتبعت الاتنين كانت القائمة فيها بندين متطابقين. */}
                  {compact && !children && (
                    <div className="row-actions-mobile">
                      {mobileActions}
                      {primary}
                    </div>
                  )}
                  {children}
                </div>,
                document.body,
              )
            : null}
        </>
      ) : null}
    </div>
  );
}
