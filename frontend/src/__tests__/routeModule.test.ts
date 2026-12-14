import { describe, expect, it } from "vitest";
import { moduleForPath } from "../nav";
import type { MenuItem } from "../api";

const menus: MenuItem[] = [
  { key: "assets", label_ar: "الأصول", path: "/assets", module: "assets" },
  { key: "assets-counts", label_ar: "الجرد", path: "/assets/counts", module: "assets" },
  { key: "hr-leave", label_ar: "الإجازات", path: "/hr/leave-policy", module: "hr" },
  { key: "plain", label_ar: "بلا موديول", path: "/help" },
];

describe("moduleForPath", () => {
  it("matches the longest menu path prefix", () => {
    expect(moduleForPath("/assets/counts/12", menus)).toBe("assets");
    expect(moduleForPath("/assets/anything", menus)).toBe("assets");
    expect(moduleForPath("/assets", menus)).toBe("assets");
  });

  it("ignores trailing slashes", () => {
    expect(moduleForPath("/hr/leave-policy/", menus)).toBe("hr");
    expect(moduleForPath("/hr/leave-policy/edit", menus)).toBe("hr");
  });

  it("returns null for unknown or module-less paths", () => {
    expect(moduleForPath("/help", menus)).toBeNull();
    expect(moduleForPath("/not-a-screen", menus)).toBeNull();
    expect(moduleForPath("/", menus)).toBeNull();
  });
});
