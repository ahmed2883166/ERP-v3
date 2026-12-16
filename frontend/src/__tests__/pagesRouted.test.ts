// حارس: الشاشات المتعمولة لازم تكون موصولة فعلًا.
// كل صفحة في pages/logistics لها ذكر في App.tsx (مسار أو lazy import)،
// ولا شاشة تُرندَر من pages/Stubs وفيه لها تنفيذ حقيقي في pages/.
import { describe, expect, it } from "vitest";

// نقرأ الملفات كنص عبر Vite بدل وحدات Node، حتى يبقى الفحص داخل tsconfig.app.
const raw = <T extends Record<string, string>>(files: T) => files;

const appSource = raw(
  import.meta.glob("../App.tsx", { query: "?raw", import: "default", eager: true }) as Record<string, string>,
)["../App.tsx"];

const pageSources = raw(
  import.meta.glob("../pages/**/*.tsx", { query: "?raw", import: "default", eager: true }) as Record<string, string>,
);

const exportedPages = (source: string) =>
  [...source.matchAll(/export function (\w+Page)\s*\(/g)].map((match) => match[1]);

describe("الشاشات المتعمولة موصولة", () => {
  it("كل صفحة في pages/logistics مذكورة في App.tsx", () => {
    const missing: string[] = [];
    for (const [path, source] of Object.entries(pageSources)) {
      if (!path.startsWith("../pages/logistics/")) continue;
      for (const name of exportedPages(source)) {
        if (!appSource.includes(name)) missing.push(`${path} → ${name}`);
      }
    }
    expect(missing).toEqual([]);
  });

  it("لا تُرندَر شاشة من Stubs وفيه لها تنفيذ حقيقي", () => {
    const stubbed = [
      ...appSource.matchAll(/pages\/Stubs"\)\.then\(\(m\) => \(\{ default: m\.(\w+) \}\)\)/g),
    ].map((match) => match[1]);
    const real = new Set<string>();
    for (const [path, source] of Object.entries(pageSources)) {
      if (path.endsWith("Stubs.tsx")) continue;
      for (const name of exportedPages(source)) real.add(name);
    }
    expect(stubbed.filter((name) => real.has(name))).toEqual([]);
  });
});
