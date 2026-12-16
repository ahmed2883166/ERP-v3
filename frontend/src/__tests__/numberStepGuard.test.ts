// حماية من خانة رقمية لا تقبل إلا قيمًا لا يكتبها أحد: min وstep غير
// متوافقين (min="0.0001" مع step="0.001") يجعلان أي عدد صحيح «غير صالح»،
// فيمنع المتصفح الحفظ. الفحص على كل خانات الأرقام في المشروع.
import { describe, expect, it } from "vitest";

const sources = import.meta.glob("../**/*.tsx", { query: "?raw", import: "default", eager: true }) as Record<string, string>;

function attr(tag: string, name: string): string | null {
  const m = new RegExp(`\\b${name}="([^"]*)"`).exec(tag);
  return m ? m[1] : null;
}

describe("خانات الأرقام: min متوافق مع step", () => {
  it("كل input type=number يقبل قيمته الدنيا وأعدادًا صحيحة", () => {
    const offenders: string[] = [];
    for (const [path, text] of Object.entries(sources)) {
      if (path.includes("__tests__")) continue;
      const inputs = text.match(/<input\b[\s\S]*?\/>/g) ?? [];
      for (const tag of inputs) {
        if (attr(tag, "type") !== "number") continue;
        const min = attr(tag, "min");
        const step = attr(tag, "step");
        if (min == null || step == null || step === "any") continue;
        const minNum = Number(min);
        const stepNum = Number(step);
        if (!Number.isFinite(minNum) || !Number.isFinite(stepNum) || stepNum <= 0) continue;
        const steps = minNum / stepNum;
        if (Math.abs(steps - Math.round(steps)) > 1e-9) {
          offenders.push(`${path}: min=${min} step=${step}`);
        }
      }
    }
    expect(offenders).toEqual([]);
  });
});
