// بند ٩٩ (تقرير ١٦ ديسمبر) — الشاشات التي الفرع فيها جوّه كائن الفورم:
// هذه الشاشات لا تملك `const [branch, setBranch]` مستقلًا، فتعيين الفرع
// الابتدائي لازم يكون في `useState` نفسه عبر resolveDefaultBranch.
// هذا الفحص يمنع أي شاشة من الرجوع إلى `branch: ""`.
import { describe, expect, it, vi } from "vitest";

vi.mock("../auth", () => ({
  useAuth: () => ({ user: { branch: 7 } }),
}));

import { resolveDefaultBranch } from "../hooks/useDefaultBranch";

const PAGES = import.meta.glob("../pages/**/*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

describe("resolveDefaultBranch", () => {
  it("يستخدم الفرع النشط", () => {
    localStorage.setItem("erp_branch", "5");
    expect(resolveDefaultBranch()).toBe("5");
  });

  it("«كل الفروع» بلا فرع مستخدم يرجع فاضي", () => {
    localStorage.setItem("erp_branch", "all");
    expect(resolveDefaultBranch()).toBe("");
  });
});

describe("فحص ساكن: الفرع في كائنات الفورم يبدأ من الترويسة", () => {
  it("لا شاشة تبدأ بـ branch فارغ في كائن الفورم", () => {
    const offenders = Object.entries(PAGES)
      .filter(([, src]) => /branch:\s*""/.test(src))
      .map(([k]) => k.replace("../pages/", ""));
    expect(offenders).toEqual([]);
  });

  it("لا شاشة تفرّغ fromBranch عند الإنشاء", () => {
    const offenders = Object.entries(PAGES)
      .filter(([, src]) => /const \[fromBranch, setFromBranch\] = useState\(""\)/.test(src))
      .map(([k]) => k.replace("../pages/", ""));
    expect(offenders).toEqual([]);
  });
});
