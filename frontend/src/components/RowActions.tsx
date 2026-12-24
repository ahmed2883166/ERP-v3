import { isValidElement, useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

/** بصمة الإجراء: النص الظاهر + نوع العنصر + كود المعالج.
 *  المقارنة بالنص وحده كانت هتسقط إجراءين مختلفين ليهم نفس الاسم. */
function actionSignature(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return `text:${String(node).trim()}`;
  if (Array.isArray(node)) return node.map(actionSignature).join("~");
  if (!isValidElement(node)) return "";
  const props = node.props as {
    children?: ReactNode;
    onClick?: unknown;
    "aria-label"?: string;
    title?: string;
  };
  const label = actionLabel(props.children) || props["aria-label"] || props.title || "";
  const type =
    typeof node.type === "string"
      ? node.type
      : ((node.type as { displayName?: string; name?: string }).displayName ??
        (node.type as { name?: string }).name ??
        "");
  // كود المعالج كما هو مكتوب: دالتان مختلفتان بنفس النص = إجراآن مختلفان.
  const handler = typeof props.onClick === "function" ? String(props.onClick) : "";
  return `${label}|${type}|${handler}`;
}

/** نص الزر الظاهر — للمقارنة بين `mobileActions` و`children`. */
function actionLabel(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node).trim();
  if (Array.isArray(node)) return node.map(actionLabel).join(" ").trim();
  if (isValidElement(node)) {
    const props = node.props as { children?: ReactNode; "aria-label"?: string; title?: string };
    return actionLabel(props.children) || props["aria-label"] || props.title || "";
  }
  return "";
}

/** إجراءات `mobileActions` بعد إسقاط **المطابق تمامًا** لما في `children`
 *  (نفس النص ونفس نوع العنصر ونفس المعالج). إجراء بنفس الاسم بمعالج مختلف
 *  ما بيتشالش — الشاشة صاحبة الاسم تغيّره. */
function withoutDuplicates(mobileActions: ReactNode, children: ReactNode): ReactNode {
  const childSignatures = (Array.isArray(children) ? children.flat() : [children])
    .map(actionSignature)
    .filter(Boolean);
  const taken = new Set(childSignatures);
  if (!taken.size) return mobileActions;
  const labels = new Set(
    (Array.isArray(children) ? children.flat() : [children]).map(actionLabel).filter(Boolean),
  );
  const kept: ReactNode[] = [];
  for (const node of Array.isArray(mobileActions) ? mobileActions.flat() : [mobileActions]) {
    const signature = actionSignature(node);
    if (signature && taken.has(signature)) continue;
    // نفس الاسم بمعالج مختلف: الاتنين بيفضلوا، وبنحذّر المطوّر في التطوير بس —
    // المستخدم بيشوف زرّين بنفس الاسم وواحد منهم بيعمل حاجة تانية.
    const label = actionLabel(node);
    if (import.meta.env.DEV && label && labels.has(label)) {
      console.warn(
        `RowActions: الإجراء «${label}» متكرر بمعالج مختلف في نفس القائمة — غيّر الاسم في الشاشة.`,
      );
    }
    kept.push(node);
  }
  return kept;
}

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
                  {compact && (
                    <div className="row-actions-mobile">
                      {withoutDuplicates(mobileActions, children)}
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
