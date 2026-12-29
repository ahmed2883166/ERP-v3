// حارس الروابط الداخلية: أي `to="/..."` أو `navigate("/...")` في الواجهة
// لازم يكون له مسار فعلي في App.tsx. السبب: شيل شاشة (زي ما حصل مع
// «تقارير تكلفة المشاريع» و«المخزون» و«أعمار الذمم») بيخلي زرار قديم في
// شاشة تانية يودّي المستخدم على 404 — والمراجعة رفضت دفعة كاملة بسبب ده.
// الاختبار يقرأ المسارات من App.tsx نفسه، فمافيش قائمة يدوية تتقادم.
import { describe, expect, it } from "vitest";

const appSource = import.meta.glob("../App.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
})["../App.tsx"] as string;

const sources = import.meta.glob("../**/*.{ts,tsx}", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

function routes(): string[] {
  return [...appSource.matchAll(/<Route\s+path="([^"]+)"/g)].map((match) => match[1]);
}

function routeExists(target: string, all: string[]): boolean {
  const clean = target.split("?")[0].split("#")[0];
  if (all.includes(clean)) return true;
  return all.some((route) => {
    if (!route.includes(":")) return false;
    const pattern = `^${route.replace(/:[^/]+/g, "[^/]+")}$`;
    return new RegExp(pattern).test(clean);
  });
}

describe("روابط الواجهة الداخلية", () => {
  it("مفيش رابط داخلي بيودّي على مسار مش موجود", () => {
    const all = routes();
    expect(all.length).toBeGreaterThan(100);
    const dead: string[] = [];
    for (const [file, text] of Object.entries(sources)) {
      if (/\.test\.tsx?$/.test(file) || file.includes("/__tests__/")) continue;
      const targets: string[] = [];
      for (const match of text.matchAll(/\bto="(\/[^"$]*)"/g)) targets.push(match[1]);
      for (const match of text.matchAll(/\bnavigate\(\s*"(\/[^"$]*)"?/g)) targets.push(match[1]);
      for (const match of text.matchAll(/\bto=\{`(\/[^`$]*)`\}/g)) targets.push(match[1]);
      for (const target of targets) {
        if (!routeExists(target, all)) dead.push(`${file} → ${target}`);
      }
    }
    expect(dead, `روابط ميتة:\n${dead.join("\n")}`).toEqual([]);
  });
});
