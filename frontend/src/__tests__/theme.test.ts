import { describe, expect, it } from "vitest";
import { applyTheme, cachedTheme, isThemeName } from "../theme";

describe("theme", () => {
  it("validates theme names", () => {
    expect(isThemeName("dark")).toBe(true);
    expect(isThemeName("neon")).toBe(false);
  });

  it("applies and caches the theme", () => {
    applyTheme("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(document.documentElement.dataset.bsTheme).toBe("dark");
    expect(cachedTheme()).toBe("dark");
    applyTheme("emerald");
    expect(document.documentElement.dataset.bsTheme).toBe("light");
    expect(cachedTheme()).toBe("emerald");
  });
});
