// زرار موحّد بدل <button className="btn ..."> الخام: نفس الكلاسات الموجودة
// (مفيش تغيير في الشكل)، بس مكان واحد يحدد الأنواع والأحجام.
import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";

export type ButtonVariant =
  | "primary"
  | "secondary"
  | "outline-primary"
  | "outline-secondary"
  | "outline-danger"
  | "danger";

const VARIANT_CLASS: Record<ButtonVariant, string> = {
  primary: "btn-primary",
  secondary: "btn-outline-secondary",
  "outline-primary": "btn-outline-primary",
  "outline-secondary": "btn-outline-secondary",
  "outline-danger": "btn-outline-danger",
  danger: "btn-danger",
};

export const Button = forwardRef<
  HTMLButtonElement,
  ButtonHTMLAttributes<HTMLButtonElement> & {
    variant?: ButtonVariant;
    size?: "sm";
    /** الشاشات اللي لسه على الكلاسات القديمة (btn-small/btn-ghost/btn-primary):
     *  plain بيستخدم className زي ما هو من غير ما يضيف btn — صفر تغيير بصري. */
    plain?: boolean;
  }
>(function Button(
  { variant = "primary", size, className = "", plain = false, type = "button", children, ...rest },
  ref,
) {
  const classes = plain
    ? className
    : ["btn", VARIANT_CLASS[variant], size === "sm" ? "btn-sm" : "", className]
        .filter(Boolean)
        .join(" ");
  return (
    <button ref={ref} type={type} className={classes} {...rest}>
      {children}
    </button>
  );
});

/** زرار أيقونة: لازم --label عشان قارئ الشاشة (aria-label + title). */
export function IconButton({
  label,
  variant = "outline-secondary",
  size,
  className = "",
  type = "button",
  children,
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  label: string;
  variant?: ButtonVariant;
  size?: "sm";
}) {
  return (
    <Button
      variant={variant}
      size={size}
      type={type}
      className={["btn-icon", className].filter(Boolean).join(" ")}
      aria-label={label}
      title={label}
      {...rest}
    >
      {children as ReactNode}
    </Button>
  );
}
