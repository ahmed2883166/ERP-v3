// أزرار النقل بين «مستحق» و«غير مستحق» — مكوّن واحد لكل الشاشات (قرار ٢ يناير).
//
// قبل كده كل شاشة كانت بتعتمد على علامة اختيار وحدها، فالمستخدم ما كانش
// عارف إزاي ينقل موظف من تاب للتاني. المكوّن بيوفّر:
//   * زرار صريح لكل صف: «نقله للمستحقين» أو «شيله من المستحقين»
//   * «إضافة الكل» في تاب غير المستحقين
//   * سجل حركات ظاهر في الشاشة: مين نقل ومتى (يُبنى من المستخدم الحالي)
// الشاشة اللي بتستخدمه بتحدد `selected` (المستحقين) وبتستقبل التغيير،
// فالسلوك واحد في العلاوات والمكافآت وبدل العطلات والأجر التأميني.
import { useMemo } from "react";
import { Button } from "./Button";

export type EligibilityMove = {
  employeeId: number;
  employeeName: string;
  action: "add" | "remove";
  at: string;
  by: string;
};

export function moveLabel(direction: "add" | "remove"): string {
  return direction === "add" ? "نقله للمستحقين" : "شيله من المستحقين";
}

/** يبني حركة موثّقة بالوقت والمستخدم — تُعرض في الشاشة وتُسجَّل مع المستند. */
export function recordMove(
  employeeId: number,
  employeeName: string,
  action: "add" | "remove",
  by: string,
  at: Date = new Date(),
): EligibilityMove {
  return {
    employeeId,
    employeeName,
    action,
    at: at.toLocaleTimeString("ar-EG", { hour: "2-digit", minute: "2-digit" }),
    by,
  };
}

export function EligibilityMoveButton({
  direction,
  employeeName,
  onClick,
  disabled,
}: {
  direction: "add" | "remove";
  employeeName: string;
  onClick: () => void;
  disabled?: boolean;
}) {
  return (
    <Button
      variant="outline-secondary"
      size="sm"
      type="button"
      disabled={disabled}
      aria-label={`${moveLabel(direction)} — ${employeeName}`}
      onClick={onClick}
    >
      {moveLabel(direction)}
    </Button>
  );
}

export function AddAllButton({
  count,
  onClick,
  disabled,
}: {
  count: number;
  onClick: () => void;
  disabled?: boolean;
}) {
  return (
    <Button variant="outline-secondary" size="sm" type="button" disabled={disabled || count === 0} onClick={onClick}>
      إضافة الكل ({count})
    </Button>
  );
}

/** آخر الحركات في هذه الجلسة — «مين نقل ومتى» ظاهر للمستخدم. */
export function EligibilityMoveLog({ moves }: { moves: EligibilityMove[] }) {
  const last = useMemo(() => moves.slice(-6).reverse(), [moves]);
  if (last.length === 0) return null;
  return (
    <div className="muted small" role="status" aria-live="polite" style={{ marginBottom: "0.4rem" }}>
      <strong>آخر الحركات:</strong>{" "}
      {last.map((m, index) => (
        <span key={`${m.employeeId}-${m.action}-${index}`}>
          {m.by} — {m.employeeName}: {m.action === "add" ? "للمستحقين" : "خارج المستحقين"} ({m.at})
          {index < last.length - 1 ? " · " : ""}
        </span>
      ))}
    </div>
  );
}
