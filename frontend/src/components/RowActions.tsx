import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

/** إجراءات الصف: الإجراء الأساسي ظاهر، والباقي داخل قائمة «…»
 *  حتى يبقى الصف في سطر واحد بارتفاع ثابت (docs/ui-table-standard-ar.md). */
export function RowActions({
  primary,
  children,
}: {
  primary?: ReactNode;
  children?: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const more = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent) => {
      if (box.current && !box.current.contains(event.target as Node)) setOpen(false);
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

  return (
    <div className="row-actions-menu" ref={box}>
      {primary}
      {children ? (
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
                  className="row-actions-pop"
                  role="menu"
                  style={{ position: "fixed", top: pos.top, left: pos.left, right: "auto" }}
                  onClick={() => setOpen(false)}
                >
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
