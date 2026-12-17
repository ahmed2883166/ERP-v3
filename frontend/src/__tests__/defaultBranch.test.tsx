// بند ٩٩ (تقرير ١٦ ديسمبر): الفرع النشط لا يُختار تلقائيًا في شاشات الإنشاء.
// الشاشات كانت تبدأ بفرع فارغ فتطلب اختياره كل مرة، وقد تُحفظ على غير الفرع
// الذي يعمل عليه المستخدم. الخطاف useDefaultBranch هو الحل الواحد لكل الشاشات،
// والفحص الساكن تحت يمنع أي شاشة إنشاء جديدة من الرجوع لـ useState("").
import { describe, expect, it, vi } from "vitest";
import { renderHook } from "@testing-library/react";

const userBranch: { value: number | undefined } = { value: 7 };

vi.mock("../auth", () => ({
  useAuth: () => ({ user: { branch: userBranch.value } }),
}));

import {
  resolveDefaultBranch,
  useDefaultBranch,
} from "../hooks/useDefaultBranch";

function setActive(value: string | null) {
  if (value === null) localStorage.removeItem("erp_branch");
  else localStorage.setItem("erp_branch", value);
}

describe("useDefaultBranch", () => {
  it("يبدأ بالفرع النشط في الترويسة", () => {
    setActive("3");
    userBranch.value = 7;
    expect(resolveDefaultBranch(userBranch.value)).toBe("3");
    const { result } = renderHook(() => useDefaultBranch());
    expect(result.current[0]).toBe("3");
    expect(result.current[2]).toBe("3");
  });

  it("«كل الفروع» يرجع لفرع المستخدم — لا يترك الحقل فارغًا", () => {
    setActive("all");
    userBranch.value = 7;
    expect(resolveDefaultBranch(7)).toBe("7");
    const { result } = renderHook(() => useDefaultBranch());
    expect(result.current[0]).toBe("7");
  });

  it("مستخدم بلا فرع يبقى فاضي زي السلوك القديم", () => {
    setActive(null);
    userBranch.value = undefined;
    expect(resolveDefaultBranch(undefined)).toBe("");
    const { result } = renderHook(() => useDefaultBranch());
    expect(result.current[0]).toBe("");
  });
});

// محتوى شاشات pages/ يُقرأ وقت البناء (?raw) بدل قراءة ملفات من القرص.
const PAGES = import.meta.glob("../pages/**/*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

// الشاشات التي حقل الفرع فيها فلتر عرض لا نموذج إنشاء: تبقى على useState("").
// تحويل فلتر تقرير لفرع افتراضي يغيّر نتيجة التقرير نفسها، وده خارج البند.
const FILTER_SCREENS = new Set([
  "Reports.tsx",
  "Stock.tsx",
  "StockMovements.tsx",
  "Batches.tsx",
  "Users.tsx",
  "Dashboard.tsx",
  "assets/Assets.tsx",
  "assets/PhysicalCounts.tsx",
  "permissions.tsx",
]);

// شكل تصريح الفرع الفارغ: مسافة بعد الفاصلة أو لا، ومع نوع صريح أو بلا،
// وبعلامتي تنصيص. الشكل المضغوط `const [branch,setBranch]=useState("")`
// كان بيفلت من فحص أضيق (بند ٩٩ — كشفه مراجعة ٩٩ب).
const EMPTY_BRANCH_DECL =
  /const \[branch\s*,\s*setBranch\]\s*=\s*useState\s*(<[^>]*>)?\s*\(\s*['"]\s*['"]\s*\)/;
const EMPTY_BRANCH_RESET = /setBranch\s*\(\s*['"]\s*['"]\s*\)/;

function pageEntries(): [string, string][] {
  return Object.entries(PAGES).map(([key, src]) => [
    key.replace("../pages/", ""),
    src,
  ]);
}

describe("فحص ساكن: كل شاشة إنشاء فيها حقل فرع تستخدم الخطاف", () => {
  it("لا شاشة إنشاء تبدأ بفرع فارغ", () => {
    const offenders = pageEntries()
      .filter(([rel]) => !FILTER_SCREENS.has(rel))
      .filter(([, src]) => EMPTY_BRANCH_DECL.test(src))
      .filter(([, src]) => !/useDefaultBranch\(\)/.test(src))
      .map(([rel]) => rel);
    expect(offenders).toEqual([]);
  });

  it("لا شاشة إنشاء تفرّغ الفرع عند «جديد»", () => {
    const offenders = pageEntries()
      .filter(([rel]) => !FILTER_SCREENS.has(rel))
      .filter(([, src]) => EMPTY_BRANCH_RESET.test(src))
      .map(([rel]) => rel);
    expect(offenders).toEqual([]);
  });

  it("يمسك الشكل المضغوط بلا مسافة وبلا نوع", () => {
    expect(EMPTY_BRANCH_DECL.test('const [branch,setBranch]=useState("");')).toBe(true);
    expect(EMPTY_BRANCH_DECL.test("const [branch, setBranch] = useState('');")).toBe(true);
    expect(EMPTY_BRANCH_DECL.test('const [branch, setBranch] = useState<string>("");')).toBe(true);
    expect(EMPTY_BRANCH_DECL.test('const [branch, setBranch] = useDefaultBranch();')).toBe(false);
    expect(EMPTY_BRANCH_RESET.test('setBranch("");')).toBe(true);
    expect(EMPTY_BRANCH_RESET.test("setBranch('');")).toBe(true);
    expect(EMPTY_BRANCH_RESET.test("setBranch(defaultBranch);")).toBe(false);
  });

  it("الفحص شايف الشاشات فعلًا (مش بيعدّي على قائمة فاضية)", () => {
    const withBranch = pageEntries().filter(([, src]) =>
      /const \[branch, setBranch\]/.test(src),
    );
    expect(withBranch.length).toBeGreaterThanOrEqual(27);
  });
});
