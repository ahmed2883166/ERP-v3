import { useCallback, useRef, useState } from "react";

/**
 * حارس انشغال يمنع الإرسال المزدوج (بند ٦٦): ضغطتان سريعتان على «حفظ»
 * كانتا ترسلان طلبين وتُنشئان مستندين. الحالة وحدها لا تكفي لأن
 * `setState` غير متزامن، فالحارس مرجعه `ref` يُقفل لحظة الدخول.
 *
 * الاستخدام: `const { busy, guard } = useBusyGuard();`
 * ثم `void guard(async () => { ... })` و`disabled={busy}` على الزر.
 */
export function useBusyGuard(): {
  busy: boolean;
  guard: (fn: () => Promise<unknown>) => Promise<void>;
} {
  const locked = useRef(false);
  const [busy, setBusy] = useState(false);
  const guard = useCallback(async (fn: () => Promise<unknown>) => {
    if (locked.current) return;
    locked.current = true;
    setBusy(true);
    try {
      await fn();
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }, []);
  return { busy, guard };
}
