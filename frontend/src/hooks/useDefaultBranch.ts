import { useState } from "react";
import { getActiveBranch } from "../api";
import { useAuth } from "../auth";

/**
 * الفرع الافتراضي لشاشة إنشاء (بند ٩٩ في تقرير ١٦ ديسمبر):
 * شاشات الإنشاء كانت تبدأ بفرع فارغ فتطلب من المستخدم اختيار فرع كل مرة،
 * وقد يحفظ على غير الفرع الذي يعمل عليه في الترويسة.
 *
 * الترتيب: الفرع النشط في الترويسة، وإلا فرع المستخدم، وإلا فاضي (السلوك القديم).
 */
export function resolveDefaultBranch(
  userBranch?: number | string | null,
): string {
  const active = getActiveBranch();
  if (active && active !== "all") return active;
  return userBranch ? String(userBranch) : "";
}

/**
 * نفس توقيع useState: `const [branch, setBranch] = useDefaultBranch()`.
 * العنصر الثالث هو القيمة الافتراضية، تستخدمها شاشات «جديد» لإعادة الضبط
 * على الفرع النشط بدل تفريغه.
 */
export function useDefaultBranch(): [
  string,
  (value: string) => void,
  string,
] {
  const { user } = useAuth();
  const fallback = resolveDefaultBranch(user?.branch);
  const [branch, setBranch] = useState<string>(fallback);
  return [branch, setBranch, fallback];
}
